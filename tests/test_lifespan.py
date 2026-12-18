import asyncio

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.core.rate_limit import RateLimiterUnavailableError


class RecordingEngine:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def dispose(self) -> None:
        self.events.append("engine.dispose")


class RecordingLimiter:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def close(self) -> None:
        self.events.append("redis.close")


def test_lifespan_closes_redis_and_disposes_engine(monkeypatch):
    events: list[str] = []
    limiter = RecordingLimiter(events)
    monkeypatch.setattr(main_module, "engine", RecordingEngine(events))
    monkeypatch.setattr(main_module, "initialize_rate_limiter", lambda _settings: limiter)

    with TestClient(main_module.app) as client:
        assert client.get("/api/v1/health").status_code == 200
        assert events == []

    assert events == ["redis.close", "engine.dispose"]


def test_lifespan_disposes_engine_when_startup_fails(monkeypatch):
    events: list[str] = []
    monkeypatch.setattr(main_module, "engine", RecordingEngine(events))

    def fail_startup(_settings):
        raise RateLimiterUnavailableError("startup failure")

    monkeypatch.setattr(main_module, "initialize_rate_limiter", fail_startup)

    with pytest.raises(RuntimeError, match="Rate limiter backend is unavailable"):
        with TestClient(main_module.app):
            pass

    assert events == ["engine.dispose"]


def test_lifespan_cleans_up_when_shutdown_raises(monkeypatch):
    events: list[str] = []
    limiter = RecordingLimiter(events)
    monkeypatch.setattr(main_module, "engine", RecordingEngine(events))
    monkeypatch.setattr(main_module, "initialize_rate_limiter", lambda _settings: limiter)

    async def run_lifespan() -> None:
        async with main_module.lifespan(main_module.app):
            raise RuntimeError("shutdown failure")

    with pytest.raises(RuntimeError, match="shutdown failure"):
        asyncio.run(run_lifespan())

    assert events == ["redis.close", "engine.dispose"]


def test_lifespan_closes_attachment_storage_after_engine(monkeypatch):
    events: list[str] = []
    limiter = RecordingLimiter(events)
    monkeypatch.setattr(main_module, "engine", RecordingEngine(events))
    monkeypatch.setattr(main_module, "initialize_rate_limiter", lambda _settings: limiter)
    monkeypatch.setattr(
        main_module,
        "close_attachment_storage",
        lambda: events.append("attachments.close"),
    )

    with TestClient(main_module.app) as client:
        assert client.get("/api/v1/health").status_code == 200

    assert events == ["redis.close", "engine.dispose", "attachments.close"]
