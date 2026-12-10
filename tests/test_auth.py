def register_customer(client, email="customer@example.com"):
    return client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Test Customer",
            "email": email,
            "password": "StrongPass123!",
        },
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


def test_login_and_read_profile(client):
    register_customer(client)
    login = client.post(
        "/api/v1/auth/login",
        data={"username": "customer@example.com", "password": "StrongPass123!"},
    )
    assert login.status_code == 200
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
    login = client.post(
        "/api/v1/auth/login",
        data={"username": "customer@example.com", "password": "StrongPass123!"},
    )
    token = login.json()["access_token"]

    response = client.get(
        "/api/v1/users",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403
