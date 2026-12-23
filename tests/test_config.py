from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import DEFAULT_DATABASE_URL, PROJECT_ROOT, Settings

TEST_SECRET = "test-only-0123456789abcdef0123456789abcdef"
POSTGRES_URL = "postgresql+psycopg://resolvex:placeholder@localhost:5432/resolvex"
REDIS_URL = "redis://localhost:6379/0"
SUPABASE_BUCKET_NAME = "resolvex-test-attachments"
SUPABASE_ACCESS_KEY_ID = "test-access-key-id"
SUPABASE_SECRET_ACCESS_KEY = "test-secret-access-key-value"
SUPABASE_ENDPOINT_URL = "https://test-project-ref.storage.supabase.co/storage/v1/s3"
SUPABASE_REGION = "ap-northeast-1"
CORS_ORIGIN = "https://frontend.example"
CORS_LOCALHOST_ORIGIN = "http://localhost:5173"


def build_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "test",
        "secret_key": TEST_SECRET,
        "database_url": "sqlite://",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def build_supabase_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "attachment_storage_backend": "supabase",
        "supabase_storage_bucket_name": SUPABASE_BUCKET_NAME,
        "supabase_storage_endpoint_url": SUPABASE_ENDPOINT_URL,
        "supabase_storage_region": SUPABASE_REGION,
        "supabase_storage_access_key_id": SUPABASE_ACCESS_KEY_ID,
        "supabase_storage_secret_access_key": SUPABASE_SECRET_ACCESS_KEY,
    }
    values.update(overrides)
    return build_settings(**values)


def build_strict_settings(environment: str, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": environment,
        "database_url": POSTGRES_URL,
        "redis_url": REDIS_URL,
    }
    values.update(overrides)
    return build_settings(**values)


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


def test_cors_allowed_origins_is_empty_by_default():
    assert build_settings().cors_allowed_origins == []


def test_cors_allowed_origins_parses_comma_separated_values():
    settings = build_settings(
        cors_allowed_origins=(
            f"  {CORS_ORIGIN} , {CORS_LOCALHOST_ORIGIN} , https://admin.example:8443  "
        )
    )

    assert settings.cors_allowed_origins == [
        CORS_ORIGIN,
        CORS_LOCALHOST_ORIGIN,
        "https://admin.example:8443",
    ]


def test_cors_allowed_origins_accepts_list_values():
    origins = [CORS_ORIGIN, "https://admin.example"]

    assert build_settings(cors_allowed_origins=origins).cors_allowed_origins == origins


def test_cors_allowed_origins_are_loaded_from_environment(monkeypatch):
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", f"{CORS_LOCALHOST_ORIGIN}, {CORS_ORIGIN}")

    settings = Settings(_env_file=None, environment="test", secret_key=TEST_SECRET)

    assert settings.cors_allowed_origins == [CORS_LOCALHOST_ORIGIN, CORS_ORIGIN]


@pytest.mark.parametrize("environment", ["development", "test"])
@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost:5173",
        "http://localhost",
        "http://127.0.0.1:3000",
        "http://[::1]:3000",
        "https://frontend.example",
        "https://frontend.example:8443",
    ],
)
def test_non_strict_environments_allow_localhost_and_http_cors_origins(
    environment: str, origin: str
):
    settings = build_settings(environment=environment, cors_allowed_origins=origin)

    assert settings.cors_allowed_origins == [origin]


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "https://*.example",
        "https://frontend.example/*",
    ],
)
def test_cors_allowed_origins_rejects_wildcards(origin: str):
    with pytest.raises(ValidationError, match="wildcard"):
        build_settings(cors_allowed_origins=origin)


@pytest.mark.parametrize(
    "origin",
    [
        "https://frontend.example/",
        "http://localhost:5173/",
        "https://frontend.example/app",
        "https://frontend.example/api/v1",
        "https://frontend.example?debug=1",
        "https://frontend.example/?debug=1",
        "https://frontend.example#section",
        "https://frontend.example/#section",
    ],
)
def test_cors_allowed_origins_rejects_paths_queries_fragments_and_trailing_slashes(
    origin: str,
):
    with pytest.raises(ValidationError):
        build_settings(cors_allowed_origins=origin)


