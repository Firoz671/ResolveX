import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import jwt
import pytest

from app.core import security
from app.core.config import settings
from app.core.security import create_access_token, decode_access_token

PASSWORD = "StrongPass123!"


def register_customer(client, email: str = "customer@example.com"):
    return client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Test Customer",
            "email": email,
            "password": PASSWORD,
        },
    )


def login(client, email: str = "customer@example.com", password: str = PASSWORD):
    return client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": password},
    )


def create_signed_token(
    subject: str,
    *,
    remove_claims: tuple[str, ...] = (),
    overrides: dict[str, object] | None = None,
    header: dict[str, object] | None = None,
    algorithm: str | None = None,
    signing_key: str | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, object] = {
        "sub": subject,
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "jti": str(uuid4()),
        "typ": "access",
    }
    if overrides:
        payload.update(overrides)
    for claim in remove_claims:
        payload.pop(claim, None)
    return jwt.encode(
        payload,
        signing_key or settings.secret_key.get_secret_value(),
        algorithm=algorithm or settings.algorithm,
        headers=header if header is not None else {"typ": "JWT"},
    )


def get_user_id(client) -> int:
    assert register_customer(client).status_code == 201
    response = login(client)
    assert response.status_code == 200
    token = response.json()["access_token"]
    claims = jwt.decode(
        token,
        settings.secret_key.get_secret_value(),
        algorithms=[settings.algorithm],
        audience=settings.jwt_audience,
        issuer=settings.jwt_issuer,
    )
    return int(claims["sub"])


def test_new_access_tokens_contain_all_required_claims_and_unique_jti():
    first_token = create_access_token(subject="42")
    second_token = create_access_token(subject="42")

    for token in (first_token, second_token):
        header = jwt.get_unverified_header(token)
        assert header["alg"] == settings.algorithm
        assert header["typ"] == "JWT"

        payload = decode_access_token(token)
        assert payload["sub"] == "42"
        assert payload["iss"] == "resolvex"
        assert payload["aud"] == "resolvex-api"
        assert payload["typ"] == "access"
        assert isinstance(payload["iat"], int)
        assert isinstance(payload["exp"], int)
        assert isinstance(payload["jti"], str)
        assert UUID(payload["jti"])

    first_jti = decode_access_token(first_token)["jti"]
    second_jti = decode_access_token(second_token)["jti"]
    assert first_jti != second_jti


@pytest.mark.parametrize("claim", security.REQUIRED_TOKEN_CLAIMS)
def test_missing_required_claim_is_rejected(client, claim: str):
    user_id = get_user_id(client)
    token = create_signed_token(str(user_id), remove_claims=(claim,))

    response = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401
    assert response.json() == {"detail": "Could not validate credentials"}
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "wrong-issuer"},
        {"iss": ""},
        {"aud": "wrong-audience"},
        {"aud": ""},
        {"aud": []},
        {"typ": "refresh"},
        {"typ": "JWT"},
        {"typ": ""},
        {"typ": None},
        {"jti": "not-a-uuid"},
        {"jti": ""},
        {"jti": "   "},
        {"jti": 1234},
        {"jti": None},
        {"jti": str(uuid4()) + "-suffix"},
    ],
)
def test_invalid_or_empty_claims_are_rejected(client, overrides):
    user_id = get_user_id(client)
    token = create_signed_token(str(user_id), overrides=overrides)

    response = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401
    assert response.json() == {"detail": "Could not validate credentials"}
    assert response.headers["www-authenticate"] == "Bearer"


def test_partial_legacy_claims_are_rejected(client):
    user_id = get_user_id(client)
    token = create_signed_token(
        str(user_id),
        remove_claims=("jti", "typ"),
    )

    response = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


def test_legacy_token_without_hardened_claims_is_rejected(client):
    user_id = get_user_id(client)
    now = datetime.now(timezone.utc)
    legacy_token = jwt.encode(
        {
            "sub": str(user_id),
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        settings.secret_key.get_secret_value(),
        algorithm=settings.algorithm,
    )

    response = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {legacy_token}"},
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Could not validate credentials"}


@pytest.mark.parametrize(
    "header",
    [
        {"typ": "jwt"},
        {"typ": "access"},
        {"typ": "JWE"},
        {"typ": None},
    ],
)
def test_header_typ_must_be_jwt(client, header):
    user_id = get_user_id(client)
    token = create_signed_token(str(user_id), header=header)

    response = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


def test_tampered_expired_and_algorithm_confusion_tokens_are_rejected(client):
    user_id = get_user_id(client)
    valid_token = create_access_token(subject=str(user_id))
    header, payload, signature = valid_token.split(".")
    tampered_token = f"{header}.{payload}.{signature[:-1]}{'A' if signature[-1] != 'A' else 'B'}"
    expired_token = create_access_token(
        subject=str(user_id),
        expires_delta=timedelta(seconds=-1),
    )
    wrong_algorithm_token = create_signed_token(
        str(user_id),
        algorithm="HS512",
        signing_key="x" * 64,
    )

    for token in (tampered_token, expired_token, wrong_algorithm_token, "not-a-jwt"):
        response = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 401, token
        assert response.json() == {"detail": "Could not validate credentials"}
        assert response.headers["www-authenticate"] == "Bearer"


def test_unknown_account_performs_dummy_password_verification(client, monkeypatch):
    calls: list[tuple[str, str]] = []

    def recording_verify(password: str, hashed_password: str) -> bool:
        calls.append((password, hashed_password))
        return False

    monkeypatch.setattr(security, "verify_password", recording_verify)

    response = login(client, email="missing@example.com", password="UnknownPass123!")

    assert response.status_code == 401
    assert calls == [("UnknownPass123!", security.DUMMY_PASSWORD_HASH)]
    assert security.DUMMY_PASSWORD_HASH != ""


def test_unknown_email_and_wrong_password_responses_are_identical(client):
    assert register_customer(client, "existing@example.com").status_code == 201

    unknown_response = login(client, email="missing@example.com", password="WrongPass123!")
    wrong_password_response = login(
        client,
        email="existing@example.com",
        password="WrongPass123!",
    )

    assert unknown_response.status_code == wrong_password_response.status_code == 401
    assert unknown_response.content == wrong_password_response.content
    assert unknown_response.headers == wrong_password_response.headers


def test_inactive_account_still_returns_403_only_after_valid_credentials(client, session_factory):
    assert register_customer(client, "inactive@example.com").status_code == 201
    from app.models import User

    with session_factory() as db:
        user = db.query(User).filter(User.email == "inactive@example.com").one()
        user.is_active = False
        db.commit()

    wrong_password = login(client, email="inactive@example.com", password="WrongPass123!")
    assert wrong_password.status_code == 401

    valid_password = login(client, email="inactive@example.com", password=PASSWORD)
    assert valid_password.status_code == 403
    assert valid_password.json()["detail"] == "This account is inactive"


def test_authentication_secrets_are_not_logged(client, caplog):
    email = "secret-user@example.com"
    unknown_email = "secret-missing@example.com"
    password = "SuperSecretPass123!"
    assert register_customer(client, email).status_code == 201
    token = login(client, email=email, password=PASSWORD).json()["access_token"]

    with caplog.at_level(logging.DEBUG):
        login(client, email=email, password=password)
        login(client, email=unknown_email, password=password)
        client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Test Customer",
                "email": "bad-email",
                "password": password,
            },
        )

    assert password not in caplog.text
    assert token not in caplog.text
    assert email not in caplog.text
    assert unknown_email not in caplog.text
    assert settings.secret_key.get_secret_value() not in caplog.text
