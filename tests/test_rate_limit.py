import math
import threading
from collections.abc import Callable
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from redis.exceptions import ConnectionError as RedisConnectionError
from starlette.requests import Request

from app.api.deps import get_client_ip, get_db, get_rate_limiter
from app.core import security
from app.core.config import Settings, settings
from app.core.rate_limit import (
    InMemoryRateLimiter,
    RateLimiterUnavailableError,
    RedisRateLimiter,
    get_active_rate_limiter,
    hash_account_identifier,
    initialize_rate_limiter,
    login_account_key,
    login_ip_key,
    normalize_account_identifier,
    registration_ip_key,
)
from app.main import app

PASSWORD = "StrongPass123!"
TEST_SECRET = "test-only-0123456789abcdef0123456789abcdef"
POSTGRES_URL = "postgresql+psycopg://resolvex:placeholder@localhost:5432/resolvex"


class FakeClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeRedis:
    """Locked in-memory stand-in for the single Lua script used by RedisRateLimiter."""

    def __init__(
        self,
        clock: Callable[[], float] | None = None,
        *,
        fail_eval: bool = False,
        fail_ping: bool = False,
        ping_result: bool = True,
    ) -> None:
        self.clock = clock or FakeClock()
        self.fail_eval = fail_eval
        self.fail_ping = fail_ping
        self.ping_result = ping_result
        self.lock = threading.Lock()
        self.hashes: dict[str, dict[str, int]] = {}
        self.expiries: dict[str, int] = {}
        self.eval_calls: list[tuple[str, str, tuple[object, ...]]] = []
        self.pings = 0
        self.closed = False

    def _now_ms(self) -> int:
        return int(self.clock() * 1000)

    @staticmethod
    def _ceil_seconds(ms: int) -> int:
        if ms <= 0:
            return 1
        return math.floor((ms + 999) / 1000)

    def _prune_locked(
        self,
        key: str,
        now: int,
        resolution_ttl_seconds: int,
    ) -> tuple[int, int, int, int | None]:
        state = self.hashes.get(key)
        if state is None:
            return 0, 0, 0, None
        failed = state.get("failed", 0)
        window_until = state.get("window_until", 0)
        if failed <= 0 or window_until <= now:
            state.pop("failed", None)
            state.pop("window_until", None)
            failed = 0
            window_until = 0
        pending_count = 0
        earliest_pending: int | None = None
        for field in list(state):
            if field.startswith("pending:"):
                expires = state[field]
                if expires <= now:
                    del state[field]
                    token = field[len("pending:") :]
                    if f"resolved:{token}" not in state:
                        state[f"expired:{token}"] = now + resolution_ttl_seconds * 1000
                else:
                    pending_count += 1
                    if earliest_pending is None or expires < earliest_pending:
                        earliest_pending = expires
            elif field.startswith("expired:") and state[field] <= now:
                del state[field]
            elif field.startswith("resolved:") and state[field] <= now:
                del state[field]
        if not state:
            self.hashes.pop(key, None)
        return failed, window_until, pending_count, earliest_pending

    def _sync_expiry_locked(
        self,
        key: str,
        window_until: int,
        now: int,
        resolution_ttl_seconds: int,
    ) -> None:
        state = self.hashes.get(key)
        if not state:
            self.expiries.pop(key, None)
            return
        max_expiry = window_until
        for field, expires in state.items():
            if field.startswith("pending:"):
                deadline = expires + resolution_ttl_seconds * 1000
                if deadline > max_expiry:
                    max_expiry = deadline
            elif field.startswith(("expired:", "resolved:")) and expires > max_expiry:
                max_expiry = expires
        if max_expiry > now:
            self.expiries[key] = max_expiry
        else:
            self.hashes.pop(key, None)
            self.expiries.pop(key, None)

    def _denial_retry_seconds(
        self,
        *,
        failed: int,
        window_until: int,
        earliest_pending: int | None,
        pending_count: int,
        limit: int,
        window_seconds: int,
        now: int,
    ) -> int:
        if failed >= limit:
            retry_ms = window_until - now
        elif pending_count > 0 and earliest_pending is not None:
            retry_ms = earliest_pending - now
            if failed > 0 and 0 < window_until - now < retry_ms:
                retry_ms = window_until - now
        else:
            retry_ms = window_seconds * 1000
        return self._ceil_seconds(retry_ms)

    def _apply_locked(
        self,
        key: str,
        op: str,
        limit: int,
        window_seconds: int,
        token: str,
        reservation_ttl_seconds: int,
        resolution_ttl_seconds: int,
    ) -> list[int]:
        now = self._now_ms()
        failed, window_until, pending_count, earliest_pending = self._prune_locked(
            key,
            now,
            resolution_ttl_seconds,
        )
        self._sync_expiry_locked(key, window_until, now, resolution_ttl_seconds)
        state = self.hashes.get(key, {})
        if op == "hit":
            if failed > 0 and window_until > now:
                failed += 1
            else:
                failed = 1
                window_until = now + window_seconds * 1000
            state["failed"] = failed
            state["window_until"] = window_until
            self.hashes[key] = state
            self._sync_expiry_locked(key, window_until, now, resolution_ttl_seconds)
            if failed <= limit:
                return [1, 0]
            return [0, self._ceil_seconds(window_until - now)]
        if op == "check":
            if failed + pending_count < limit:
                return [1, 0]
            return [
                0,
                self._denial_retry_seconds(
                    failed=failed,
                    window_until=window_until,
                    earliest_pending=earliest_pending,
                    pending_count=pending_count,
                    limit=limit,
                    window_seconds=window_seconds,
                    now=now,
                ),
            ]
        if op == "record_failure":
            if failed > 0 and window_until > now:
                failed += 1
            else:
                failed = 1
                window_until = now + window_seconds * 1000
            state["failed"] = failed
            state["window_until"] = window_until
            self.hashes[key] = state
            self._sync_expiry_locked(key, window_until, now, resolution_ttl_seconds)
            return [failed]
        if op == "reserve":
            if failed + pending_count >= limit:
                return [
                    0,
                    self._denial_retry_seconds(
                        failed=failed,
                        window_until=window_until,
                        earliest_pending=earliest_pending,
                        pending_count=pending_count,
                        limit=limit,
                        window_seconds=window_seconds,
                        now=now,
                    ),
                ]
            field = f"pending:{token}"
            state[field] = now + reservation_ttl_seconds * 1000
            self.hashes[key] = state
            self._sync_expiry_locked(key, window_until, now, resolution_ttl_seconds)
            return [1, 0]
        if op == "commit":
            resolved_field = f"resolved:{token}"
            pending_field = f"pending:{token}"
            expired_field = f"expired:{token}"
            if resolved_field in state:
                return [0]
            if pending_field not in state and expired_field not in state:
                return [0]
            state.pop(pending_field, None)
            state.pop(expired_field, None)
            if failed > 0 and window_until > now:
                failed += 1
            else:
                failed = 1
                window_until = now + window_seconds * 1000
            state["failed"] = failed
            state["window_until"] = window_until
            state[resolved_field] = now + resolution_ttl_seconds * 1000
            self.hashes[key] = state
            self._sync_expiry_locked(key, window_until, now, resolution_ttl_seconds)
            return [1]
        if op == "release":
            state.pop(f"pending:{token}", None)
            state.pop(f"expired:{token}", None)
            self._sync_expiry_locked(key, window_until, now, resolution_ttl_seconds)
            return [1]
        raise AssertionError(f"Unsupported fake Redis operation: {op}")

    def eval(self, script: str, numkeys: int, *keys_and_args: object) -> list[int]:
        if self.fail_eval:
            raise RedisConnectionError("redis unavailable")
        if numkeys != 1 or len(keys_and_args) < 7:
            raise AssertionError("Unexpected rate-limit script invocation")
        key, op = str(keys_and_args[0]), str(keys_and_args[1])
        with self.lock:
            self.eval_calls.append((script, key, keys_and_args[1:]))
            return self._apply_locked(
                key,
                op,
                int(keys_and_args[2]),
                int(keys_and_args[3]),
                str(keys_and_args[4]),
                int(keys_and_args[5]),
                int(keys_and_args[6]),
            )

    def ping(self) -> bool:
        self.pings += 1
        if self.fail_ping:
            raise RedisConnectionError("redis unavailable")
        return self.ping_result

    def close(self) -> None:
        self.closed = True


