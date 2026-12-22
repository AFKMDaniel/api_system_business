import os
from typing import Dict, Literal

from pydantic import BaseModel, Field, PostgresDsn, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseConfig(BaseModel):
    """
    PostgreSQL database configuration settings.

    This class defines all parameters required to configure SQLAlchemy
    database engine and connection pool behavior.

    Attributes:
        url (PostgresDsn):
            PostgreSQL DSN connection string.
            Example: postgresql+psycopg2://user:password@localhost:5432/db

        echo (bool):
            Enables SQL query logging.

        echo_pool (bool):
            Enables connection pool logging.

        pool_size (int):
            Number of persistent connections in the pool.

        max_overflow (int):
            Maximum additional connections beyond pool_size.

        naming_convention (Dict[str, str]):
            SQLAlchemy constraint naming rules for consistent schema generation.
    """

    url: PostgresDsn = Field(repr=False)
    echo: bool = False
    echo_pool: bool = False
    pool_size: int = 50
    max_overflow: int = 10
    naming_convention: Dict[str, str] = Field(
        default_factory=lambda: {
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class JWTConfig(BaseModel):
    """
    JWT authentication configuration.

    Attributes:
        secret_key (str): Secret key used to sign tokens.
        algorithm (str): JWT signing algorithm (e.g. HS256).
        access_expire_min (int): Access token lifetime in minutes.
        refresh_expire_days (int): Refresh token lifetime in days.
    """

    secret_key: str = Field(min_length=32, repr=False)
    algorithm: str = Field(min_length=1)
    access_expire_min: int = Field(gt=0)
    refresh_expire_days: int = Field(gt=0)


class RedisConfig(BaseModel):
    """
    Redis configuration settings.

    Attributes:
        url (str | None): Redis connection URL.
        port (int | None): Redis port (optional if URL is used).
    """

    url: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    timeout: float = Field(gt=0)
    stage_ttl: int = Field(ge=1)


class AppConfig(BaseModel):
    """
    General application configuration.

    Attributes:
        base_user_role_name (str): Default role name for new users.
        default_role_id (int): Default role ID.
        log_level (str): Application logging level.

        static_folder (str): Base folder for static files.

        allowed_extensions (set[str]): Allowed file upload extensions.
    """

    environment: Literal["production", "local", "test"]
    cors_origins: list[str]
    otlp_endpoint: str | None
    attachment_bytes: int = Field(ge=1, le=10485760)
    receipt_hours: int = Field(ge=1, le=8760)
    login_per_minute: int = Field(ge=1)
    refresh_per_minute: int = Field(ge=1)
    failed_attempts: int = Field(ge=1)
    lock_seconds: int = Field(ge=1)
    base_user_role_name: str = Field(min_length=1)
    default_role_id: int = Field(ge=2)
    cookie_secure: bool
    log_level: str = Field(min_length=1)
    static_folder: str = Field(min_length=1)
    allowed_extensions: set[str] = {"png", "jpg", "jpeg", "gif"}

    @field_validator("otlp_endpoint")
    @classmethod
    def empty_endpoint(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        return value.upper()

    @model_validator(mode="after")
    def check_security(self):
        if self.base_user_role_name.strip().casefold() == "admin":
            raise ValueError("The registration role cannot be admin")
        if "*" in self.cors_origins:
            raise ValueError("Explicit CORS origins required")
        if self.environment == "production" and not self.cookie_secure:
            raise ValueError("Secure cookies required in production")
        return self

    @property
    def images_folder(self) -> str:
        return os.path.join(self.static_folder, "images")


class Settings(BaseSettings):
    """
    Global application settings loaded from environment variables.

    Environment configuration:
        - Reads from `.env` file located in `src/`
        - Uses prefix: APP_CONFIG__
        - Supports nested structures using `__` delimiter
        - Case-insensitive keys

    Example:
        APP_CONFIG__DB__URL=postgresql+psycopg2://...
        APP_CONFIG__JWT__SECRET_KEY=...
    """

    model_config = SettingsConfigDict(
        env_file="src/.env",
        env_file_encoding="utf-8-sig",
        env_prefix="APP_CONFIG__",
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="ignore",  # The root .env also contains Docker Compose variables.
        hide_input_in_errors=True,
    )
    db: DatabaseConfig
    redis: RedisConfig
    jwt: JWTConfig
    app: AppConfig


try:
    settings = Settings()
except ValidationError as exc:
    errors = []
    for error in exc.errors(include_input=False, include_context=False):
        key = "APP_CONFIG__" + "__".join(map(str, error["loc"])).upper()
        errors.append(f"{key}: {error['msg']}")
    raise RuntimeError("Invalid configuration:\n" + "\n".join(errors)) from None
