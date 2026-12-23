import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.http_security import SecurityHeadersMiddleware
from app.main import _configure_middleware, _documentation_urls, app

CORS_ORIGIN = "https://frontend.example"


def _assert_security_headers(response) -> None:
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"


def _build_cors_test_app(allowed_origins: list[str]) -> FastAPI:
    test_app = FastAPI()
    _configure_middleware(test_app, allowed_origins=allowed_origins)

    @test_app.get("/")
    def root() -> dict[str, bool]:
        return {"ok": True}

    return test_app


def test_security_headers_on_successful_response(client):
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    _assert_security_headers(response)


def test_security_headers_on_unauthorized_response(client):
    response = client.get("/api/v1/auth/me")

    assert response.status_code == 401
    _assert_security_headers(response)


def test_security_headers_on_not_found_response(client):
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    _assert_security_headers(response)


def test_security_headers_on_validation_response(client):
    response = client.post(
        "/api/v1/auth/register",
        json={"full_name": "Test Customer", "email": "bad", "password": "PWD-777"},
    )

    assert response.status_code == 422
    _assert_security_headers(response)


def test_hsts_is_absent_by_default(client):
    response = client.get("/api/v1/health")

    assert "strict-transport-security" not in response.headers


def test_hsts_is_emitted_when_configured():
    test_app = FastAPI()
    test_app.add_middleware(SecurityHeadersMiddleware, hsts_max_age=31_536_000)

    @test_app.get("/")
    def root() -> dict[str, bool]:
        return {"ok": True}

    with TestClient(test_app) as test_client:
        response = test_client.get("/")

    assert response.status_code == 200
    assert response.headers["strict-transport-security"] == "max-age=31536000"


def test_oversized_json_request_is_rejected(client):
    body = b'{"full_name":"' + (b"a" * settings.max_request_body_size_bytes) + b'"}'

    response = client.post(
        "/api/v1/auth/register",
        content=body,
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/tickets/1/attachments",
        "/api/v1/tickets/1/internal-notes/1/attachments",
    ],
)
def test_oversized_unauthenticated_upload_is_rejected_before_auth(client, path):
    content = b"%PDF-" + (b"0" * (settings.attachment_max_size_bytes + (64 * 1024)))

    response = client.post(
        path,
        files={"file": ("large.pdf", content, "application/pdf")},
    )

    assert response.status_code == 413, response.text


def test_chunked_request_exceeding_limit_is_rejected(client):
    def oversized_body():
        for _ in range(3):
            yield b"a" * (512 * 1024)

    response = client.post(
        "/api/v1/auth/register",
        content=oversized_body(),
        headers={"Content-Type": "application/json"},
    )

    assert response.request.headers["transfer-encoding"] == "chunked"
    assert response.status_code == 413


def test_cors_is_disabled_by_default(client):
    origin = "https://frontend.example"

    response = client.get("/api/v1/health", headers={"Origin": origin})
    assert "access-control-allow-origin" not in response.headers
    _assert_security_headers(response)

    preflight = client.options(
        "/api/v1/auth/register",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
        },
    )
    assert preflight.status_code == 400
    assert "access-control-allow-origin" not in preflight.headers
    _assert_security_headers(preflight)


def test_app_orders_cors_inside_security_headers_middleware():
    middleware_classes = [middleware.cls for middleware in app.user_middleware]

    assert middleware_classes.index(SecurityHeadersMiddleware) < middleware_classes.index(
        CORSMiddleware
    )


def test_cors_allows_configured_origin():
    test_app = _build_cors_test_app([CORS_ORIGIN])

    with TestClient(test_app) as test_client:
        response = test_client.get("/", headers={"Origin": CORS_ORIGIN})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == CORS_ORIGIN
    assert "access-control-allow-credentials" not in response.headers
    _assert_security_headers(response)


