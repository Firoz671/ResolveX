from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TypedDict

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.http_security import SecurityHeadersMiddleware
from app.core.rate_limit import (
    RateLimiterUnavailableError,
    clear_active_rate_limiter,
    initialize_rate_limiter,
    set_active_rate_limiter,
)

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
    try:
        limiter = initialize_rate_limiter(settings)
    except RateLimiterUnavailableError:
        raise RuntimeError("Rate limiter backend is unavailable") from None
    set_active_rate_limiter(limiter)
    try:
        yield
    finally:
        clear_active_rate_limiter(limiter)
        limiter.close()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Helpdesk and Customer Support Management API",
    debug=settings.debug,
    max_body_size=settings.max_request_body_size_bytes,
    **_documentation_urls(settings.environment),
    lifespan=lifespan,
)
app.add_middleware(
    SecurityHeadersMiddleware,
    hsts_max_age=settings.hsts_max_age_seconds,
)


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
