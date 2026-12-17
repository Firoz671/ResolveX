from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import DEFAULT_DATABASE_URL, PROJECT_ROOT, Settings

TEST_SECRET = "test-only-0123456789abcdef0123456789abcdef"
POSTGRES_URL = "postgresql+psycopg://resolvex:placeholder@localhost:5432/resolvex"
REDIS_URL = "redis://localhost:6379/0"


def build_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "test",
        "secret_key": TEST_SECRET,
        "database_url": "sqlite://",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_environment_is_required(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)

    with pytest.raises(ValidationError, match="environment"):
        Settings(_env_file=None, secret_key=TEST_SECRET, database_url="sqlite://")


def test_secret_key_is_required(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)

    with pytest.raises(ValidationError, match="secret_key"):
        Settings(_env_file=None, environment="test", database_url="sqlite://")


def test_secret_key_shorter_than_32_characters_is_rejected():
    with pytest.raises(ValidationError, match="at least 32"):
        build_settings(secret_key="a" * 31)


def test_32_character_secret_key_is_accepted():
    secret = "a" * 32

    assert build_settings(secret_key=secret).secret_key.get_secret_value() == secret


@pytest.mark.parametrize(
    "secret",
    [
        "CHANGE_ME",
        "change_me",
        "secret",
        "changeme",
        "password",
    ],
)
def test_known_placeholder_secrets_are_rejected(secret: str):
    with pytest.raises(ValidationError):
        build_settings(secret_key=secret)


@pytest.mark.parametrize(
    "secret",
    [
        "CHANGE_ME_" * 4,
        "change_me_" * 4,
        "secret" * 6,
        "changeme" * 4,
        "password" * 4,
    ],
)
def test_long_placeholder_secrets_are_rejected(secret: str):
    with pytest.raises(ValidationError, match="placeholder"):
        build_settings(secret_key=secret)


def test_secret_key_is_masked_in_settings_representations():
    settings = build_settings()

    assert TEST_SECRET not in repr(settings)
    assert TEST_SECRET not in str(settings.secret_key)
    assert TEST_SECRET not in repr(settings.model_dump())
    assert TEST_SECRET not in settings.model_dump_json()
    assert settings.secret_key.get_secret_value() == TEST_SECRET


def test_secret_validation_error_does_not_expose_submitted_value():
    submitted = "short-secret-submitted-value"

    with pytest.raises(ValidationError) as exc_info:
        build_settings(secret_key=submitted)

    assert submitted not in str(exc_info.value)


def test_placeholder_validation_error_does_not_expose_submitted_value():
    submitted = "CHANGE_ME_" + "x" * 32

    with pytest.raises(ValidationError) as exc_info:
        build_settings(secret_key=submitted)

    assert submitted not in str(exc_info.value)


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_strict_environments_reject_debug(environment: str):
    with pytest.raises(ValidationError, match="DEBUG"):
        build_settings(
            environment=environment,
            debug=True,
            database_url=POSTGRES_URL,
            redis_url=REDIS_URL,
        )


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_strict_environments_reject_sqlite(environment: str):
    with pytest.raises(ValidationError, match="PostgreSQL"):
        build_settings(
            environment=environment,
            database_url="sqlite:///./resolvex.db",
            redis_url=REDIS_URL,
        )


def test_strict_environments_require_explicit_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(ValidationError, match="explicitly configured"):
        Settings(_env_file=None, environment="production", secret_key=TEST_SECRET)


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_strict_environments_reject_non_postgresql_backends(environment: str):
    with pytest.raises(ValidationError, match="PostgreSQL"):
        build_settings(
            environment=environment,
            database_url="mysql+pymysql://user:password@localhost:3306/resolvex",
            redis_url=REDIS_URL,
        )


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_strict_environments_require_explicit_redis_url(environment: str):
    with pytest.raises(ValidationError, match="REDIS_URL must be explicitly configured"):
        build_settings(
            environment=environment,
            database_url=POSTGRES_URL,
        )


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_strict_environments_reject_none_redis_url(environment: str):
    with pytest.raises(ValidationError, match="REDIS_URL must be explicitly configured"):
        build_settings(
            environment=environment,
            database_url=POSTGRES_URL,
            redis_url=None,
        )


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_strict_environments_accept_postgresql_and_redis(environment: str):
    settings = build_settings(
        environment=environment,
        database_url=POSTGRES_URL,
        redis_url=REDIS_URL,
    )

    assert settings.environment == environment
    assert settings.database_url == POSTGRES_URL
    assert settings.redis_url is not None
    assert settings.redis_url.get_secret_value() == REDIS_URL


@pytest.mark.parametrize("environment", ["development", "test"])
def test_non_strict_environments_allow_sqlite_default(monkeypatch, environment: str):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    settings = Settings(_env_file=None, environment=environment, secret_key=TEST_SECRET)

    assert settings.database_url == DEFAULT_DATABASE_URL


@pytest.mark.parametrize("algorithm", ["HS256", "HS384", "HS512"])
def test_supported_jwt_algorithms_are_accepted(algorithm: str):
    assert build_settings(algorithm=algorithm).algorithm == algorithm


@pytest.mark.parametrize("algorithm", ["none", "RS256", "HS1024"])
def test_unsupported_jwt_algorithms_are_rejected(algorithm: str):
    with pytest.raises(ValidationError):
        build_settings(algorithm=algorithm)


