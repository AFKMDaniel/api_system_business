"""Initialize reference data and, only when requested, a local demonstration."""
import argparse
import asyncio
import os
from datetime import timedelta
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import delete, func, select, text

from src.core.security.hash_password import hash_password
from src.database.config import settings
from src.database.database import engine
from src.database.demo_data import install_demo
from src.database.insert_perm import insert_rbac_data
from src.database.team_config import seed_team_config
from src.models.model_activity import PostReceipt
from src.models.model_jwt import AuthWindow, RefreshToken
from src.models.model_user import User, user_roles
from src.scheme.schemas_user import validate_password


def bootstrap_options():
    local = Path(__file__).resolve().parents[1] / ".env"
    values = {**dotenv_values(local), **os.environ}
    flag = (values.get("BOOTSTRAP_DEMO_USERS") or "false").strip().lower()
    if flag not in {"true", "1", "false", "0"}:
        raise RuntimeError("BOOTSTRAP_DEMO_USERS must be true or false")
    demo = flag in {"true", "1"}
    email = values.get("BOOTSTRAP_ADMIN_EMAIL")
    password = values.get("BOOTSTRAP_ADMIN_PASSWORD")
    demo_password = values.get("DEMO_PASSWORD") if demo else None
    if demo:
        if settings.app.environment not in {"local", "test"}:
            raise RuntimeError("Demo is restricted to local/test")
        if not demo_password or not email or not password:
            raise RuntimeError("Provide DEMO_PASSWORD and both BOOTSTRAP_ADMIN_* values")
        if demo_password == password:
            raise RuntimeError("Use a separate password for the demo administrator")
    if bool(email) != bool(password):
        raise RuntimeError("Set both BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD, or neither")
    for secret in (password, demo_password):
        if secret:
            if len(secret) < 12:
                raise RuntimeError("Bootstrap passwords require at least 12 characters")
            validate_password(secret)
    return email, password, demo_password


async def ensure_admin(conn, email, password):
    users = User.__table__
    admin_id = await conn.scalar(select(users.c.id).where(users.c.email == email))
    if admin_id is not None:
        role = await conn.scalar(select(user_roles.c.role_id).where(
            user_roles.c.user_id == admin_id, user_roles.c.role_id == 1
        ))
        if role is None:
            raise RuntimeError("Bootstrap email already belongs to a non-admin")
        return admin_id
    admin_id = await conn.scalar(users.insert().values(
        email=email, hashed_password=await asyncio.to_thread(hash_password, password),
        is_active=True,
    ).returning(users.c.id))
    await conn.execute(user_roles.insert().values(user_id=admin_id, role_id=1))
    return admin_id


async def initialize_database() -> None:
    try:
        email, password, demo_password = bootstrap_options()
        async with engine.begin() as conn:
            await conn.execute(text("SELECT pg_advisory_xact_lock(47004121)"))
            await insert_rbac_data(conn)
            await conn.execute(delete(PostReceipt).where(
                PostReceipt.created_at <= func.now() - timedelta(hours=settings.app.receipt_hours)
            ))
            await conn.execute(delete(AuthWindow).where(AuthWindow.expires_at <= func.now()))
            await conn.execute(delete(RefreshToken).where(RefreshToken.expires_at <= func.now()))
            if email:
                admin_id = await ensure_admin(conn, email, password)
            if demo_password:
                summary = await install_demo(conn, admin_id, demo_password)
            await seed_team_config(conn)
        if demo_password:
            print(summary)
    finally:
        await engine.dispose()


async def initialize_flags() -> None:
    try:
        async with engine.begin() as connection:
            await seed_team_config(connection)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--flags-only", action="store_true", help="Seed missing team flags only")
    args = parser.parse_args()
    asyncio.run(initialize_flags() if args.flags_only else initialize_database())
