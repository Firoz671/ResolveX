from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "ResolveX"
    app_version: str = "1.0.0"
    debug: bool = False
    database_url: str = "sqlite:///./resolvex.db"
    secret_key: str
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    attachment_storage_dir: str = "./storage/attachments"
    attachment_max_size_bytes: int = Field(
        default=10 * 1024 * 1024, gt=0, le=10 * 1024 * 1024
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
