from fastapi import Depends
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import func, select
from sqlalchemy.orm import lazyload, raiseload, selectinload

from src.core.security.jwt_token import decode_access
from src.database.database import SessionDep
from src.exceptions import exceptions as c_exp
from src.logger.logger import logger
from src.models.model_jwt import RefreshToken
from src.models.model_user import Role, User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/users/login")


async def get_current_user(session: SessionDep, token: str = Depends(oauth2_scheme)):
    """
    Author: NeroGeer
    GitHub: https://github.com/NeroGeer
    License: MIT

    Gets the current user by JWT access token.

    Args:
        session (SessionDep): Асинхронная сессия БД.
        token (str): JWT токен, полученный из Authorization header.

    Returns:
        User: Объект пользователя из базы данных.

    Raises:
        HTTPException (401): Если токен невалидный, просрочен или пользователь не найден.
    """
    user_id, sid = decode_access(token)
    user = await get_user_by_id(session=session, user_id=user_id, sid=sid)

    if not user:
        logger.warning(f"User not found for user_id={user_id}")
        raise c_exp.InvalidAccessTokenError()
    if not user.is_active:
        logger.warning(f"Inactive user attempted access: user_id={user_id}")
        raise c_exp.ForbiddenError("User account is inactive")

    logger.info(f"Authenticated user_id={user_id}")
    return user


async def get_user_by_id(session: SessionDep, user_id: int, sid: int | None = None) -> User | None:
    stmt = (
        select(User)
        .options(
            lazyload(User.created_meetings),
            lazyload(User.meeting_participations),
            selectinload(User.roles).selectinload(Role.permissions),
        )
        .where(User.id == user_id)
    )

    if sid is not None:
        stmt = stmt.join(RefreshToken, RefreshToken.user_id == User.id).where(
            RefreshToken.id == sid, RefreshToken.expires_at > func.now()
        )
    result = await session.scalar(stmt)
    return result
