from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqladmin import Admin

from src import __version__, operations
from src.admin.admin import setup_admin
from src.admin.class_admin.auth_class import AdminAuth
from src.database.config import settings
from src.database.database import engine, redis_client
from src.exceptions.exceptions import AppError
from src.route.root_calendar import route_calendar
from src.route.route_admin import route_admin
from src.route.route_comment import route_comment
from src.route.route_jwt import route_jwt
from src.route.route_meeting import route_meeting
from src.route.route_task import route_task
from src.route.route_team import route_team
from src.route.route_team_task_stage import route_stage
from src.route.route_user import route_user


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Asynchronous lifespan context manager for the FastAPI application.

    This function is executed when the application starts and stops.
    It ensures that the database schema is freshly created and populated
    with initial data at startup, and that resources are cleaned up at shutdown.

    Workflow:
    - On startup:
        1. Open a connection to the database engine.
        2. Drop all existing tables (if any).
        3. Recreate all tables defined in SQLAlchemy Base metadata.
        4. Insert initial data into the database.
    - On shutdown:
        - Dispose of the database engine, closing all connections.

    Args:
        app (FastAPI): The FastAPI application instance.

    Yields:
        None: Allows FastAPI to run while the lifespan context is active.
    """
    if settings.app.debug_mode_drop_base:
        raise RuntimeError(
            "Automatic database reset is disabled"
        )

    try:
        await redis_client.ping()
    except Exception as e:
        print(e)

    try:
        yield
    finally:
        await engine.dispose()
        await redis_client.aclose()
        operations.provider.shutdown()


app = FastAPI(
    lifespan=lifespan,
    title="API System Business",
    version=__version__,
    contact={
        "name": "NeroGeer",
        "url": "https://github.com/NeroGeer",
        "email": "nerogeerjob@gmail.com",
    },
)

admin = Admin(app=app, engine=engine, authentication_backend=AdminAuth())
setup_admin(admin)

api = APIRouter()
for router in (
    route_jwt,
    route_admin,
    route_user,
    route_team,
    route_meeting,
    route_task,
    route_comment,
    route_calendar,
    route_stage,
):
    api.include_router(router)

app.include_router(api, prefix="/api/v1")
app.include_router(operations.router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.app.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
    expose_headers=["Retry-After", "X-Trace-ID"],
)
app.middleware("http")(operations.observe)


@app.exception_handler(AppError)
async def app_error_handler(request, exc: AppError):
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request, exc):
    # FastAPI includes the original input in validation errors.
    if request.url.path.endswith(("/users/register", "/users/me", "/users/login")):
        errors = [{k: err[k] for k in ("type", "loc", "msg")} for err in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)
    return await request_validation_exception_handler(request, exc)
