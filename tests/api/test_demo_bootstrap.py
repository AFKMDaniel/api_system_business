import asyncio

import pytest
from sqlalchemy import text

from src.database import init_db


@pytest.fixture
def demo(monkeypatch, database):
    _, engine = database
    monkeypatch.setattr(init_db, "engine", engine)
    monkeypatch.setattr(init_db.settings.app, "environment", "test")
    monkeypatch.setenv("BOOTSTRAP_DEMO_USERS", "true")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "Temp!TestOnly001")
    monkeypatch.setenv("DEMO_PASSWORD", "Temp!TestOnly002")
    return engine


async def test_demo_concurrent_and_repeat(demo):
    await asyncio.gather(init_db.initialize_database(), init_db.initialize_database())
    async with demo.begin() as conn:
        async def values(sql):
            return list((await conn.execute(text(sql))).scalars())

        assert await values("SELECT count(*) FROM users") == [21]
        assert await values("SELECT count(*) FROM user_roles WHERE role_id=1") == [1]
        assert await values("SELECT count(*) FROM teams") == [4]
        for role, count in (("employee", 4), ("manager", 1)):
            assert await values(f"SELECT count(*) FROM team_members WHERE role='{role}' GROUP BY team_id") == [count]*4
        assert await values("SELECT count(*) FROM tasks GROUP BY team_id") == [1000]*4
        assert await values("SELECT count(*) FROM meetings GROUP BY team_id") == [24]*4
        sizes = await values("""SELECT count(t.id) FROM team_task_stages s
                                LEFT JOIN tasks t ON s.id=t.stage_id GROUP BY s.id""")
        assert len(sizes) == 46 and min(sizes) == 10 and max(sizes) == 100
        assert await values("""SELECT count(*) FROM tasks t JOIN team_task_stages s ON s.id=t.stage_id
            LEFT JOIN team_members m ON m.team_id=t.team_id AND m.role='employee'
              AND m.user_id=coalesce(t.executor_user_id, t.last_executor_user_id)
            WHERE m.id IS NULL OR (s.stage_type='END') IS DISTINCT FROM (t.executor_user_id IS NULL)
            OR (s.stage_type='END') IS DISTINCT FROM (t.close_date IS NOT NULL AND t.grade BETWEEN 1 AND 5)
            OR t.deadline < t.created_at""") == [0]
        assert await values("""SELECT count(*) FROM task_stage_events h JOIN tasks t ON t.id=h.task_id
            LEFT JOIN team_stage_transitions e ON e.team_id=t.team_id
            AND e.from_stage_id=(h.payload->>'from_stage_id')::int
            AND e.to_stage_id=(h.payload->>'to_stage_id')::int WHERE e.team_id IS NULL""") == [0]
        assert await values("""SELECT count(*) FROM tasks t WHERE NOT EXISTS
            (SELECT 1 FROM task_workflow_notes n WHERE n.task_id=t.id)""") == [0]
        assert await values("SELECT count(*) FROM board_task_ids GROUP BY team_id ORDER BY 1") == [100,110,120,130]
        await conn.execute(text("UPDATE tasks SET title='Edited' WHERE id=(SELECT min(id) FROM tasks)"))
    await init_db.initialize_database()
    async with demo.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM tasks WHERE title='Edited'")) == 1


async def test_demo_rejects_production(demo, monkeypatch):
    monkeypatch.setattr(init_db.settings.app, "environment", "production")
    with pytest.raises(RuntimeError, match="restricted"):
        await init_db.initialize_database()


async def test_demo_refuses_existing_teams(demo):
    async with demo.begin() as conn:
        await conn.execute(text("INSERT INTO teams(name,invite_code) VALUES ('Existing','private')"))
    with pytest.raises(RuntimeError, match="fresh local database"):
        await init_db.initialize_database()
    async with demo.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM users")) == 0
        assert await conn.scalar(text("SELECT count(*) FROM teams")) == 1


async def test_demo_flags_only(demo):
    await init_db.initialize_flags()
    async with demo.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM users")) == 0
