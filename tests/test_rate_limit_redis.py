"""Real Redis integration tests for the rate-limit Lua script.

These tests require a reachable Redis server via ``TEST_REDIS_URL`` (for
example ``redis://localhost:6379/0``). The CI workflow provides one as a
service container. When ``TEST_REDIS_URL`` is not set the whole module is
skipped, which is the default for local runs without Redis.
"""

import os
import threading
import time
from collections.abc import Iterator
from uuid import uuid4

import pytest
from redis import Redis

from app.core.rate_limit import RedisRateLimiter

TEST_REDIS_URL = os.getenv("TEST_REDIS_URL")
SOCKET_TIMEOUT_SECONDS = 2
DEFAULT_WAIT_SECONDS = 10.0

pytestmark = pytest.mark.redis_integration


def make_client(url: str) -> Redis:
    return Redis.from_url(
        url,
        socket_connect_timeout=SOCKET_TIMEOUT_SECONDS,
        socket_timeout=SOCKET_TIMEOUT_SECONDS,
    )


def wait_until(predicate, *, timeout_seconds: float = DEFAULT_WAIT_SECONDS) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("Condition was not met before the timeout")


def failed_count(client: Redis, key: str) -> int:
    value = client.hget(key, "failed")
    return int(value) if value is not None else 0


@pytest.fixture(scope="session")
def redis_url() -> str:
    if not TEST_REDIS_URL:
        pytest.skip("TEST_REDIS_URL is not set; real Redis integration tests skipped")
    return TEST_REDIS_URL


@pytest.fixture(scope="session")
def redis_client(redis_url: str) -> Iterator[Redis]:
    client = make_client(redis_url)
    client.ping()
    try:
        yield client
    finally:
        client.close()


@pytest.fixture()
def redis_key(redis_client: Redis) -> Iterator[str]:
    key = f"test:rate-limit:{uuid4()}"
    redis_client.delete(key)
    try:
        yield key
    finally:
        redis_client.delete(key)


def test_reservations_enforce_limit_and_release_frees_capacity(redis_client, redis_key):
    limiter = RedisRateLimiter(redis_client)

    reservations = [
        limiter.reserve_attempt(redis_key, limit=3, window_seconds=60) for _ in range(3)
    ]
    assert all(reservation.allowed for reservation in reservations)
    assert all(reservation.token is not None for reservation in reservations)

    denied = limiter.reserve_attempt(redis_key, limit=3, window_seconds=60)
    assert not denied.allowed
    assert denied.token is None
    assert denied.retry_after_seconds >= 1

    released_token = reservations[0].token
    assert released_token is not None
    limiter.release_attempt(redis_key, released_token)

    replacement = limiter.reserve_attempt(redis_key, limit=3, window_seconds=60)
    assert replacement.allowed and replacement.token is not None
    assert redis_client.pttl(redis_key) > 0


def test_commit_counts_exactly_once_and_ignores_duplicates_and_unknown_tokens(
    redis_client,
    redis_key,
):
    limiter = RedisRateLimiter(redis_client)
    reservation = limiter.reserve_attempt(redis_key, limit=2, window_seconds=60)
    assert reservation.allowed and reservation.token is not None
    token = reservation.token

    assert limiter.commit_failure(redis_key, token, window_seconds=60) is True
    assert failed_count(redis_client, redis_key) == 1

    assert limiter.commit_failure(redis_key, token, window_seconds=60) is False
    assert failed_count(redis_client, redis_key) == 1

    assert limiter.commit_failure(redis_key, "unknown-token", window_seconds=60) is False
    assert failed_count(redis_client, redis_key) == 1


def test_release_does_not_count_and_allows_a_new_reservation(redis_client, redis_key):
    limiter = RedisRateLimiter(redis_client)
    reservation = limiter.reserve_attempt(redis_key, limit=1, window_seconds=60)
    assert reservation.allowed and reservation.token is not None
    token = reservation.token

    limiter.release_attempt(redis_key, token)
    assert failed_count(redis_client, redis_key) == 0
    assert limiter.commit_failure(redis_key, token, window_seconds=60) is False

    replacement = limiter.reserve_attempt(redis_key, limit=1, window_seconds=60)
    assert replacement.allowed and replacement.token is not None


