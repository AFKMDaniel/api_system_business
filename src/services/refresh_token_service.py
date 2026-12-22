from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe

from src.core.security import jwt_token
from src.database.config import settings
from src.exceptions import exceptions as c_exp
from src.models.model_jwt import RefreshToken
from src.core.security.idempotency_service import claim


def digest(token: str) -> str:
    return sha256(token.encode()).hexdigest()


class RefreshTokenService:
    def __init__(self, repo, context=None):
        self.repo = repo
        self.ctx = context

    async def logout(self, refresh: str | None, bearer: str | None, key=None):
        if bearer:
            user_id, sid = jwt_token.decode_access(bearer)
            if key and await self.repo.lock_session(user_id, sid):
                await claim(self.repo.session, key, ("logout", sid))
            await self.repo.revoke_session(user_id, sid)
        elif refresh:
            await self.delete_refresh_token(refresh, key)

    async def delete_refresh_token(self, token: str, key=None) -> None:
        current = await self.repo.get(token=digest(token), for_update=True)
        if current:
            if key:
                await claim(self.repo.session, key, ("logout", current.id))
            await self.repo.delete(current)

    async def create_refresh_token(self, user_id: int, key=None):
        if key:
            await claim(self.repo.session, key, ("login", user_id))
        return await self._issue(RefreshToken(user_id=user_id))

    async def update_refresh_token(self, refresh_token: str, idmp_key=None):
        """
        Rotates refresh token and issues new access + refresh tokens.

        Flow:
            1. Validate refresh token exists
            2. Check expiration
            3. Delete old refresh token
            4. Create new refresh token
            5. Issue new access token

        Args:
            refresh_token: current refresh token

        Returns:
            tuple[dict | None, str | None]:
                (tokens, error_code)
                error_code: "invalid" | "expired" | None
        """
        current = await self.repo.get(token=digest(refresh_token), for_update=True)
        if not current:
            raise c_exp.InvalidRefreshTokenError()
        if current.expires_at <= datetime.now(UTC):
            raise c_exp.ExpiredRefreshTokenError()
        if not await self.repo.is_active_user(current.user_id):
            raise c_exp.InvalidRefreshTokenError()
        if idmp_key:
            await claim(self.repo.session, idmp_key, ("refresh", current.id))
        return await self._issue(current)

    async def _issue(self, session: RefreshToken):
        # The session id survives rotation, while the old secret stops working.
        raw = token_urlsafe(32)
        session.token = digest(raw)
        session.expires_at = datetime.now(UTC) + timedelta(days=settings.jwt.refresh_expire_days)
        await self.repo.create(session)
        access = await jwt_token.create_token({"sub": str(session.user_id), "sid": session.id})
        return {"access_token": access, "refresh_token": raw}
