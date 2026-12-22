from typing import Annotated

from fastapi import APIRouter, Header
from starlette.requests import Request
from starlette.responses import Response

from src.core.security import cookie
from src.core.security.throttle import AuthThrottle
from src.database.database import SessionDep
from src.exceptions import exceptions as c_exp
from src.repositories.refresh_token_repository import RefreshTokenRepo
from src.services.refresh_token_service import RefreshTokenService
from src.core.context.base_context import build_service

route_jwt = APIRouter(prefix="/jwt", tags=["jwt"])
PostKey = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1,
                                       max_length=128, pattern=r"\S", )]


@route_jwt.post("/refresh")
async def refresh_token(
        request: Request, response: Response, session: SessionDep, idempotency_key: PostKey = None
):
    serv_token = build_service(
        service_cls=RefreshTokenService, repository_cls=RefreshTokenRepo, session=session
    )

    await AuthThrottle(session, request).refresh()
    token = request.cookies.get("refresh_token")
    if not token:
        raise c_exp.InvalidRefreshTokenError()

    result = await serv_token.update_refresh_token(refresh_token=token, idmp_key=idempotency_key)

    cookie.set_refresh_cookie(response, result["refresh_token"])
    cookie.set_access_cookie(response, result["access_token"])

    return {
        "access_token": result["access_token"],
        "token_type": "bearer",
        "message": "Token refreshed",
    }
