import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

import jwt
from jwt.exceptions import InvalidTokenError
from pwdlib import PasswordHash

from app.core.config import settings

password_hash = PasswordHash.recommended()

DUMMY_PASSWORD = secrets.token_urlsafe(32)
DUMMY_PASSWORD_HASH = password_hash.hash(DUMMY_PASSWORD)
REQUIRED_TOKEN_CLAIMS = ("sub", "iat", "exp", "iss", "aud", "jti", "typ")


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return password_hash.verify(plain_password, hashed_password)


def create_access_token(subject: str, expires_delta: timedelta | None = None) -> str:
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.access_token_expire_minutes))
    payload: dict[str, Any] = {
        "sub": subject,
        "iat": now,
        "exp": expire,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "jti": str(uuid4()),
        "typ": "access",
    }
    return jwt.encode(
        payload,
        settings.secret_key.get_secret_value(),
        algorithm=settings.algorithm,
        headers={"typ": "JWT"},
    )


def decode_access_token(token: str) -> dict[str, Any]:
    header = jwt.get_unverified_header(token)
    if header.get("typ") != "JWT":
        raise InvalidTokenError("Invalid token header type")

    payload = jwt.decode(
        token,
        settings.secret_key.get_secret_value(),
        algorithms=[settings.algorithm],
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
        options={"require": list(REQUIRED_TOKEN_CLAIMS)},
    )
    if payload.get("typ") != "access":
        raise InvalidTokenError("Invalid token type")

    jti = payload.get("jti")
    if not isinstance(jti, str) or not jti:
        raise InvalidTokenError("Invalid token identifier")
    try:
        UUID(jti)
    except ValueError, AttributeError, TypeError:
        raise InvalidTokenError("Invalid token identifier") from None

    return payload