def make_production_settings(*, environment: str = "production") -> Settings:
    return Settings(
        _env_file=None,
        environment=environment,
        secret_key=TEST_SECRET,
        database_url=POSTGRES_URL,
        redis_url="redis://localhost:6379/0",
    )


def register_customer(client, email: str = "customer@example.com"):
    return client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Test Customer",
            "email": email,
            "password": PASSWORD,
        },
    )


def login_customer(client, email: str = "customer@example.com", password: str = PASSWORD):
    return client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": password},
    )


def test_account_keys_normalize_and_hash_identifiers():
    normalized = normalize_account_identifier("  Customer@Example.COM ")
    assert normalized == "customer@example.com"
    assert login_account_key("  Customer@Example.COM ") == login_account_key("customer@example.com")
    assert "customer@example.com" not in login_account_key("Customer@Example.com")
    assert hash_account_identifier(normalized) in login_account_key(normalized)
    assert login_ip_key("203.0.113.7") == "auth:login:ip:203.0.113.7"
    assert registration_ip_key("203.0.113.7") == "auth:register:ip:203.0.113.7"


def test_in_memory_limiter_rolls_over_configured_windows():
    clock = FakeClock()
    limiter = InMemoryRateLimiter(clock=clock)

    assert limiter.hit("key", limit=2, window_seconds=60).allowed
    clock.advance(30)
    assert limiter.hit("key", limit=2, window_seconds=60).allowed
    denied = limiter.hit("key", limit=2, window_seconds=60)
    assert not denied.allowed
    assert denied.retry_after_seconds == 30

    clock.advance(30)
    assert limiter.hit("key", limit=2, window_seconds=60).allowed