@pytest.mark.parametrize(
    "origin",
    [
        "frontend.example",
        "//frontend.example",
        "ftp://frontend.example",
        "https://",
        "https:///frontend.example",
        "https://user:password@frontend.example",
        "https://frontend.example:not-a-port",
        "https://frontend.example:",
        "https://bad_host.example",
        "https://frontend.example\\path",
        f"{CORS_ORIGIN},,https://admin.example",
        f"{CORS_ORIGIN},",
    ],
)
def test_invalid_cors_origins_are_rejected(origin: str):
    with pytest.raises(ValidationError):
        build_settings(cors_allowed_origins=origin)


def test_invalid_cors_origin_error_does_not_expose_submitted_value():
    submitted = "https://frontend.example/path-with-sensitive-token"

    with pytest.raises(ValidationError) as exc_info:
        build_settings(cors_allowed_origins=submitted)

    assert submitted not in str(exc_info.value)


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_strict_environments_require_https_cors_origins(environment: str):
    with pytest.raises(ValidationError, match="https://"):
        build_strict_settings(
            environment,
            cors_allowed_origins="http://frontend.example",
        )


@pytest.mark.parametrize("environment", ["staging", "production"])
@pytest.mark.parametrize(
    "origin",
    [
        "https://localhost",
        "https://localhost:5173",
        "http://localhost:5173",
        "https://app.localhost",
        "https://127.0.0.1:3000",
        "http://127.0.0.1:3000",
        "https://[::1]:3000",
    ],
)
def test_strict_environments_reject_localhost_cors_origins(environment: str, origin: str):
    with pytest.raises(ValidationError, match="localhost"):
        build_strict_settings(
            environment,
            cors_allowed_origins=origin,
        )


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_strict_environments_accept_https_cors_origins(environment: str):
    origins = [CORS_ORIGIN, "https://admin.example:8443"]

    settings = build_strict_settings(
        environment,
        cors_allowed_origins=",".join(origins),
    )

    assert settings.cors_allowed_origins == origins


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


def test_attachment_storage_defaults_to_local_without_supabase_settings():
    settings = build_settings()

    assert settings.attachment_storage_backend == "local"
    assert settings.supabase_storage_bucket_name is None
    assert settings.supabase_storage_endpoint_url is None
    assert settings.supabase_storage_region is None
    assert settings.supabase_storage_access_key_id is None
    assert settings.supabase_storage_secret_access_key is None


def test_local_attachment_storage_does_not_require_supabase_settings():
    settings = build_settings(attachment_storage_backend="local")

    assert settings.attachment_storage_backend == "local"
    assert settings.supabase_storage_endpoint_url is None


def test_valid_supabase_configuration_is_accepted():
    settings = build_settings(
        attachment_storage_backend="supabase",
        supabase_storage_bucket_name=SUPABASE_BUCKET_NAME,
        supabase_storage_endpoint_url=SUPABASE_ENDPOINT_URL,
        supabase_storage_region=SUPABASE_REGION,
        supabase_storage_access_key_id=SUPABASE_ACCESS_KEY_ID,
        supabase_storage_secret_access_key=SUPABASE_SECRET_ACCESS_KEY,
    )

    assert settings.attachment_storage_backend == "supabase"
    assert settings.supabase_storage_bucket_name == SUPABASE_BUCKET_NAME
    assert settings.supabase_storage_endpoint_url == SUPABASE_ENDPOINT_URL
    assert settings.supabase_storage_region == SUPABASE_REGION
    assert settings.supabase_storage_access_key_id is not None
    assert settings.supabase_storage_access_key_id.get_secret_value() == SUPABASE_ACCESS_KEY_ID
    assert settings.supabase_storage_secret_access_key is not None
    assert (
        settings.supabase_storage_secret_access_key.get_secret_value() == SUPABASE_SECRET_ACCESS_KEY
    )


def test_supabase_endpoint_and_identifiers_are_trimmed():
    settings = build_supabase_settings(
        supabase_storage_bucket_name=f"  {SUPABASE_BUCKET_NAME}  ",
        supabase_storage_endpoint_url=f"  {SUPABASE_ENDPOINT_URL}  ",
        supabase_storage_region=f"  {SUPABASE_REGION}  ",
    )

    assert settings.supabase_storage_bucket_name == SUPABASE_BUCKET_NAME
    assert settings.supabase_storage_endpoint_url == SUPABASE_ENDPOINT_URL
    assert settings.supabase_storage_region == SUPABASE_REGION


