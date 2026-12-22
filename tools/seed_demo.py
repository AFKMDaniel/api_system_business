"""Run from project root with python -m tools.seed_demo."""
import asyncio
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from src.core.security.hash_password import hash_password
from src.database.config import settings
from src.database.database import engine
from src.database.insert_perm import insert_rbac_data
from src.database.team_config import seed_team_config
from src.scheme.schemas_user import validate_password


def upgrade(connection):
    config = Config("alembic.ini")
    config.attributes["connection"] = connection
    command.upgrade(config, "head")


async def seed():
    if settings.app.environment not in {"test", "local"}:
        raise RuntimeError("Demo requires local or test environment")
    password = os.environ.get("DEMO_PASSWORD", "")
    if not 12 <= len(password.encode()) <= 72:
        raise ValueError("Set DEMO_PASSWORD (12–72 bytes)")
    validate_password(password)
    async with engine.begin() as conn:
        database = await conn.scalar(text("select current_database()"))
        if not database.endswith("_demo"):
            raise RuntimeError("Use a dedicated database ending in _demo")
        await conn.execute(text("select pg_advisory_xact_lock(5000123)"))
        await conn.run_sync(upgrade)
        if await conn.scalar(text("SELECT EXISTS(SELECT FROM teams WHERE name='Board demo 5000')")):
            print("Demo already installed. No changes.")
            return
        if await conn.scalar(text("SELECT EXISTS(SELECT FROM users) OR EXISTS(SELECT FROM teams)")):
            raise RuntimeError("Seed requires an empty demo database")
        await insert_rbac_data(conn)
        for name in ("admin", "manager", "developer", "reviewer", "outsider"):
            user_id = await conn.scalar(text("""
                INSERT INTO users(email, hashed_password, is_active)
                VALUES (:email, :password, true) RETURNING id
            """), {"email": f"{name}@example.com", "password": hash_password(password)})
            await conn.execute(text("INSERT INTO user_roles(user_id,role_id) VALUES (:user,:role)"),
                               {"user": user_id, "role": 1 if name == "admin" else settings.app.default_role_id})
        await conn.exec_driver_sql(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))
        await seed_team_config(conn)
        count = await conn.scalar(text("SELECT count(*) FROM tasks"))
        if count != 5000:
            raise RuntimeError(f"Expected 5000 tasks, got {count}")
        for row in await conn.execute(text("SELECT id,name FROM teams ORDER BY id")):
            print(*row)
        print("Created 5000 tasks. Log in as manager@example.com with DEMO_PASSWORD.")


async def main():
    try:
        await seed()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
