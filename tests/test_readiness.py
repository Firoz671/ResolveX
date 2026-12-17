import app.main as main_module
from app.core.rate_limit import RateLimiterUnavailableError


class FailingEngine:
    def __init__(self, message: str) -> None:
        self.message = message

    def connect(self):
        raise RuntimeError(self.message)

    def dispose(self) -> None:
        return None


class FailingLimiter:
    def __init__(self, message: str) -> None:
        self.message = message

    def ping(self) -> None:
        raise RateLimiterUnavailableError(self.message)

    def close(self) -> None:
        return None


def test_readiness_reports_healthy_dependencies(client):
    response = client.get("/api/v1/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"database": "ok", "redis": "ok"},
    }


def test_readiness_returns_503_when_database_is_unavailable(client, monkeypatch):
    secret = "postgresql://resolvex:readiness-db-secret@db:5432/resolvex"
    monkeypatch.setattr(main_module, "engine", FailingEngine(secret))

    response = client.get("/api/v1/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"database": "unavailable", "redis": "ok"},
    }
    assert secret not in response.text
    assert "readiness-db-secret" not in response.text


def test_readiness_returns_503_when_redis_is_unavailable(client, monkeypatch):
    secret = "redis://:readiness-redis-secret@redis:6379/0"
    monkeypatch.setattr(main_module, "get_active_rate_limiter", lambda: FailingLimiter(secret))

    response = client.get("/api/v1/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"database": "ok", "redis": "unavailable"},
    }
    assert secret not in response.text
    assert "readiness-redis-secret" not in response.text


def test_readiness_returns_503_when_both_dependencies_are_unavailable(client, monkeypatch):
    monkeypatch.setattr(main_module, "engine", FailingEngine("database failure"))
    monkeypatch.setattr(
        main_module,
        "get_active_rate_limiter",
        lambda: FailingLimiter("redis failure"),
    )

    response = client.get("/api/v1/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"database": "unavailable", "redis": "unavailable"},
    }


def test_liveness_does_not_depend_on_database_or_redis(client, monkeypatch):
    monkeypatch.setattr(main_module, "engine", FailingEngine("database failure"))
    monkeypatch.setattr(
        main_module,
        "get_active_rate_limiter",
        lambda: FailingLimiter("redis failure"),
    )

    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
