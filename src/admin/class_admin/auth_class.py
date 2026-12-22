import hmac

from fastapi import Request
from sqladmin.authentication import AuthenticationBackend
from starlette.concurrency import run_in_threadpool

from src.core.security import hash_password as hsp
from src.core.security.dependencies import get_user_by_id
from src.core.security.rbac import has_permission, has_role
from src.core.security.throttle import AuthThrottle
from src.database.database import async_session, settings
from src.logger.logger import logger
from src.repositories.user_repository import UserRepository
from src.scheme.schemas_user import UserRole


def session_stamp(user):
    return hmac.digest(settings.jwt.secret_key.encode(), user.hashed_password.encode(), "sha256").hex()


class AdminAuth(AuthenticationBackend):
    def __init__(self):
        super().__init__(secret_key=settings.jwt.secret_key)
        self.middlewares[0].kwargs["https_only"] = settings.app.cookie_secure

    async def login(self, request: Request) -> bool:
        form = await request.form()

        email = form.get("username")
        password = form.get("password")

        logger.info("[ADMIN LOGIN] attempt")

        if not email or not password:
            logger.warning("[ADMIN LOGIN] missing credentials")
            return False

        async with async_session() as session:
            throttle = AuthThrottle(session, request)
            key = await throttle.login(email)
            user = await UserRepository(session).get_by_email(email)

            if not user or not await run_in_threadpool(
                hsp.verify_password, password, user.hashed_password
            ):
                logger.warning("[ADMIN LOGIN] rejected")

                return False

            if not user.is_active or not has_permission(user, "admin.panel.access"):
                logger.warning(
                    f"[ADMIN LOGIN] inactive user_id={user.id} no permission user_id={user.id}"
                )
                return False

            logger.info(f"[ADMIN LOGIN] success user_id={user.id}")

            await throttle.success(key)
            request.session["user_id"] = user.id
            request.session["stamp"] = session_stamp(user)

        return True

    async def logout(self, request: Request) -> bool:

        logger.info("[ADMIN LOGOUT] attempt")

        request.session.clear()

        logger.info("[ADMIN LOGOUT] success")

        return True

    async def authenticate(self, request: Request) -> bool:
        user_id = request.session.get("user_id")

        if not user_id:
            logger.debug("[ADMIN AUTH] no user_id")
            return False

        try:
            user_id = int(user_id)
        except (ValueError, TypeError):
            logger.warning(f"[ADMIN AUTH] invalid user_id={user_id}")
            return False

        async with async_session() as session:
            user = await get_user_by_id(session=session, user_id=user_id)

        if not user or not user.is_active or not has_permission(user, "admin.panel.access"):
            logger.warning(f"[ADMIN AUTH] user not found id={user_id} no permission user_id={user_id}")
            return False

        if not hmac.compare_digest(request.session.get("stamp", ""), session_stamp(user)):
            request.session.clear()
            return False

        request.state.current_user = user
        request.state.is_global_admin = has_role(user, {UserRole.admin})
        logger.info(f"[ADMIN AUTH] success user_id={user.id}")

        return True