def test_expired_reservation_recovers_capacity_and_late_commit_counts_once(
    redis_client,
    redis_key,
):
    limiter = RedisRateLimiter(redis_client)
    window_seconds = 60

    first = limiter.reserve_attempt(
        redis_key,
        limit=1,
        window_seconds=window_seconds,
        reservation_ttl_seconds=1,
    )
    assert first.allowed and first.token is not None
    first_token = first.token

    deadline = time.monotonic() + DEFAULT_WAIT_SECONDS
    while True:
        second = limiter.reserve_attempt(
            redis_key,
            limit=1,
            window_seconds=window_seconds,
            reservation_ttl_seconds=60,
        )
        if second.allowed:
            break
        if time.monotonic() >= deadline:
            raise AssertionError("Expired reservation capacity did not recover")
        time.sleep(0.05)
    assert second.token is not None

    # An expired but unresolved reservation recovers capacity without counting.
    assert failed_count(redis_client, redis_key) == 0

    # The late commit is still counted exactly once.
    assert limiter.commit_failure(redis_key, first_token, window_seconds=window_seconds) is True
    assert limiter.commit_failure(redis_key, first_token, window_seconds=window_seconds) is False
    assert failed_count(redis_client, redis_key) == 1

    limiter.release_attempt(redis_key, second.token)
    denied = limiter.reserve_attempt(redis_key, limit=1, window_seconds=window_seconds)
    assert not denied.allowed


def test_key_ttl_covers_window_and_markers_and_key_eventually_expires(
    redis_client,
    redis_key,
):
    limiter = RedisRateLimiter(redis_client, resolution_ttl_seconds=1)

    # A plain window counter expires with its window.
    assert limiter.hit(redis_key, limit=5, window_seconds=2).allowed
    window_ttl_ms = redis_client.pttl(redis_key)
    assert 0 < window_ttl_ms <= 3000
    wait_until(lambda: redis_client.exists(redis_key) == 0)

    # A reservation keeps the key alive through its resolution window, then expires.
    reservation_key = f"{redis_key}:reserve"
    try:
        reservation = limiter.reserve_attempt(
            reservation_key,
            limit=1,
            window_seconds=2,
            reservation_ttl_seconds=2,
        )
        assert reservation.allowed and reservation.token is not None
        reservation_ttl_ms = redis_client.pttl(reservation_key)
        assert 2000 < reservation_ttl_ms <= 4000
        wait_until(lambda: redis_client.exists(reservation_key) == 0)
    finally:
        redis_client.delete(reservation_key)

    # A committed token keeps the key alive through its resolved marker, then expires.
    committed_key = f"{redis_key}:commit"
    try:
        reservation = limiter.reserve_attempt(
            committed_key,
            limit=1,
            window_seconds=2,
            reservation_ttl_seconds=60,
        )
        assert reservation.allowed and reservation.token is not None
        assert limiter.commit_failure(committed_key, reservation.token, window_seconds=2) is True
        committed_ttl_ms = redis_client.pttl(committed_key)
        assert 0 < committed_ttl_ms <= 3000
        wait_until(lambda: redis_client.exists(committed_key) == 0)
    finally:
        redis_client.delete(committed_key)


def test_concurrent_reservations_with_multiple_clients_never_exceed_limit(
    redis_url,
    redis_key,
):
    limit = 5
    total = 16
    barrier = threading.Barrier(total)
    results: list[bool] = []
    errors: list[Exception] = []
    results_lock = threading.Lock()

    def worker() -> None:
        client = make_client(redis_url)
        try:
            barrier.wait(timeout=10)
            reservation = RedisRateLimiter(client).reserve_attempt(
                redis_key,
                limit=limit,
                window_seconds=60,
            )
            with results_lock:
                results.append(reservation.allowed)
        except Exception as exc:
            with results_lock:
                errors.append(exc)
        finally:
            client.close()

    threads = [threading.Thread(target=worker) for _ in range(total)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    assert results.count(True) == limit
    assert results.count(False) == total - limit


def test_concurrent_commits_of_the_same_token_count_once(redis_client, redis_url, redis_key):
    limiter = RedisRateLimiter(redis_client)
    reservation = limiter.reserve_attempt(redis_key, limit=2, window_seconds=60)
    assert reservation.allowed and reservation.token is not None
    token = reservation.token

    total = 12
    barrier = threading.Barrier(total)
    results: list[bool] = []
    errors: list[Exception] = []
    results_lock = threading.Lock()

    def worker() -> None:
        client = make_client(redis_url)
        try:
            barrier.wait(timeout=10)
            committed = RedisRateLimiter(client).commit_failure(
                redis_key,
                token,
                window_seconds=60,
            )
            with results_lock:
                results.append(committed)
        except Exception as exc:
            with results_lock:
                errors.append(exc)
        finally:
            client.close()

    threads = [threading.Thread(target=worker) for _ in range(total)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    assert results.count(True) == 1
    assert results.count(False) == total - 1
    assert failed_count(redis_client, redis_key) == 1
