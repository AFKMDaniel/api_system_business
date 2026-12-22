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
        assert await conn.scalar(text("SELECT version_num FROM alembic_version")) == "init_board"
        assert await conn.scalar(text("SELECT count(*) FROM board_task_ids")) == 0
        await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