def test_in_memory_limiter_check_and_failure_accounting():
    clock = FakeClock()
    limiter = InMemoryRateLimiter(clock=clock)

    limiter.record_failure("account", window_seconds=900)
    limiter.record_failure("account", window_seconds=900)
    assert limiter.check("account", limit=3, window_seconds=900).allowed

    limiter.record_failure("account", window_seconds=900)
    denied = limiter.check("account", limit=3, window_seconds=900)
    assert not denied.allowed
    assert denied.retry_after_seconds == 900

    clock.advance(900)
    assert limiter.check("account", limit=3, window_seconds=900).allowed


def test_in_memory_limiter_cleans_up_expired_entries():
    clock = FakeClock()
    limiter = InMemoryRateLimiter(clock=clock)
    limiter.hit("expired", limit=1, window_seconds=10)
    limiter.hit("active", limit=1, window_seconds=20)
    clock.advance(10)

    limiter.cleanup_expired()

    assert set(limiter._entries) == {"active"}
    assert limiter.check("expired", limit=1, window_seconds=10).allowed


def test_in_memory_limiter_is_thread_safe():
    limiter = InMemoryRateLimiter()
    allowed_count = 0
    denied_count = 0
    result_lock = threading.Lock()
    barrier = threading.Barrier(8)

    def worker() -> None:
        nonlocal allowed_count, denied_count
        barrier.wait(timeout=10)
        for _ in range(25):
            decision = limiter.hit("shared", limit=100, window_seconds=60)
            with result_lock:
                if decision.allowed:
                    allowed_count += 1
                else:
                    denied_count += 1

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert all(not thread.is_alive() for thread in threads)
    assert allowed_count == 100
    assert denied_count == 100


def test_redis_limiter_uses_atomic_script_and_fixed_window_expiry():
    clock = FakeClock()
    fake = FakeRedis(clock=clock)
    limiter = RedisRateLimiter(fake)  # type: ignore[arg-type]

    assert limiter.hit("key", limit=2, window_seconds=60).allowed
    clock.advance(30)
    assert limiter.hit("key", limit=2, window_seconds=60).allowed

    denied = limiter.hit("key", limit=2, window_seconds=60)
    assert not denied.allowed
    assert denied.retry_after_seconds == 30
    assert [call[2][0] for call in fake.eval_calls] == ["hit", "hit", "hit"]

    clock.advance(30)
    assert limiter.hit("key", limit=2, window_seconds=60).allowed
    assert fake.hashes["key"]["failed"] == 1


def test_redis_limiter_check_and_record_failure_behavior():
    fake = FakeRedis()
    limiter = RedisRateLimiter(fake)  # type: ignore[arg-type]

    limiter.record_failure("account", window_seconds=900)
    limiter.record_failure("account", window_seconds=900)
    assert limiter.check("account", limit=3, window_seconds=900).allowed

    limiter.record_failure("account", window_seconds=900)
    denied = limiter.check("account", limit=3, window_seconds=900)
    assert not denied.allowed
    assert denied.retry_after_seconds == 900

    hit_denied = limiter.hit("key", limit=1, window_seconds=15)
    assert hit_denied.allowed
    assert not limiter.hit("key", limit=1, window_seconds=15).allowed


