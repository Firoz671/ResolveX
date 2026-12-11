from datetime import timedelta

import pytest

from app.core.security import create_access_token
from app.models import User

PASSWORD = "StrongPass123!"


def register_customer(client, email="customer@example.com"):
    return client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Test Customer",
            "email": email,
            "password": PASSWORD,
        },
    )


def login_customer(client, email="customer@example.com"):
    return client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": PASSWORD},
    )


def test_health_check(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_register_customer(client):
    response = register_customer(client)
    assert response.status_code == 201
    data = response.json()
    assert data["email"] == "customer@example.com"
    assert data["role"] == "customer"
    assert "hashed_password" not in data


def test_duplicate_email_rejected(client):
    register_customer(client)
    response = register_customer(client)
    assert response.status_code == 409


def test_duplicate_email_is_rejected_case_insensitively(client):
    created = register_customer(client, "customer@example.com")
    assert created.status_code == 201

    for duplicate in ("CUSTOMER@example.com", "Customer@Example.com"):
        response = register_customer(client, duplicate)
        assert response.status_code == 409, response.text


def test_registration_normalizes_email_to_lowercase(client):
    response = register_customer(client, "NEW.Customer@Example.com")

    assert response.status_code == 201, response.text
    assert response.json()["email"] == "new.customer@example.com"

    login = client.post(
        "/api/v1/auth/login",
        data={"username": "NEW.Customer@Example.com", "password": PASSWORD},
    )
    assert login.status_code == 200, login.text


def test_login_and_read_profile(client):
    register_customer(client)
    login = client.post(
        "/api/v1/auth/login",
        data={"username": "customer@example.com", "password": "StrongPass123!"},
    )
    assert login.status_code == 200
    assert login.json()["token_type"] == "bearer"
    token = login.json()["access_token"]

    profile = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert profile.status_code == 200
    assert profile.json()["email"] == "customer@example.com"


def test_profile_requires_token(client):
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401


def test_customer_cannot_list_users(client):
    register_customer(client)
    token = login_customer(client).json()["access_token"]

    response = client.get(
        "/api/v1/users",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403


def test_expired_access_token_is_rejected(client):
    register_customer(client)
    token = login_customer(client).json()["access_token"]
    profile = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    user_id = profile.json()["id"]
    expired = create_access_token(
        subject=str(user_id), expires_delta=timedelta(seconds=-1)
    )

    response = client.get(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {expired}"},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_invalid_and_missing_user_tokens_are_rejected(client):
    register_customer(client)
    missing_user_token = create_access_token(subject="999999")

    for token in ("not-a-jwt", missing_user_token):
        response = client.get(
            "/api/v1/tickets",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 401, token

    assert client.get("/api/v1/tickets").status_code == 401


@pytest.mark.parametrize("subject", ["", "not-an-int", "1.5", "-1", "0"])
def test_token_with_invalid_subject_is_rejected(client, subject):
    token = create_access_token(subject=subject)

    response = client.get(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


def test_inactive_user_cannot_log_in_or_use_an_existing_token(
    client, session_factory
):
    register_customer(client)
    token = login_customer(client).json()["access_token"]
    profile = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    user_id = profile.json()["id"]

    with session_factory() as db:
        user = db.get(User, user_id)
        user.is_active = False
        db.commit()

    login = login_customer(client)
    assert login.status_code == 403
    assert login.json()["detail"] == "This account is inactive"

    response = client.get(
        "/api/v1/tickets",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401
