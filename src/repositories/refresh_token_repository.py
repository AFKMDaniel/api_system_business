from sqlalchemy import delete, select

from src.database.database import SessionDep
from src.models.model_jwt import RefreshToken
from src.models.model_user import User


class RefreshTokenRepo:
    def __init__(self, session: SessionDep):
        self.session = session

    async def get(self, token: str, *, for_update: bool = False) -> RefreshToken | None:
        """
        Retrieves a refresh token from the database.

        Args:
            self. session (SessionDep): Database session.
            token (str): Refresh token string.

        Returns:
            RefreshToken | None: Token object if found, otherwise None.
        """
        stmt = select(RefreshToken).where(RefreshToken.token == token)
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def delete(self, token: RefreshToken) -> None:
        """Revoke a persisted refresh token."""
        await self.session.delete(token)
        await self.session.commit()

    async def create(self, token: RefreshToken):
        """Persist a new refresh token."""
        self.session.add(token)
        await self.session.commit()

    async def is_active_user(self, user_id: int) -> bool:
        return bool(await self.session.scalar(
            select(User.is_active).where(User.id == user_id)
        ))

    async def lock_session(self, user_id: int, sid: int):
        return await self.session.scalar(
            select(RefreshToken.id)
            .where(RefreshToken.user_id == user_id, RefreshToken.id == sid)
            .with_for_update()
        )

    async def revoke_session(self, user_id: int, sid: int) -> None:
        await self.session.execute(
            delete(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.id == sid)
        )
        await self.session.commit()