def make_clocked_limiter(
    backend: str,
    clock: FakeClock,
) -> InMemoryRateLimiter | RedisRateLimiter:
    if backend == "in_memory":
        return InMemoryRateLimiter(clock=clock)
    return RedisRateLimiter(FakeRedis(clock=clock))  # type: ignore[arg-type]


@pytest.mark.parametrize("backend", ["in_memory", "redis"])
def test_reservations_commit_release_and_duplicate_operations(backend):
    clock = FakeClock()
    limiter = make_clocked_limiter(backend, clock)
    key = "account"

    first = limiter.reserve_attempt(key, limit=2, window_seconds=900)
    second = limiter.reserve_attempt(key, limit=2, window_seconds=900)
    denied = limiter.reserve_attempt(key, limit=2, window_seconds=900)
    assert first.allowed and first.token is not None
    assert second.allowed and second.token is not None
    assert not denied.allowed
    assert denied.token is None
    assert denied.retry_after_seconds > 0

    assert limiter.commit_failure(key, first.token, window_seconds=900) is True
    assert limiter.commit_failure(key, first.token, window_seconds=900) is False
    assert not limiter.reserve_attempt(key, limit=2, window_seconds=900).allowed

    limiter.release_attempt(key, second.token)
    limiter.release_attempt(key, second.token)
    third = limiter.reserve_attempt(key, limit=2, window_seconds=900)
    assert third.allowed and third.token is not None

    assert limiter.commit_failure(key, third.token, window_seconds=900) is True
    limiter.release_attempt(key, third.token)
    assert not limiter.reserve_attempt(key, limit=2, window_seconds=900).allowed


@pytest.mark.parametrize("backend", ["in_memory", "redis"])
def test_commit_failure_ignores_unknown_and_released_tokens(backend):
    clock = FakeClock()
    limiter = make_clocked_limiter(backend, clock)
    key = "account"

    assert limiter.commit_failure(key, "unknown-token", window_seconds=900) is False
    assert limiter.check(key, limit=1, window_seconds=900).allowed

    reservation = limiter.reserve_attempt(key, limit=1, window_seconds=900)
    assert reservation.allowed and reservation.token is not None
    limiter.release_attempt(key, reservation.token)
    assert limiter.commit_failure(key, reservation.token, window_seconds=900) is False
    assert limiter.check(key, limit=1, window_seconds=900).allowed


@pytest.mark.parametrize("backend", ["in_memory", "redis"])
def test_expired_reservations_recover_capacity_without_counting_abandoned_attempts(backend):
    clock = FakeClock()
    limiter = make_clocked_limiter(backend, clock)
    key = "account"

    first = limiter.reserve_attempt(key, limit=1, window_seconds=900)
    assert first.allowed and first.token is not None
    denied = limiter.reserve_attempt(key, limit=1, window_seconds=900)
    assert not denied.allowed
    assert denied.retry_after_seconds == 30

    clock.advance(30)
    second = limiter.reserve_attempt(key, limit=1, window_seconds=900)
    assert second.allowed and second.token is not None
    limiter.release_attempt(key, second.token)

    # The abandoned reservation never committed, so it must not count.
    recovered = limiter.reserve_attempt(key, limit=1, window_seconds=900)
    assert recovered.allowed and recovered.token is not None


@pytest.mark.parametrize("backend", ["in_memory", "redis"])
def test_expired_reservation_commit_counts_failure_exactly_once(backend):
    clock = FakeClock()
    limiter = make_clocked_limiter(backend, clock)
    key = "account"

    first = limiter.reserve_attempt(key, limit=2, window_seconds=900)
    assert first.allowed and first.token is not None
    clock.advance(30)

    assert limiter.commit_failure(key, first.token, window_seconds=900) is True
    assert limiter.commit_failure(key, first.token, window_seconds=900) is False

    # One counted failure leaves capacity for exactly one more attempt.
    second = limiter.reserve_attempt(key, limit=2, window_seconds=900)
    assert second.allowed and second.token is not None
    assert limiter.commit_failure(key, second.token, window_seconds=900) is True
    assert not limiter.reserve_attempt(key, limit=2, window_seconds=900).allowed


@pytest.mark.parametrize("backend", ["in_memory", "redis"])
def test_release_before_commit_never_counts_even_after_expiry(backend):
    clock = FakeClock()
    limiter = make_clocked_limiter(backend, clock)
    key = "account"

    reservation = limiter.reserve_attempt(key, limit=1, window_seconds=900)
    assert reservation.allowed and reservation.token is not None
    clock.advance(30)
    limiter.release_attempt(key, reservation.token)
    assert limiter.commit_failure(key, reservation.token, window_seconds=900) is False
    assert limiter.check(key, limit=1, window_seconds=900).allowed