@pytest.mark.parametrize("expire_minutes", [0, -1])
def test_non_positive_token_expiry_is_rejected(expire_minutes: int):
    with pytest.raises(ValidationError):
        build_settings(access_token_expire_minutes=expire_minutes)


def test_positive_token_expiry_is_accepted():
    assert build_settings(access_token_expire_minutes=1).access_token_expire_minutes == 1


def test_default_request_body_limit_is_one_mib():
    assert build_settings().max_request_body_size_bytes == 1024 * 1024


def test_request_body_limit_is_configurable():
    settings = build_settings(max_request_body_size_bytes=2 * 1024 * 1024)

    assert settings.max_request_body_size_bytes == 2 * 1024 * 1024


@pytest.mark.parametrize("limit", [0, -1])
def test_non_positive_request_body_limit_is_rejected(limit: int):
    with pytest.raises(ValidationError):
        build_settings(max_request_body_size_bytes=limit)


def test_hsts_is_disabled_by_default():
    assert build_settings().hsts_max_age_seconds is None


@pytest.mark.parametrize("max_age", [0, 31_536_000])
def test_hsts_max_age_is_configurable(max_age: int):
    assert build_settings(hsts_max_age_seconds=max_age).hsts_max_age_seconds == max_age


def test_negative_hsts_max_age_is_rejected():
    with pytest.raises(ValidationError):
        build_settings(hsts_max_age_seconds=-1)


def test_env_file_is_resolved_from_project_root():
    env_file = Path(Settings.model_config["env_file"])

    assert env_file == PROJECT_ROOT / ".env"


@pytest.mark.parametrize(
    "redis_url",
    [
        "redis://localhost:6379/0",
        "rediss://user:password@redis.example:6380/1",
    ],
)
def test_valid_redis_url_schemes_are_accepted(redis_url: str):
    settings = build_settings(redis_url=redis_url)

    assert settings.redis_url is not None
    assert settings.redis_url.get_secret_value() == redis_url


@pytest.mark.parametrize(
    "redis_url",
    [
        "http://localhost:6379/0",
        "https://localhost:6379/0",
        "redis://",
        "redis://:6379/0",
        "rediss:///0",
        "redis://localhost:not-a-port/0",
        "not-a-url",
    ],
)
def test_invalid_redis_urls_are_rejected(redis_url: str):
    with pytest.raises(ValidationError, match="REDIS_URL"):
        build_settings(redis_url=redis_url)


def test_redis_url_is_masked_in_settings_representations():
    redis_url = "rediss://resolvex:redis-super-secret-password@redis.example:6380/0"
    settings = build_settings(redis_url=redis_url)

    assert "redis-super-secret-password" not in repr(settings)
    assert "redis-super-secret-password" not in str(settings.redis_url)
    assert "redis-super-secret-password" not in repr(settings.model_dump())
    assert "redis-super-secret-password" not in settings.model_dump_json()
    assert settings.redis_url is not None
    assert settings.redis_url.get_secret_value() == redis_url


def test_invalid_redis_url_error_does_not_expose_submitted_value():
    submitted = "http://resolvex:submitted-redis-password@redis.example:6380/0"

    with pytest.raises(ValidationError) as exc_info:
        build_settings(redis_url=submitted)

    assert submitted not in str(exc_info.value)
    assert "submitted-redis-password" not in str(exc_info.value)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("login_rate_limit_ip_attempts", 20),
        ("login_rate_limit_ip_window_seconds", 900),
        ("login_rate_limit_account_attempts", 10),
        ("login_rate_limit_account_window_seconds", 900),
        ("register_rate_limit_ip_attempts", 5),
        ("register_rate_limit_ip_window_seconds", 3600),
    ],
)
def test_rate_limit_defaults_and_configurable_positive_values(field: str, value: int):
    assert getattr(build_settings(), field) == value
    configured = value + 7
    assert getattr(build_settings(**{field: configured}), field) == configured


@pytest.mark.parametrize(
    "field",
    [
        "login_rate_limit_ip_attempts",
        "login_rate_limit_ip_window_seconds",
        "login_rate_limit_account_attempts",
        "login_rate_limit_account_window_seconds",
        "register_rate_limit_ip_attempts",
        "register_rate_limit_ip_window_seconds",
    ],
)
@pytest.mark.parametrize("value", [0, -1])
def test_non_positive_rate_limit_values_are_rejected(field: str, value: int):
    with pytest.raises(ValidationError):
        build_settings(**{field: value})


def test_jwt_issuer_and_audience_defaults_and_overrides():
    defaults = build_settings()
    assert defaults.jwt_issuer == "resolvex"
    assert defaults.jwt_audience == "resolvex-api"

    custom = build_settings(jwt_issuer="custom-issuer", jwt_audience="custom-audience")
    assert custom.jwt_issuer == "custom-issuer"
    assert custom.jwt_audience == "custom-audience"


@pytest.mark.parametrize("field", ["jwt_issuer", "jwt_audience"])
@pytest.mark.parametrize("value", ["", "   "])
def test_empty_jwt_issuer_or_audience_is_rejected(field: str, value: str):
    with pytest.raises(ValidationError):
        build_settings(**{field: value})
