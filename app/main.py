from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import TypedDict

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import close_attachment_storage
from app.api.v1.router import api_router
from app.core.config import settings
from app.core.http_security import SecurityHeadersMiddleware
from app.core.rate_limit import (
    RateLimiter,
    RateLimiterUnavailableError,
    clear_active_rate_limiter,
    get_active_rate_limiter,
    initialize_rate_limiter,
    set_active_rate_limiter,
)
from app.db.session import engine

_SAFE_VALIDATION_CONTEXT_FIELDS = frozenset(
    {
        "error",
        "expected",
        "ge",
        "gt",
        "le",
        "lt",
        "max_length",
        "min_length",
        "pattern",
        "reason",
    }
)


class DocumentationURLs(TypedDict):
    docs_url: str | None
    redoc_url: str | None
    openapi_url: str | None


CORS_ALLOWED_METHODS = ("GET", "POST", "PATCH", "DELETE", "OPTIONS")
CORS_ALLOWED_HEADERS = ("Authorization", "Content-Type")
CORS_MAX_AGE_SECONDS = 600


def _documentation_urls(environment: str) -> DocumentationURLs:
    if environment == "production":
        return {"docs_url": None, "redoc_url": None, "openapi_url": None}
    return {"docs_url": "/docs", "redoc_url": "/redoc", "openapi_url": "/openapi.json"}


def _sanitize_validation_context(context: object) -> dict[str, object]:
    if not isinstance(context, dict):
        return {}
    return {
        key: value
        for key, value in context.items()
        if isinstance(key, str)
        and key in _SAFE_VALIDATION_CONTEXT_FIELDS
        and (value is None or isinstance(value, (str, int, float, bool)))
    }


def _sanitize_validation_errors(exc: RequestValidationError) -> list[dict[str, object]]:
    sanitized: list[dict[str, object]] = []
    for error in exc.errors():
        cleaned = {key: value for key, value in error.items() if key != "input"}
        if "ctx" in cleaned:
            context = _sanitize_validation_context(cleaned["ctx"])
            if context:
                cleaned["ctx"] = context
            else:
                cleaned.pop("ctx")
        sanitized.append(cleaned)
    return sanitized


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    limiter: RateLimiter | None = None
    try:
        try:
            limiter = initialize_rate_limiter(settings)
        except RateLimiterUnavailableError:
            raise RuntimeError("Rate limiter backend is unavailable") from None
        set_active_rate_limiter(limiter)
        yield
    finally:
        try:
            if limiter is not None:
                try:
                    clear_active_rate_limiter(limiter)
                finally:
                    limiter.close()
        finally:
            try:
                engine.dispose()
            finally:
                close_attachment_storage()


def _configure_middleware(application: FastAPI, *, allowed_origins: Sequence[str]) -> None:
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(allowed_origins),
        allow_credentials=False,
        allow_methods=list(CORS_ALLOWED_METHODS),
        allow_headers=list(CORS_ALLOWED_HEADERS),
        max_age=CORS_MAX_AGE_SECONDS,
    )
    # add_middleware inserts at the front, so adding SecurityHeadersMiddleware last
    # keeps it outermost and ensures preflight responses receive security headers.
    application.add_middleware(
        SecurityHeadersMiddleware,
        hsts_max_age=settings.hsts_max_age_seconds,
    )


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Helpdesk and Customer Support Management API",
    debug=settings.debug,
    max_body_size=settings.max_request_body_size_bytes,
    **_documentation_urls(settings.environment),
    lifespan=lifespan,
)
_configure_middleware(app, allowed_origins=settings.cors_allowed_origins)


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"detail": _sanitize_validation_errors(exc)},
    )


app.include_router(api_router, prefix="/api/v1")


@app.get("/api/v1/health", tags=["Health"])
def health_check() -> dict[str, str]:
    return {"status": "healthy", "service": settings.app_name}


def _check_database() -> None:
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))


def _check_redis() -> None:
    get_active_rate_limiter().ping()


@app.get("/api/v1/ready", tags=["Health"])
def readiness_check() -> JSONResponse:
    checks = {"database": "ok", "redis": "ok"}
    ready = True

    try:
        _check_database()
    except Exception:
        checks["database"] = "unavailable"
        ready = False

    try:
        _check_redis()
    except Exception:
        checks["redis"] = "unavailable"
        ready = False

    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "not_ready",
            "checks": checks,
        },
    )
