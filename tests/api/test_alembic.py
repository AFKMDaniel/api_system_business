from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import text


def upgrade(conn, revision):
    config = Config("alembic.ini")
    config.attributes["connection"] = conn
    command.upgrade(config, revision)


async def test_baseline_and_repeated_upgrade(database):
    _, engine = database
    schema = "upgrade_" + uuid4().hex
    async with engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        await conn.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        await conn.run_sync(upgrade, "head")
        await conn.execute(text("INSERT INTO teams(name,invite_code) VALUES('sample','unique')"))
        await conn.run_sync(upgrade, "head")
        assert await conn.scalar(text("SELECT name FROM teams")) == "sample"
        assert await conn.scalar(text("SELECT version_num FROM alembic_version")) == "kanban_task_rank"
        assert await conn.scalar(text("SELECT count(*) FROM board_task_ids")) == 0
        await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


async def test_rank_upgrade_preserves_old_order_and_existing_data(database):
    _, engine = database
    schema = "rank_upgrade_" + uuid4().hex
    async with engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        await conn.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        await conn.run_sync(upgrade, "init_board")
        team = await conn.scalar(text("INSERT INTO teams(name,invite_code) VALUES('sample','unique') RETURNING id"))
        stage = await conn.scalar(text("""INSERT INTO team_task_stages(team_id,name,stage_type,position)
            VALUES(:team,'Open','OPEN',0) RETURNING id"""), {"team": team})
        await conn.execute(text("""INSERT INTO tasks(team_id,stage_id,title,description,deadline,change_stage_at)
            SELECT :team, :stage, 'Card ' || n, 'keep', now(), now() - (n % 3) * interval '1 day'
            FROM generate_series(1,15) n ORDER BY n"""), {"team": team, "stage": stage})
        original = (await conn.execute(text("SELECT id,title,description,change_stage_at FROM tasks ORDER BY change_stage_at DESC,id DESC"))).all()
        await conn.run_sync(upgrade, "head")
        actual = (await conn.execute(text("SELECT id,title,description,change_stage_at FROM tasks ORDER BY relative_position,id"))).all()
        assert actual == original
        assert await conn.scalar(text("SELECT count(DISTINCT relative_position) FROM tasks")) == 15
        assert await conn.scalar(text("SELECT rank_version FROM team_task_stages")) == 0
        await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