@pytest.mark.parametrize(
    ("field", "env_name"),
    [
        ("supabase_storage_bucket_name", "SUPABASE_STORAGE_BUCKET_NAME"),
        ("supabase_storage_endpoint_url", "SUPABASE_STORAGE_ENDPOINT_URL"),
        ("supabase_storage_region", "SUPABASE_STORAGE_REGION"),
        ("supabase_storage_access_key_id", "SUPABASE_STORAGE_ACCESS_KEY_ID"),
        ("supabase_storage_secret_access_key", "SUPABASE_STORAGE_SECRET_ACCESS_KEY"),
    ],
)
def test_supabase_backend_requires_complete_configuration(field: str, env_name: str):
    supabase_values: dict[str, object] = {
        "attachment_storage_backend": "supabase",
        "supabase_storage_bucket_name": SUPABASE_BUCKET_NAME,
        "supabase_storage_endpoint_url": SUPABASE_ENDPOINT_URL,
        "supabase_storage_region": SUPABASE_REGION,
        "supabase_storage_access_key_id": SUPABASE_ACCESS_KEY_ID,
        "supabase_storage_secret_access_key": SUPABASE_SECRET_ACCESS_KEY,
    }
    supabase_values[field] = None

    with pytest.raises(ValidationError, match=env_name):
        build_settings(**supabase_values)


@pytest.mark.parametrize(
    "field",
    [
        "supabase_storage_bucket_name",
        "supabase_storage_region",
        "supabase_storage_access_key_id",
        "supabase_storage_secret_access_key",
    ],
)
@pytest.mark.parametrize("value", ["", "   "])
def test_empty_supabase_values_are_rejected(field: str, value: str):
    with pytest.raises(ValidationError):
        build_supabase_settings(**{field: value})


@pytest.mark.parametrize("backend", ["s3", "gcs"])
def test_invalid_attachment_storage_backend_is_rejected(backend: str):
    with pytest.raises(ValidationError, match="attachment_storage_backend"):
        build_settings(attachment_storage_backend=backend)


@pytest.mark.parametrize(
    "endpoint_url",
    [
        "http://test-project-ref.storage.supabase.co/storage/v1/s3",
        "s3://test-project-ref.storage.supabase.co/storage/v1/s3",
        "https://",
        "https://test-project-ref.storage.supabase.co:not-a-port/storage/v1/s3",
        "not-a-url",
    ],
)
def test_non_https_supabase_endpoint_is_rejected(endpoint_url: str):
    with pytest.raises(ValidationError, match="SUPABASE_STORAGE_ENDPOINT_URL"):
        build_supabase_settings(supabase_storage_endpoint_url=endpoint_url)


@pytest.mark.parametrize(
    "userinfo",
    [
        "user@",
        "user:password@",
        ":password@",
        "@",
    ],
)
def test_supabase_endpoint_rejects_username_or_password(userinfo: str):
    with pytest.raises(ValidationError, match="SUPABASE_STORAGE_ENDPOINT_URL"):
        build_supabase_settings(
            supabase_storage_endpoint_url=(
                f"https://{userinfo}test-project-ref.storage.supabase.co/storage/v1/s3"
            )
        )


@pytest.mark.parametrize(
    "path",
    ["", "/", "/attachments", "/nested/path", "/storage/v1", "/storage/v1/s3/extra"],
)
def test_supabase_endpoint_rejects_wrong_path(path: str):
    with pytest.raises(ValidationError, match="SUPABASE_STORAGE_ENDPOINT_URL"):
        build_supabase_settings(
            supabase_storage_endpoint_url=f"https://test-project-ref.storage.supabase.co{path}"
        )


@pytest.mark.parametrize("query", ["?token=secret", "?bucket=resolvex"])
def test_supabase_endpoint_rejects_query_string(query: str):
    with pytest.raises(ValidationError, match="SUPABASE_STORAGE_ENDPOINT_URL"):
        build_supabase_settings(
            supabase_storage_endpoint_url=(
                f"https://test-project-ref.storage.supabase.co/storage/v1/s3{query}"
            )
        )


