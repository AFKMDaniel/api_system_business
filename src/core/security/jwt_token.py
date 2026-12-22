from datetime import UTC, datetime, timedelta
from uuid import uuid4

from jose import JWTError, jwt

from src.database.config import settings
from src.exceptions import exceptions as c_exp
from src.logger.logger import logger


async def create_token(data: dict):
    """
    Creates a JWT access token.

    Args:
        data (dict): Payload data to encode into the token (e.g. user id, roles).

    Returns:
        str: Encoded JWT access token.
    """
    logger.debug("Creating JWT token")
    to_encode = data.copy()
    expire = datetime.now(UTC) + timedelta(minutes=settings.jwt.access_expire_min)
    to_encode.update({"jti": uuid4().hex, "exp": expire, "type": "access"})
    logger.debug("JWT token successfully created")
    return jwt.encode(to_encode, settings.jwt.secret_key, algorithm=settings.jwt.algorithm)


def decode_access(token: str) -> tuple[int, int]:
    """Return user and session ids from a valid, signed access token."""
    try:
        payload = jwt.decode(
            token,
            settings.jwt.secret_key,
            algorithms=[settings.jwt.algorithm],
            options={"require_exp": True, "require_sub": True},
        )
        logger.debug("Token successfully decoded")

        user_id = int(payload["sub"])
        sid = payload.get("sid")
    except (JWTError, TypeError, ValueError, KeyError) as exc:
        raise c_exp.InvalidSubTokenError("Token subject must be an integer")
    logger.debug(f"Token belongs to user_id={user_id}")
    if not payload or payload.get("type") != "access":
        logger.warning("Invalid token type")
        raise c_exp.InvalidAccessTokenError("Invalid token, no have access")

    return user_id, sid
