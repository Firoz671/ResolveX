from functools import lru_cache
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATABASE_URL = "sqlite:///./resolvex.db"
Environment = Literal["development", "test", "staging", "production"]
JWTAlgorithm = Literal["HS256", "HS384", "HS512"]
STRICT_ENVIRONMENTS = frozenset({"staging", "production"})
PLACEHOLDER_SECRET_FRAGMENTS = ("change_me", "changeme", "secret", "password")


class Settings(BaseSettings):
    environment: Environment
    app_name: str = "ResolveX"
    app_version: str = "1.0.0"
    debug: bool = False
    database_url: str = DEFAULT_DATABASE_URL
    secret_key: SecretStr = Field(min_length=32)
    algorithm: JWTAlgorithm = "HS256"
    access_token_expire_minutes: int = Field(default=30, gt=0)
    max_request_body_size_bytes: int = Field(default=1024 * 1024, gt=0)
    hsts_max_age_seconds: int | None = Field(default=None, ge=0)
    attachment_storage_dir: str = "./storage/attachments"
    attachment_max_size_bytes: int = Field(default=10 * 1024 * 1024, gt=0, le=10 * 1024 * 1024)
    redis_url: SecretStr | None = None
    login_rate_limit_ip_attempts: int = Field(default=20, gt=0)
    login_rate_limit_ip_window_seconds: int = Field(default=900, gt=0)
    login_rate_limit_account_attempts: int = Field(default=10, gt=0)
    login_rate_limit_account_window_seconds: int = Field(default=900, gt=0)
    register_rate_limit_ip_attempts: int = Field(default=5, gt=0)
    register_rate_limit_ip_window_seconds: int = Field(default=3600, gt=0)
    jwt_issuer: str = Field(default="resolvex", min_length=1)
    jwt_audience: str = Field(default="resolvex-api", min_length=1)

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
        env_ignore_empty=True,
    )

    @field_validator("secret_key")
    @classmethod
    def _reject_placeholder_secret(cls, value: SecretStr) -> SecretStr:
        normalized = value.get_secret_value().strip().lower()
        if not normalized or any(
            fragment in normalized for fragment in PLACEHOLDER_SECRET_FRAGMENTS
        ):
            raise ValueError(
                "SECRET_KEY must be a strong value of at least 32 characters, not a placeholder"
            )
        return value

    @field_validator("redis_url")
    @classmethod
    def _validate_redis_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw_url = value.get_secret_value().strip()
        try:
            parsed = urlsplit(raw_url)
            _ = parsed.hostname
            _ = parsed.port
        except ValueError:
            raise ValueError("REDIS_URL must be a valid redis:// or rediss:// URL") from None
        if parsed.scheme not in {"redis", "rediss"} or not parsed.hostname:
            raise ValueError("REDIS_URL must use redis:// or rediss:// with a host")
        return SecretStr(raw_url)

    @field_validator("jwt_issuer", "jwt_audience")
    @classmethod
    def _validate_jwt_claim(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("JWT issuer and audience must not be empty")
        return normalized

    @model_validator(mode="after")
    def _validate_environment(self) -> Self:
        if self.environment not in STRICT_ENVIRONMENTS:
            return self

        if self.debug:
            raise ValueError("DEBUG must be False in staging and production")

        if "database_url" not in self.model_fields_set:
            raise ValueError("DATABASE_URL must be explicitly configured in staging and production")

        try:
            backend = make_url(self.database_url).get_backend_name()
        except ArgumentError:
            raise ValueError("DATABASE_URL must be a valid PostgreSQL URL") from None

        if backend != "postgresql":
            raise ValueError("DATABASE_URL must use PostgreSQL in staging and production")

        if "redis_url" not in self.model_fields_set or self.redis_url is None:
            raise ValueError("REDIS_URL must be explicitly configured in staging and production")

        return self


@lru_cache
def get_settings() -> Settings:
    # ENVIRONMENT and SECRET_KEY are supplied by the environment/project .env.
    return Settings()  # type: ignore[call-arg]


settings = get_settings()
