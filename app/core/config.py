import ipaddress
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATABASE_URL = "sqlite:///./resolvex.db"
Environment = Literal["development", "test", "staging", "production"]
AttachmentStorageBackend = Literal["local", "supabase"]
JWTAlgorithm = Literal["HS256", "HS384", "HS512"]
STRICT_ENVIRONMENTS = frozenset({"staging", "production"})
PLACEHOLDER_SECRET_FRAGMENTS = ("change_me", "changeme", "secret", "password")
_HOSTNAME_LABEL = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def _is_valid_hostname(hostname: str) -> bool:
    normalized = hostname[:-1] if hostname.endswith(".") else hostname
    if not normalized or len(normalized) > 253:
        return False
    return all(_HOSTNAME_LABEL.fullmatch(label) for label in normalized.split("."))


def _is_localhost_hostname(hostname: str) -> bool:
    normalized = hostname.lower().rstrip(".")
    if normalized == "localhost" or normalized.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


def _validate_cors_origin_format(origin: str) -> None:
    if not origin:
        raise ValueError("CORS_ALLOWED_ORIGINS entries must not be empty")
    if "*" in origin:
        raise ValueError("CORS_ALLOWED_ORIGINS must contain exact origins, not wildcards")
    if any(character.isspace() for character in origin):
        raise ValueError("CORS_ALLOWED_ORIGINS origins must not contain whitespace")
    if "?" in origin or "#" in origin:
        raise ValueError("CORS_ALLOWED_ORIGINS must not include query strings or fragments")
    if "@" in origin or "\\" in origin:
        raise ValueError("CORS_ALLOWED_ORIGINS must not include credentials or backslashes")
    try:
        parsed = urlsplit(origin)
        _ = parsed.port
    except ValueError:
        raise ValueError("CORS_ALLOWED_ORIGINS must contain valid origins") from None
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("CORS_ALLOWED_ORIGINS must use http:// or https:// origins")
    if not parsed.netloc or not parsed.hostname or parsed.netloc.endswith(":"):
        raise ValueError("CORS_ALLOWED_ORIGINS must contain valid origins")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("CORS_ALLOWED_ORIGINS must not include credentials")
    if parsed.path:
        raise ValueError(
            "CORS_ALLOWED_ORIGINS must contain exact origins without paths or trailing slashes"
        )
    if parsed.query or parsed.fragment:
        raise ValueError("CORS_ALLOWED_ORIGINS must not include query strings or fragments")
    hostname = parsed.hostname
    if hostname is None:
        raise ValueError("CORS_ALLOWED_ORIGINS must contain valid origins")
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        if not _is_valid_hostname(hostname):
            raise ValueError("CORS_ALLOWED_ORIGINS must use valid hostnames") from None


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
    attachment_storage_backend: AttachmentStorageBackend = "local"
    attachment_storage_dir: str = "./storage/attachments"
    attachment_max_size_bytes: int = Field(default=10 * 1024 * 1024, gt=0, le=10 * 1024 * 1024)
    supabase_storage_bucket_name: str | None = None
    supabase_storage_endpoint_url: str | None = None
    supabase_storage_region: str | None = None
    supabase_storage_access_key_id: SecretStr | None = None
    supabase_storage_secret_access_key: SecretStr | None = None
    redis_url: SecretStr | None = None
    login_rate_limit_ip_attempts: int = Field(default=20, gt=0)
    login_rate_limit_ip_window_seconds: int = Field(default=900, gt=0)
    login_rate_limit_account_attempts: int = Field(default=10, gt=0)
    login_rate_limit_account_window_seconds: int = Field(default=900, gt=0)
    register_rate_limit_ip_attempts: int = Field(default=5, gt=0)
    register_rate_limit_ip_window_seconds: int = Field(default=3600, gt=0)
    jwt_issuer: str = Field(default="resolvex", min_length=1)
    jwt_audience: str = Field(default="resolvex-api", min_length=1)
    cors_allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
        env_ignore_empty=True,
    )

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def _parse_cors_allowed_origins(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            if not value.strip():
                return []
            origins = [item.strip() for item in value.split(",")]
        elif isinstance(value, (list, tuple, set, frozenset)):
            origins = []
            for item in value:
                if not isinstance(item, str):
                    raise ValueError(
                        "CORS_ALLOWED_ORIGINS must be a comma-separated list of origins"
                    )
                origins.append(item.strip())
        else:
            raise ValueError("CORS_ALLOWED_ORIGINS must be a comma-separated list of origins")

        for origin in origins:
            _validate_cors_origin_format(origin)
        return origins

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

    @field_validator("supabase_storage_bucket_name", "supabase_storage_region")
    @classmethod
    def _normalize_supabase_identifier(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("Supabase storage configuration values must not be empty")
        return normalized

    @field_validator("supabase_storage_access_key_id", "supabase_storage_secret_access_key")
    @classmethod
    def _normalize_supabase_credential(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        normalized = value.get_secret_value().strip()
        if not normalized:
            raise ValueError("Supabase storage credentials must not be empty")
        return SecretStr(normalized)

    @field_validator("supabase_storage_endpoint_url")
    @classmethod
    def _validate_supabase_endpoint_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        raw_url = value.strip()
        try:
            parsed = urlsplit(raw_url)
            _ = parsed.hostname
            _ = parsed.port
        except ValueError:
            raise ValueError("SUPABASE_STORAGE_ENDPOINT_URL must be a valid HTTPS URL") from None
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("SUPABASE_STORAGE_ENDPOINT_URL must use https:// with a host")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("SUPABASE_STORAGE_ENDPOINT_URL must not include credentials")
        if parsed.path.rstrip("/") != "/storage/v1/s3":
            raise ValueError(
                "SUPABASE_STORAGE_ENDPOINT_URL must point at the S3 endpoint (/storage/v1/s3)"
            )
        if parsed.query:
            raise ValueError("SUPABASE_STORAGE_ENDPOINT_URL must not include a query string")
        if parsed.fragment:
            raise ValueError("SUPABASE_STORAGE_ENDPOINT_URL must not include a fragment")
        if not _is_valid_hostname(parsed.hostname):
            raise ValueError("SUPABASE_STORAGE_ENDPOINT_URL must use a valid hostname")
        return raw_url.rstrip("/")

    @model_validator(mode="after")
    def _validate_attachment_storage(self) -> Self:
        if self.attachment_storage_backend != "supabase":
            return self

        missing: list[str] = []
        if not self.supabase_storage_bucket_name:
            missing.append("SUPABASE_STORAGE_BUCKET_NAME")
        if not self.supabase_storage_endpoint_url:
            missing.append("SUPABASE_STORAGE_ENDPOINT_URL")
        if not self.supabase_storage_region:
            missing.append("SUPABASE_STORAGE_REGION")
        if self.supabase_storage_access_key_id is None:
            missing.append("SUPABASE_STORAGE_ACCESS_KEY_ID")
        if self.supabase_storage_secret_access_key is None:
            missing.append("SUPABASE_STORAGE_SECRET_ACCESS_KEY")
        if missing:
            raise ValueError(
                f"{', '.join(missing)} must be configured when ATTACHMENT_STORAGE_BACKEND=supabase"
            )
        return self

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

    @model_validator(mode="after")
    def _validate_cors_configuration(self) -> Self:
        if self.environment not in STRICT_ENVIRONMENTS:
            return self

        for origin in self.cors_allowed_origins:
            parsed = urlsplit(origin)
            hostname = parsed.hostname
            if hostname is None:
                raise ValueError("CORS_ALLOWED_ORIGINS must contain valid origins")
            if _is_localhost_hostname(hostname):
                raise ValueError(
                    "CORS_ALLOWED_ORIGINS must not include localhost origins in staging and "
                    "production"
                )
            if parsed.scheme != "https":
                raise ValueError(
                    "CORS_ALLOWED_ORIGINS must use https:// in staging and production"
                )
        return self


@lru_cache
def get_settings() -> Settings:
    # ENVIRONMENT and SECRET_KEY are supplied by the environment/project .env.
    return Settings()  # type: ignore[call-arg]


settings = get_settings()
