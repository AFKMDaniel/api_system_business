from datetime import UTC, datetime, timedelta

from sqlalchemy import case, delete
from sqlalchemy.dialects.postgresql import insert

from src.models.model_jwt import AuthWindow


class AuthRepository:
    def __init__(self, session):
        self.session = session

    async def consume(self, key: str, seconds: int) -> tuple[int, datetime]:
        now = datetime.now(UTC)
        expires = now + timedelta(seconds=seconds)
        expired = AuthWindow.expires_at <= now
        stmt = insert(AuthWindow).values(key=key, attempts=1, expires_at=expires)
        stmt = stmt.on_conflict_do_update(
            index_elements=[AuthWindow.key],
            set_={
                "attempts": case((expired, 1), else_=AuthWindow.attempts + 1),
                "expires_at": case((expired, expires), else_=AuthWindow.expires_at),
            },
        ).returning(AuthWindow.attempts, AuthWindow.expires_at)
        attempts, end = (await self.session.execute(stmt)).one()
        await self.session.commit()
        return attempts, end

    async def reset(self, key: str):
        await self.session.execute(delete(AuthWindow).where(AuthWindow.key == key))
        await self.session.commit()