@pytest.mark.parametrize("backend", ["in_memory", "redis"])
def test_concurrent_reservations_never_exceed_limit(backend):
    clock = FakeClock()
    limiter = make_clocked_limiter(backend, clock)
    limit = 10
    total = 24
    barrier = threading.Barrier(total)
    result_lock = threading.Lock()
    results: list[bool] = []

    def worker() -> None:
        barrier.wait(timeout=10)
        reservation = limiter.reserve_attempt(
            "account",
            limit=limit,
            window_seconds=900,
        )
        with result_lock:
            results.append(reservation.allowed)

    threads = [threading.Thread(target=worker) for _ in range(total)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert all(not thread.is_alive() for thread in threads)
    assert results.count(True) == limit
    assert results.count(False) == total - limit


@pytest.mark.parametrize(
    "operation",
    [
        lambda limiter: limiter.hit("key", limit=1, window_seconds=60),
        lambda limiter: limiter.check("key", limit=1, window_seconds=60),
        lambda limiter: limiter.record_failure("key", window_seconds=60),
        lambda limiter: limiter.reserve_attempt("key", limit=1, window_seconds=60),
        lambda limiter: limiter.commit_failure("key", "token", window_seconds=60),
        lambda limiter: limiter.release_attempt("key", "token"),
    ],
)
def test_redis_limiter_failures_raise_unavailable(operation):
    limiter = RedisRateLimiter(FakeRedis(fail_eval=True))  # type: ignore[arg-type]

    with pytest.raises(RateLimiterUnavailableError):
        operation(limiter)


def test_redis_limiter_ping_failure_raises_unavailable():
    limiter = RedisRateLimiter(FakeRedis(fail_ping=True))  # type: ignore[arg-type]

    with pytest.raises(RateLimiterUnavailableError):
        limiter.ping()


def test_redis_limiter_ping_false_raises_unavailable():
    limiter = RedisRateLimiter(FakeRedis(ping_result=False))  # type: ignore[arg-type]

    with pytest.raises(RateLimiterUnavailableError):
        limiter.ping()


def test_startup_failure_does_not_expose_redis_credentials(monkeypatch, caplog):
    import app.main as main_module

    redis_url = "rediss://resolvex:startup-super-secret@redis.example:6380/0"
    fake = FakeRedis(fail_ping=True)
    monkeypatch.setattr(
        main_module,
        "settings",
        Settings(
            _env_file=None,
            environment="production",
            secret_key=TEST_SECRET,
            database_url=POSTGRES_URL,
            redis_url=redis_url,
        ),
    )
    monkeypatch.setattr("app.core.rate_limit.Redis.from_url", lambda *args, **kwargs: fake)

    with caplog.at_level("DEBUG"):
        with pytest.raises(RuntimeError, match="Rate limiter backend is unavailable") as exc_info:
            with TestClient(main_module.app):
                pass

    assert redis_url not in str(exc_info.value)
    assert "startup-super-secret" not in str(exc_info.value)
    assert "startup-super-secret" not in caplog.text
    assert fake.closed


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_initialize_rate_limiter_fails_fast_when_redis_unavailable(monkeypatch, environment):
    fake = FakeRedis(fail_ping=True)
    monkeypatch.setattr("app.core.rate_limit.Redis.from_url", lambda *args, **kwargs: fake)

    with pytest.raises(RateLimiterUnavailableError):
        initialize_rate_limiter(make_production_settings(environment=environment))

    assert fake.pings == 1
    assert fake.closed


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_initialize_rate_limiter_never_falls_back_to_memory_in_strict_environments(environment):
    config = Settings.model_construct(environment=environment, redis_url=None)

    with pytest.raises(RateLimiterUnavailableError):
        initialize_rate_limiter(config)


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_active_limiter_fallback_is_disabled_in_strict_environments(monkeypatch, environment):
    import app.core.rate_limit as rate_limit_module

    monkeypatch.setattr(rate_limit_module, "_active_rate_limiter", None)
    monkeypatch.setattr(
        rate_limit_module,
        "settings",
        SimpleNamespace(environment=environment),
    )

    with pytest.raises(RateLimiterUnavailableError):
        get_active_rate_limiter()


def test_app_startup_fails_when_redis_is_unavailable(monkeypatch):
    import app.main as main_module

    fake = FakeRedis(fail_ping=True)
    monkeypatch.setattr(main_module, "settings", make_production_settings())
    monkeypatch.setattr("app.core.rate_limit.Redis.from_url", lambda *args, **kwargs: fake)

    with pytest.raises(RuntimeError, match="Rate limiter backend is unavailable"):
        with TestClient(main_module.app):
            pass

    assert fake.closed


def test_app_lifespan_pings_redis_and_closes_client(monkeypatch):
    import app.main as main_module

    fake = FakeRedis()
    monkeypatch.setattr(
        main_module,
        "settings",
        SimpleNamespace(redis_url=SecretStr("redis://localhost:6379/0")),
    )
    monkeypatch.setattr("app.core.rate_limit.Redis.from_url", lambda *args, **kwargs: fake)

    with TestClient(main_module.app):
        assert fake.pings == 1
        assert not fake.closed

    assert fake.closed


def test_login_rate_limit_per_ip_across_multiple_accounts(client):
    for index in range(20):
        response = login_customer(
            client,
            email=f"account-{index % 3}@example.com",
            password="WrongPass123!",
        )
        assert response.status_code == 401

    denied = login_customer(client, email="another-account@example.com", password="WrongPass123!")
    assert denied.status_code == 429
    assert denied.json()["detail"] == "Too many attempts. Please try again later."
    retry_after = int(denied.headers["retry-after"])
    assert 1 <= retry_after <= settings.login_rate_limit_ip_window_seconds


def test_login_rate_limit_per_account_across_different_ips(client):
    assert register_customer(client).status_code == 201
    current_ip = {"value": "198.51.100.1"}
    app.dependency_overrides[get_client_ip] = lambda: current_ip["value"]

    for index in range(10):
        current_ip["value"] = f"198.51.100.{index + 1}"
        response = login_customer(client, password="WrongPass123!")
        assert response.status_code == 401

    current_ip["value"] = "198.51.100.200"
    denied = login_customer(client, password=PASSWORD)
    assert denied.status_code == 429
    assert denied.json()["detail"] == "Too many attempts. Please try again later."
    assert int(denied.headers["retry-after"]) > 0


def test_unknown_and_existing_accounts_use_equivalent_failure_buckets(client):
    assert register_customer(client, "existing@example.com").status_code == 201
    current_ip = {"value": ""}
    app.dependency_overrides[get_client_ip] = lambda: current_ip["value"]

    for index in range(10):
        current_ip["value"] = f"198.51.100.{index + 1}"
        response = login_customer(
            client,
            email="existing@example.com",
            password="WrongPass123!",
        )
        assert response.status_code == 401
    current_ip["value"] = "198.51.100.101"
    existing_denied = login_customer(client, email="existing@example.com", password=PASSWORD)

    for index in range(10):
        current_ip["value"] = f"203.0.113.{index + 1}"
        response = login_customer(
            client,
            email="missing@example.com",
            password="WrongPass123!",
        )
        assert response.status_code == 401
    current_ip["value"] = "203.0.113.101"
    unknown_denied = login_customer(client, email="missing@example.com", password=PASSWORD)

    assert existing_denied.status_code == unknown_denied.status_code == 429
    assert existing_denied.content == unknown_denied.content
    assert existing_denied.headers["retry-after"] == unknown_denied.headers["retry-after"]


def test_successful_login_does_not_increment_account_failures(client):
    assert register_customer(client).status_code == 201
    limiter = InMemoryRateLimiter()
    app.dependency_overrides[get_rate_limiter] = lambda: limiter
    key = login_account_key("customer@example.com")
    window_seconds = settings.login_rate_limit_account_window_seconds
    for _ in range(9):
        limiter.record_failure(key, window_seconds=window_seconds)

    assert login_customer(client).status_code == 200
    assert login_customer(client, password="WrongPass123!").status_code == 401
    denied = login_customer(client)
    assert denied.status_code == 429
    assert denied.json()["detail"] == "Too many attempts. Please try again later."


def test_inactive_account_does_not_increment_account_failures(client, session_factory):
    assert register_customer(client, "inactive@example.com").status_code == 201
    limiter = InMemoryRateLimiter()
    app.dependency_overrides[get_rate_limiter] = lambda: limiter
    key = login_account_key("inactive@example.com")
    window_seconds = settings.login_rate_limit_account_window_seconds
    for _ in range(9):
        limiter.record_failure(key, window_seconds=window_seconds)

    from app.models import User

    with session_factory() as db:
        user = db.query(User).filter(User.email == "inactive@example.com").one()
        user.is_active = False
        db.commit()

    inactive = login_customer(client, email="inactive@example.com")
    assert inactive.status_code == 403
    assert inactive.json()["detail"] == "This account is inactive"
    assert (
        login_customer(
            client,
            email="inactive@example.com",
            password="WrongPass123!",
        ).status_code
        == 401
    )
    assert login_customer(client, email="inactive@example.com").status_code == 429


def test_unknown_email_and_incorrect_password_commit_failures(client):
    assert register_customer(client, "existing@example.com").status_code == 201
    limiter = InMemoryRateLimiter()
    app.dependency_overrides[get_rate_limiter] = lambda: limiter

    bad_password = login_customer(
        client,
        email="existing@example.com",
        password="WrongPass123!",
    )
    unknown_email = login_customer(
        client,
        email="missing@example.com",
        password="WrongPass123!",
    )

    assert bad_password.status_code == 401
    assert unknown_email.status_code == 401
    existing_key = login_account_key("existing@example.com")
    unknown_key = login_account_key("missing@example.com")
    assert limiter._entries[existing_key][0] == 1
    assert limiter._entries[unknown_key][0] == 1
    assert not limiter._pending


def test_already_limited_accounts_are_rejected_before_password_verification(
    client,
    monkeypatch,
):
    assert register_customer(client, "existing@example.com").status_code == 201
    limiter = InMemoryRateLimiter()
    app.dependency_overrides[get_rate_limiter] = lambda: limiter
    window_seconds = settings.login_rate_limit_account_window_seconds
    for email in ("existing@example.com", "missing@example.com"):
        for _ in range(10):
            limiter.record_failure(
                login_account_key(email),
                window_seconds=window_seconds,
            )

    verification_calls: list[tuple[str, str]] = []

    def unexpected_verify(password: str, hashed_password: str) -> bool:
        verification_calls.append((password, hashed_password))
        return False

    monkeypatch.setattr(security, "verify_password", unexpected_verify)

    existing_denied = login_customer(client, email="existing@example.com")
    unknown_denied = login_customer(client, email="missing@example.com")

    assert existing_denied.status_code == 429
    assert unknown_denied.status_code == 429
    assert existing_denied.json() == {"detail": "Too many attempts. Please try again later."}
    assert unknown_denied.json() == {"detail": "Too many attempts. Please try again later."}
    assert int(existing_denied.headers["retry-after"]) > 0
    assert int(unknown_denied.headers["retry-after"]) > 0
    assert verification_calls == []


def test_exception_releases_account_reservation(client, monkeypatch):
    limiter = InMemoryRateLimiter()
    app.dependency_overrides[get_rate_limiter] = lambda: limiter
    monkeypatch.setattr(settings, "login_rate_limit_account_attempts", 1)
    should_raise = True

    def flaky_verify(password: str, hashed_password: str) -> bool:
        if should_raise:
            raise RuntimeError("verification blew up")
        return False

    monkeypatch.setattr(security, "verify_password", flaky_verify)

    with pytest.raises(RuntimeError, match="verification blew up"):
        login_customer(client, email="missing@example.com", password="WrongPass123!")

    should_raise = False
    first = login_customer(
        client,
        email="missing@example.com",
        password="WrongPass123!",
    )
    assert first.status_code == 401
    second = login_customer(
        client,
        email="missing@example.com",
        password="WrongPass123!",
    )
    assert second.status_code == 429


def test_database_exception_after_reservation_releases_without_counting(client, monkeypatch):
    limiter = InMemoryRateLimiter()
    app.dependency_overrides[get_rate_limiter] = lambda: limiter
    monkeypatch.setattr(settings, "login_rate_limit_account_attempts", 1)
    original_get_db = app.dependency_overrides[get_db]

    class FailingSession:
        def scalar(self, _statement):
            raise RuntimeError("database blew up")

    def failing_get_db():
        yield FailingSession()

    app.dependency_overrides[get_db] = failing_get_db
    try:
        with pytest.raises(RuntimeError, match="database blew up"):
            login_customer(client, email="missing@example.com", password="WrongPass123!")
    finally:
        app.dependency_overrides[get_db] = original_get_db

    key = login_account_key("missing@example.com")
    assert key not in limiter._entries
    assert key not in limiter._pending
    assert key not in limiter._expired

    first = login_customer(client, email="missing@example.com", password="WrongPass123!")
    assert first.status_code == 401
    second = login_customer(client, email="missing@example.com", password="WrongPass123!")
    assert second.status_code == 429


def test_slow_failed_login_outliving_reservation_still_consumes_account_limit(
    client,
    monkeypatch,
):
    clock = FakeClock()
    limiter = InMemoryRateLimiter(clock=clock)
    app.dependency_overrides[get_rate_limiter] = lambda: limiter
    monkeypatch.setattr(settings, "login_rate_limit_account_attempts", 1)

    def slow_failed_verify(password: str, hashed_password: str) -> bool:
        clock.advance(31)
        return False

    monkeypatch.setattr(security, "verify_password", slow_failed_verify)

    first = login_customer(client, email="missing@example.com", password="WrongPass123!")
    assert first.status_code == 401
    second = login_customer(client, email="missing@example.com", password="WrongPass123!")
    assert second.status_code == 429


def test_concurrent_failed_logins_across_ips_cannot_exceed_account_limit(
    client,
    monkeypatch,
):
    assert register_customer(client).status_code == 201
    limiter = InMemoryRateLimiter()
    app.dependency_overrides[get_rate_limiter] = lambda: limiter

    def override_client_ip(request: Request) -> str:
        return request.headers["x-test-ip"]

    app.dependency_overrides[get_client_ip] = override_client_ip
    fake_user = SimpleNamespace(
        email="customer@example.com",
        hashed_password="unused-by-stub-verifier",
        is_active=True,
    )
    fake_session = SimpleNamespace(scalar=lambda _statement: fake_user)

    def override_get_db():
        yield fake_session

    app.dependency_overrides[get_db] = override_get_db

    limit = settings.login_rate_limit_account_attempts
    total = limit + 6
    start_barrier = threading.Barrier(total)
    verification_condition = threading.Condition()
    verification_calls = 0

    def blocking_verify(password: str, hashed_password: str) -> bool:
        nonlocal verification_calls
        with verification_condition:
            verification_calls += 1
            verification_condition.notify_all()
            verification_condition.wait_for(
                lambda: verification_calls >= limit,
                timeout=10,
            )
        return False

    monkeypatch.setattr(security, "verify_password", blocking_verify)
    result_lock = threading.Lock()
    statuses: list[int] = []

    def worker(index: int) -> None:
        start_barrier.wait(timeout=10)
        response = client.post(
            "/api/v1/auth/login",
            data={"username": "customer@example.com", "password": "WrongPass123!"},
            headers={"x-test-ip": f"198.51.100.{index + 1}"},
        )
        with result_lock:
            statuses.append(response.status_code)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(total)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert all(not thread.is_alive() for thread in threads)
    assert statuses.count(401) == limit
    assert statuses.count(429) == total - limit
    assert verification_calls == limit


def test_registration_rate_limit_per_ip(client):
    for index in range(5):
        response = register_customer(client, f"customer-{index}@example.com")
        assert response.status_code == 201

    denied = register_customer(client, "customer-5@example.com")
    assert denied.status_code == 429
    assert denied.json()["detail"] == "Too many attempts. Please try again later."
    assert int(denied.headers["retry-after"]) > 0


def test_rate_limit_settings_are_configurable(client, monkeypatch):
    monkeypatch.setattr(settings, "register_rate_limit_ip_attempts", 1)

    assert register_customer(client, "first@example.com").status_code == 201
    assert register_customer(client, "second@example.com").status_code == 429


def test_x_forwarded_for_is_ignored_for_rate_limit_ip(client):
    for index in range(5):
        response = client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Test Customer",
                "email": f"xff-{index}@example.com",
                "password": PASSWORD,
            },
            headers={"X-Forwarded-For": f"203.0.113.{index + 1}"},
        )
        assert response.status_code == 201

    denied = register_customer(client, "xff-denied@example.com")
    assert denied.status_code == 429


def test_client_ip_uses_asgi_client_and_not_forwarded_header():
    from starlette.requests import Request

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/auth/login",
            "headers": [(b"x-forwarded-for", b"203.0.113.9")],
            "client": ("198.51.100.4", 12345),
        }
    )

    assert get_client_ip(request) == "198.51.100.4"


def test_runtime_redis_failure_returns_generic_503(client):
    failing_limiter = RedisRateLimiter(FakeRedis(fail_eval=True))  # type: ignore[arg-type]
    app.dependency_overrides[get_rate_limiter] = lambda: failing_limiter

    response = client.post(
        "/api/v1/auth/login",
        data={"username": "customer@example.com", "password": PASSWORD},
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "Authentication service temporarily unavailable."}
    assert "redis" not in response.text.lower()
    assert "password" not in response.text.lower()