def test_cors_uses_exact_origin_matching():
    test_app = _build_cors_test_app([CORS_ORIGIN])

    with TestClient(test_app) as test_client:
        responses = [
            test_client.get("/", headers={"Origin": origin})
            for origin in (f"{CORS_ORIGIN}.evil.example", "http://frontend.example")
        ]

    for response in responses:
        assert response.status_code == 200
        assert "access-control-allow-origin" not in response.headers
        _assert_security_headers(response)


def test_cors_preflight_allows_configured_methods_headers_and_max_age():
    test_app = _build_cors_test_app([CORS_ORIGIN])

    with TestClient(test_app) as test_client:
        response = test_client.options(
            "/",
            headers={
                "Origin": CORS_ORIGIN,
                "Access-Control-Request-Method": "PATCH",
                "Access-Control-Request-Headers": "Authorization, Content-Type",
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == CORS_ORIGIN
    methods = {
        method.strip() for method in response.headers["access-control-allow-methods"].split(",")
    }
    assert methods == {"GET", "POST", "PATCH", "DELETE", "OPTIONS"}
    allowed_headers = {
        header.strip().lower()
        for header in response.headers["access-control-allow-headers"].split(",")
    }
    assert {"authorization", "content-type"} <= allowed_headers
    assert response.headers["access-control-max-age"] == "600"
    assert "access-control-allow-credentials" not in response.headers
    _assert_security_headers(response)


@pytest.mark.parametrize(
    ("origin", "method", "requested_headers"),
    [
        ("https://evil.example", "GET", None),
        (CORS_ORIGIN, "PUT", None),
        (CORS_ORIGIN, "GET", "X-Custom-Header"),
    ],
)
def test_cors_preflight_rejects_disallowed_requests(
    origin: str, method: str, requested_headers: str | None
):
    test_app = _build_cors_test_app([CORS_ORIGIN])
    headers = {
        "Origin": origin,
        "Access-Control-Request-Method": method,
    }
    if requested_headers is not None:
        headers["Access-Control-Request-Headers"] = requested_headers

    with TestClient(test_app) as test_client:
        response = test_client.options("/", headers=headers)

    assert response.status_code == 400
    if origin != CORS_ORIGIN:
        assert "access-control-allow-origin" not in response.headers
    _assert_security_headers(response)


def test_validation_errors_do_not_echo_submitted_values(client):
    submitted_password = "PWD-777"
    submitted_email = "submitted-email-value"

    response = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Test Customer",
            "email": submitted_email,
            "password": submitted_password,
        },
    )

    assert response.status_code == 422
    errors = response.json()["detail"]
    assert all("input" not in error for error in errors)
    assert submitted_password not in response.text
    assert submitted_email not in response.text

    password_error = next(error for error in errors if error["loc"] == ["body", "password"])
    assert password_error["type"] == "string_too_short"
    assert password_error["msg"] == "String should have at least 8 characters"
    assert password_error["ctx"] == {"min_length": 8}


def test_unhandled_exception_returns_generic_500():
    sentinel = object()
    original_override = app.dependency_overrides.get(get_current_user, sentinel)

    def fail_authentication():
        raise RuntimeError("failure while opening C:\\private\\resolvex.db")

    app.dependency_overrides[get_current_user] = fail_authentication
    try:
        with TestClient(app, raise_server_exceptions=False) as test_client:
            response = test_client.get("/api/v1/auth/me")
    finally:
        if original_override is sentinel:
            app.dependency_overrides.pop(get_current_user, None)
        else:
            app.dependency_overrides[get_current_user] = original_override

    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    assert "RuntimeError" not in response.text
    assert "C:\\private" not in response.text
    assert "resolvex.db" not in response.text


def test_documentation_is_disabled_only_in_production():
    assert _documentation_urls("production") == {
        "docs_url": None,
        "redoc_url": None,
        "openapi_url": None,
    }
    assert _documentation_urls("development")["docs_url"] == "/docs"
    assert _documentation_urls("test")["docs_url"] == "/docs"


def test_documentation_is_available_in_test_environment(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200
    assert client.get("/openapi.json").status_code == 200