@pytest.mark.parametrize("fragment", ["#section", "#access-token"])
def test_supabase_endpoint_rejects_fragment(fragment: str):
    with pytest.raises(ValidationError, match="SUPABASE_STORAGE_ENDPOINT_URL"):
        build_supabase_settings(
            supabase_storage_endpoint_url=(
                f"https://test-project-ref.storage.supabase.co/storage/v1/s3{fragment}"
            )
        )


@pytest.mark.parametrize(
    "hostname",
    [
        "bad_host.example.com",
        "-bad.example.com",
        "bad-.example.com",
        ".example.com",
        "example..com",
    ],
)
def test_supabase_endpoint_rejects_invalid_hostname(hostname: str):
    with pytest.raises(ValidationError, match="SUPABASE_STORAGE_ENDPOINT_URL"):
        build_supabase_settings(supabase_storage_endpoint_url=f"https://{hostname}/storage/v1/s3")


@pytest.mark.parametrize(
    "endpoint_url",
    [SUPABASE_ENDPOINT_URL, f"{SUPABASE_ENDPOINT_URL}/"],
)
def test_valid_https_supabase_endpoint_is_accepted(endpoint_url: str):
    settings = build_supabase_settings(supabase_storage_endpoint_url=endpoint_url)

    assert settings.supabase_storage_endpoint_url == SUPABASE_ENDPOINT_URL


def test_supabase_configuration_is_masked_in_settings_representations():
    settings = build_supabase_settings()

    assert SUPABASE_ACCESS_KEY_ID not in repr(settings)
    assert SUPABASE_SECRET_ACCESS_KEY not in repr(settings)
    assert SUPABASE_ACCESS_KEY_ID not in str(settings.supabase_storage_access_key_id)
    assert SUPABASE_SECRET_ACCESS_KEY not in str(settings.supabase_storage_secret_access_key)
    assert SUPABASE_ACCESS_KEY_ID not in repr(settings.model_dump())
    assert SUPABASE_SECRET_ACCESS_KEY not in repr(settings.model_dump())
    assert SUPABASE_ACCESS_KEY_ID not in settings.model_dump_json()
    assert SUPABASE_SECRET_ACCESS_KEY not in settings.model_dump_json()


def test_supabase_validation_errors_do_not_expose_submitted_credentials():
    with pytest.raises(ValidationError) as exc_info:
        build_supabase_settings(
            supabase_storage_access_key_id="submitted-access-key-id",
            supabase_storage_secret_access_key=None,
        )

    assert "submitted-access-key-id" not in str(exc_info.value)
    assert SUPABASE_SECRET_ACCESS_KEY not in str(exc_info.value)
    assert "SUPABASE_STORAGE_SECRET_ACCESS_KEY" in str(exc_info.value)


def test_supabase_configuration_is_loaded_from_environment(monkeypatch):
    monkeypatch.setenv("ATTACHMENT_STORAGE_BACKEND", "supabase")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET_NAME", SUPABASE_BUCKET_NAME)
    monkeypatch.setenv("SUPABASE_STORAGE_ENDPOINT_URL", SUPABASE_ENDPOINT_URL)
    monkeypatch.setenv("SUPABASE_STORAGE_REGION", SUPABASE_REGION)
    monkeypatch.setenv("SUPABASE_STORAGE_ACCESS_KEY_ID", SUPABASE_ACCESS_KEY_ID)
    monkeypatch.setenv("SUPABASE_STORAGE_SECRET_ACCESS_KEY", SUPABASE_SECRET_ACCESS_KEY)

    settings = Settings(_env_file=None, environment="test", secret_key=TEST_SECRET)

    assert settings.attachment_storage_backend == "supabase"
    assert settings.supabase_storage_bucket_name == SUPABASE_BUCKET_NAME
    assert settings.supabase_storage_endpoint_url == SUPABASE_ENDPOINT_URL
    assert settings.supabase_storage_region == SUPABASE_REGION
    assert settings.supabase_storage_access_key_id is not None
    assert settings.supabase_storage_access_key_id.get_secret_value() == SUPABASE_ACCESS_KEY_ID
    assert settings.supabase_storage_secret_access_key is not None
    assert (
        settings.supabase_storage_secret_access_key.get_secret_value() == SUPABASE_SECRET_ACCESS_KEY
    )
