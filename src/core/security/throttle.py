from datetime import UTC, datetime
from hashlib import sha256
from math import ceil

from fastapi import HTTPException, Request

from src.database.config import settings
from src.core.security.auth_repository import AuthRepository


class AuthThrottle:
    """Shared PostgreSQL counters across workers. Only use before business writes."""

    def __init__(self, session, request: Request):
        self.repo = AuthRepository(session)
        self.ip = request.client.host if request.client else "unknown"

    async def check(self, key: str, limit: int, seconds: int):
        count, end = await self.repo.consume(key, seconds)
        if count > limit:
            retry = max(1, ceil((end - datetime.now(UTC)).total_seconds()))
            raise HTTPException(429, "Too many attempts", headers={"Retry-After": str(retry)})

    async def login(self, email: str) -> str:
        await self.check(f"login:{self.ip}", settings.app.login_per_minute, 60)
        key = "account:" + sha256(email.strip().casefold().encode()).hexdigest()
        await self.check(key, settings.app.failed_attempts, settings.app.lock_seconds)
        return key

    async def success(self, key: str):
        await self.repo.reset(key)

    async def refresh(self):
        await self.check(f"refresh:{self.ip}", settings.app.refresh_per_minute, 60)
