"""Persist sparse task ranks and per-column cursor generations.

Revision ID: kanban_task_rank
Revises: init_board
"""
from alembic import op
import sqlalchemy as sa

revision = "kanban_task_rank"
down_revision = "init_board"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("tasks", sa.Column("relative_position", sa.BigInteger(), nullable=True))
    op.add_column("team_task_stages", sa.Column(
        "rank_version", sa.BigInteger(), server_default=sa.text("0"), nullable=False,
    ))
    op.execute("""
        WITH ranked AS (
            SELECT id, row_number() OVER (
                PARTITION BY team_id, stage_id ORDER BY change_stage_at DESC, id DESC
            ) * 1048576 AS rank
            FROM tasks
        )
        UPDATE tasks AS t SET relative_position = ranked.rank
        FROM ranked WHERE t.id = ranked.id
    """)
    op.alter_column("tasks", "relative_position", nullable=False, server_default=sa.text("0"))
    for name, columns in (
        ("ix_tasks_stage_rank", ["team_id", "stage_id", "relative_position", "id"]),
        ("ix_tasks_stage_executor_rank", ["team_id", "stage_id", "executor_user_id", "relative_position", "id"]),
    ):
        op.create_index(name, "tasks", columns, postgresql_where=sa.text("deleted_at IS NULL"))
    # Keep the existing reporting view compatible with the new board order.
    _replace_board_view("t.relative_position ASC, t.id ASC")


def _replace_board_view(order_by):
    op.execute(f"""
        CREATE OR REPLACE VIEW board_task_ids AS
        SELECT s.team_id, s.position, latest.id AS task_id
        FROM team_task_stages AS s
        CROSS JOIN LATERAL (
            SELECT t.id FROM tasks AS t
            WHERE t.team_id = s.team_id AND t.stage_id = s.id AND t.deleted_at IS NULL
            ORDER BY {order_by} LIMIT 10
        ) AS latest WHERE s.deleted_at IS NULL
    """)


def downgrade():
    _replace_board_view("t.change_stage_at DESC, t.id DESC")
    op.drop_index("ix_tasks_stage_executor_rank", table_name="tasks")
    op.drop_index("ix_tasks_stage_rank", table_name="tasks")
    op.drop_column("team_task_stages", "rank_version")
    op.drop_column("tasks", "relative_position")
