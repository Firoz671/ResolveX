import hashlib
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import uuid4

from redis import Redis
from redis.exceptions import RedisError

from app.core.config import STRICT_ENVIRONMENTS, Settings, settings

REDIS_CONNECT_TIMEOUT_SECONDS = 5
REDIS_SOCKET_TIMEOUT_SECONDS = 5
ACCOUNT_RESERVATION_TTL_SECONDS = 30
ACCOUNT_RESERVATION_RESOLUTION_TTL_SECONDS = 300
_RESERVATION_PREFIX = "pending:"


class RateLimiterUnavailableError(RuntimeError):
    """Raised when the shared rate-limit backend is unavailable."""


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after_seconds: int = 0


@dataclass(frozen=True)
class AttemptReservation:
    allowed: bool
    token: str | None = None
    retry_after_seconds: int = 0


class RateLimiter(Protocol):
    def hit(self, key: str, *, limit: int, window_seconds: int) -> RateLimitDecision: ...

    def check(self, key: str, *, limit: int, window_seconds: int) -> RateLimitDecision: ...

    def record_failure(self, key: str, *, window_seconds: int) -> None: ...

    def reserve_attempt(
        self,
        key: str,
        *,
        limit: int,
        window_seconds: int,
        reservation_ttl_seconds: int | None = None,
    ) -> AttemptReservation: ...

    def commit_failure(
        self,
        key: str,
        token: str,
        *,
        window_seconds: int,
    ) -> bool: ...

    def release_attempt(self, key: str, token: str) -> None: ...

    def ping(self) -> None: ...

    def close(self) -> None: ...


def normalize_account_identifier(value: str) -> str:
    return value.strip().lower()


def hash_account_identifier(normalized_identifier: str) -> str:
    return hashlib.sha256(normalized_identifier.encode("utf-8")).hexdigest()


def login_ip_key(client_ip: str) -> str:
    return f"auth:login:ip:{client_ip}"


def login_account_key(account_identifier: str) -> str:
    normalized = normalize_account_identifier(account_identifier)
    return f"auth:login:account:{hash_account_identifier(normalized)}"


def registration_ip_key(client_ip: str) -> str:
    return f"auth:register:ip:{client_ip}"


def _effective_reservation_ttl(
    window_seconds: int,
    reservation_ttl_seconds: int | None,
) -> int:
    configured_ttl = (
        ACCOUNT_RESERVATION_TTL_SECONDS
        if reservation_ttl_seconds is None
        else reservation_ttl_seconds
    )
    return max(1, min(configured_ttl, max(1, window_seconds)))


def _decision(
    count: int,
    *,
    limit: int,
    retry_after_seconds: int,
) -> RateLimitDecision:
    if count <= limit:
        return RateLimitDecision(True, 0)
    return RateLimitDecision(False, max(1, retry_after_seconds))


def _retry_after_denial(
    *,
    failed_count: int,
    failed_expires_at: float | None,
    pending_expiries: list[float],
    limit: int,
    window_seconds: int,
    now: float,
) -> int:
    if failed_count >= limit:
        retry_delay = (
            failed_expires_at - now if failed_expires_at is not None else float(window_seconds)
        )
    else:
        candidates: list[float] = []
        if failed_expires_at is not None:
            candidates.append(failed_expires_at - now)
        candidates.extend(expiry - now for expiry in pending_expiries)
        retry_delay = min(candidates) if candidates else float(window_seconds)
    return max(1, math.ceil(retry_delay))


class InMemoryRateLimiter:
    """Thread-safe fixed-window rate limiter for development and test use."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        *,
        resolution_ttl_seconds: int = ACCOUNT_RESERVATION_RESOLUTION_TTL_SECONDS,
    ) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._resolution_ttl_seconds = max(1, resolution_ttl_seconds)
        self._entries: dict[str, tuple[int, float]] = {}
        self._pending: dict[str, dict[str, float]] = {}
        self._expired: dict[str, dict[str, float]] = {}
        self._resolved: dict[str, dict[str, float]] = {}

    def _cleanup_expired_locked(self, now: float) -> None:
        expired_keys = [key for key, (_, expires_at) in self._entries.items() if expires_at <= now]
        for key in expired_keys:
            self._entries.pop(key, None)
        for key in list(self._pending):
            pending = self._pending[key]
            expired = self._expired.setdefault(key, {})
            resolved = self._resolved.get(key, {})
            for token in [token for token, expiry in pending.items() if expiry <= now]:
                pending.pop(token, None)
                if token not in resolved:
                    expired[token] = now + self._resolution_ttl_seconds
            if not pending:
                self._pending.pop(key, None)
            if not expired:
                self._expired.pop(key, None)
        for key in list(self._expired):
            expired = self._expired[key]
            for token in [token for token, expiry in expired.items() if expiry <= now]:
                expired.pop(token, None)
            if not expired:
                self._expired.pop(key, None)
        for key in list(self._resolved):
            resolved = self._resolved[key]
            for token in [token for token, expiry in resolved.items() if expiry <= now]:
                resolved.pop(token, None)
            if not resolved:
                self._resolved.pop(key, None)

    def cleanup_expired(self) -> None:
        with self._lock:
            self._cleanup_expired_locked(self._clock())

    def hit(self, key: str, *, limit: int, window_seconds: int) -> RateLimitDecision:
        with self._lock:
            now = self._clock()
            self._cleanup_expired_locked(now)
            current = self._entries.get(key)
            if current is None or current[1] <= now:
                count = 1
                expires_at = now + window_seconds
            else:
                count = current[0] + 1
                expires_at = current[1]
            self._entries[key] = (count, expires_at)
            return _decision(
                count,
                limit=limit,
                retry_after_seconds=math.ceil(expires_at - now),
            )

    def check(self, key: str, *, limit: int, window_seconds: int) -> RateLimitDecision:
        with self._lock:
            now = self._clock()
            self._cleanup_expired_locked(now)
            current = self._entries.get(key)
            failed_count = current[0] if current is not None else 0
            pending = self._pending.get(key, {})
            if failed_count + len(pending) < limit:
                return RateLimitDecision(True, 0)
            retry_after = _retry_after_denial(
                failed_count=failed_count,
                failed_expires_at=current[1] if current is not None else None,
                pending_expiries=list(pending.values()),
                limit=limit,
                window_seconds=window_seconds,
                now=now,
            )
            return RateLimitDecision(False, retry_after)

    def record_failure(self, key: str, *, window_seconds: int) -> None:
        with self._lock:
            self._record_failure_locked(key, window_seconds=window_seconds, now=self._clock())

    def _record_failure_locked(
        self,
        key: str,
        *,
        window_seconds: int,
        now: float,
    ) -> None:
        self._cleanup_expired_locked(now)
        current = self._entries.get(key)
        if current is None or current[1] <= now:
            self._entries[key] = (1, now + window_seconds)
        else:
            self._entries[key] = (current[0] + 1, current[1])

    def reserve_attempt(
        self,
        key: str,
        *,
        limit: int,
        window_seconds: int,
        reservation_ttl_seconds: int | None = None,
    ) -> AttemptReservation:
        with self._lock:
            now = self._clock()
            self._cleanup_expired_locked(now)
            current = self._entries.get(key)
            failed_count = current[0] if current is not None else 0
            pending = self._pending.get(key, {})
            if failed_count + len(pending) >= limit:
                retry_after = _retry_after_denial(
                    failed_count=failed_count,
                    failed_expires_at=current[1] if current is not None else None,
                    pending_expiries=list(pending.values()),
                    limit=limit,
                    window_seconds=window_seconds,
                    now=now,
                )
                return AttemptReservation(False, None, retry_after)
            token = str(uuid4())
            ttl = _effective_reservation_ttl(window_seconds, reservation_ttl_seconds)
            self._pending.setdefault(key, {})[token] = now + ttl
            return AttemptReservation(True, token, 0)

    def commit_failure(
        self,
        key: str,
        token: str,
        *,
        window_seconds: int,
    ) -> bool:
        with self._lock:
            now = self._clock()
            self._cleanup_expired_locked(now)
            resolved = self._resolved.get(key)
            if resolved is not None and token in resolved:
                return False
            pending = self._pending.get(key)
            expired = self._expired.get(key)
            known = False
            if pending is not None and token in pending:
                pending.pop(token, None)
                if not pending:
                    self._pending.pop(key, None)
                known = True
            if expired is not None and token in expired:
                expired.pop(token, None)
                if not expired:
                    self._expired.pop(key, None)
                known = True
            if not known:
                return False
            self._record_failure_locked(key, window_seconds=window_seconds, now=now)
            self._resolved.setdefault(key, {})[token] = now + self._resolution_ttl_seconds
            return True

    def release_attempt(self, key: str, token: str) -> None:
        with self._lock:
            now = self._clock()
            self._cleanup_expired_locked(now)
            pending = self._pending.get(key)
            if pending is not None:
                pending.pop(token, None)
                if not pending:
                    self._pending.pop(key, None)
            expired = self._expired.get(key)
            if expired is not None:
                expired.pop(token, None)
                if not expired:
                    self._expired.pop(key, None)

    def ping(self) -> None:
        return None

    def close(self) -> None:
        return None


_REDIS_RATE_LIMIT_SCRIPT = """
local key = KEYS[1]
local op = ARGV[1]
local limit = tonumber(ARGV[2]) or 0
local window_seconds = tonumber(ARGV[3]) or 0
local token = ARGV[4]
local ttl_seconds = tonumber(ARGV[5]) or 0
local resolution_ttl_seconds = tonumber(ARGV[6]) or 0
if resolution_ttl_seconds <= 0 then
    resolution_ttl_seconds = 300
end

-- State is a single hash:
--   failed            -> failures in the current fixed window
--   window_until      -> absolute end of the fixed window (ms)
--   pending:<token>   -> reservation deadline (ms)
--   expired:<token>   -> tombstone for an expired, unresolved reservation (ms)
--   resolved:<token>  -> marker for a token already committed (ms)
--
-- Committed tokens get a resolved marker so a duplicate commit cannot
-- increment failures again. Pruning an expired reservation leaves an
-- `expired:` tombstone, so a late commit still counts the failure exactly
-- once. Released tokens are removed without a marker: a later commit finds no
-- pending, expired, or resolved state and is ignored.
local pending_prefix = 'pending:'
local expired_prefix = 'expired:'
local resolved_prefix = 'resolved:'

local function now_ms()
    local t = redis.call('TIME')
    return tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
end

local function ceil_seconds(ms)
    if ms <= 0 then
        return 1
    end
    return math.floor((ms + 999) / 1000)
end

local function field_expiry(key, field)
    return tonumber(redis.call('HGET', key, field) or '0') or 0
end

local function sync_expiry(key, window_until, now)
    local max_expiry = window_until
    local fields = redis.call('HKEYS', key)
    for i = 1, #fields do
        local field = fields[i]
        if string.sub(field, 1, #pending_prefix) == pending_prefix then
            -- Keep the hash alive past the reservation deadline so a late
            -- commit can still be matched to its expired-token tombstone.
            local expires = field_expiry(key, field) + resolution_ttl_seconds * 1000
            if expires > max_expiry then
                max_expiry = expires
            end
        elseif string.sub(field, 1, #expired_prefix) == expired_prefix
            or string.sub(field, 1, #resolved_prefix) == resolved_prefix then
            local expires = field_expiry(key, field)
            if expires > max_expiry then
                max_expiry = expires
            end
        end
    end
    if max_expiry > now then
        redis.call('PEXPIREAT', key, tostring(max_expiry))
    elseif redis.call('EXISTS', key) == 1 then
        redis.call('DEL', key)
    end
end

local function prune_state(key, now)
    local pending_count = 0
    local earliest_pending = nil
    local fields = redis.call('HKEYS', key)
    for i = 1, #fields do
        local field = fields[i]
        if string.sub(field, 1, #pending_prefix) == pending_prefix then
            local expires = field_expiry(key, field)
            if expires <= now then
                redis.call('HDEL', key, field)
                local token_suffix = string.sub(field, #pending_prefix + 1)
                if redis.call('HEXISTS', key, resolved_prefix .. token_suffix) == 0 then
                    redis.call(
                        'HSET',
                        key,
                        expired_prefix .. token_suffix,
                        tostring(now + resolution_ttl_seconds * 1000)
                    )
                end
            else
                pending_count = pending_count + 1
                if earliest_pending == nil or expires < earliest_pending then
                    earliest_pending = expires
                end
            end
        elseif string.sub(field, 1, #expired_prefix) == expired_prefix then
            if field_expiry(key, field) <= now then
                redis.call('HDEL', key, field)
            end
        elseif string.sub(field, 1, #resolved_prefix) == resolved_prefix then
            if field_expiry(key, field) <= now then
                redis.call('HDEL', key, field)
            end
        end
    end
    return pending_count, earliest_pending
end

local function denial_retry_ms(failed, window_until, earliest_pending, pending_count, now)
    local retry_ms = 0
    if failed >= limit then
        retry_ms = window_until - now
    elseif pending_count > 0 and earliest_pending ~= nil then
        retry_ms = earliest_pending - now
        if failed > 0 and window_until > now and (window_until - now) < retry_ms then
            retry_ms = window_until - now
        end
    else
        retry_ms = window_seconds * 1000
    end
    if retry_ms <= 0 then
        retry_ms = 1000
    end
    return ceil_seconds(retry_ms)
end

local now = now_ms()
local failed = tonumber(redis.call('HGET', key, 'failed') or '0') or 0
local window_until = tonumber(redis.call('HGET', key, 'window_until') or '0') or 0
if failed <= 0 or window_until <= now then
    if failed > 0 or window_until > 0 then
        redis.call('HDEL', key, 'failed', 'window_until')
    end
    failed = 0
    window_until = 0
end

local pending_count, earliest_pending = prune_state(key, now)
sync_expiry(key, window_until, now)

if op == 'hit' then
    if failed > 0 and window_until > now then
        failed = failed + 1
    else
        failed = 1
        window_until = now + window_seconds * 1000
    end
    redis.call('HSET', key, 'failed', tostring(failed), 'window_until', tostring(window_until))
    sync_expiry(key, window_until, now)
    if failed <= limit then
        return {1, 0}
    end
    return {0, ceil_seconds(window_until - now)}
end

if op == 'check' then
    if failed + pending_count < limit then
        return {1, 0}
    end
    return {0, denial_retry_ms(failed, window_until, earliest_pending, pending_count, now)}
end

if op == 'record_failure' then
    if failed > 0 and window_until > now then
        failed = failed + 1
    else
        failed = 1
        window_until = now + window_seconds * 1000
    end
    redis.call('HSET', key, 'failed', tostring(failed), 'window_until', tostring(window_until))
    sync_expiry(key, window_until, now)
    return {failed}
end

if op == 'reserve' then
    if failed + pending_count >= limit then
        return {0, denial_retry_ms(failed, window_until, earliest_pending, pending_count, now)}
    end
    local field = pending_prefix .. token
    local expires = now + ttl_seconds * 1000
    redis.call('HSET', key, field, tostring(expires))
    sync_expiry(key, window_until, now)
    return {1, 0}
end

if op == 'commit' then
    local resolved_field = resolved_prefix .. token
    local pending_field = pending_prefix .. token
    local expired_field = expired_prefix .. token
    if redis.call('HEXISTS', key, resolved_field) == 1 then
        return {0}
    end
    if redis.call('HEXISTS', key, pending_field) == 0
        and redis.call('HEXISTS', key, expired_field) == 0 then
        return {0}
    end
    redis.call('HDEL', key, pending_field, expired_field)
    if failed > 0 and window_until > now then
        failed = failed + 1
    else
        failed = 1
        window_until = now + window_seconds * 1000
    end
    redis.call('HSET', key, 'failed', tostring(failed), 'window_until', tostring(window_until))
    redis.call('HSET', key, resolved_field, tostring(now + resolution_ttl_seconds * 1000))
    sync_expiry(key, window_until, now)
    return {1}
end

if op == 'release' then
    redis.call('HDEL', key, pending_prefix .. token, expired_prefix .. token)
    sync_expiry(key, window_until, now)
    return {1}
end

return redis.error_reply('unknown rate-limit operation')
"""


class RedisRateLimiter:
    """Redis fixed-window limiter using a single atomic Lua script per operation."""

    def __init__(
        self,
        client: Redis,
        *,
        resolution_ttl_seconds: int = ACCOUNT_RESERVATION_RESOLUTION_TTL_SECONDS,
    ) -> None:
        self._client = client
        self._resolution_ttl_seconds = max(1, resolution_ttl_seconds)

    def _eval(self, key: str, *args: str | int) -> list[object]:
        try:
            result = self._client.eval(
                _REDIS_RATE_LIMIT_SCRIPT,
                1,
                key,
                *args,
                self._resolution_ttl_seconds,
            )
        except RedisError, OSError:
            raise RateLimiterUnavailableError() from None
        if not isinstance(result, list) or not result:
            raise RateLimiterUnavailableError()
        return result

    @staticmethod
    def _coerce_int(value: object) -> int:
        if isinstance(value, (int, str, bytes, bytearray)):
            return int(value)
        raise RateLimiterUnavailableError()

    def _decision(self, key: str, op: str, limit: int, window_seconds: int) -> RateLimitDecision:
        result = self._eval(key, op, limit, window_seconds, "", 0)
        allowed = bool(self._coerce_int(result[0]))
        retry_after = self._coerce_int(result[1]) if len(result) > 1 else 0
        return RateLimitDecision(allowed, 0 if allowed else max(1, retry_after))

    def hit(self, key: str, *, limit: int, window_seconds: int) -> RateLimitDecision:
        return self._decision(key, "hit", limit, window_seconds)

    def check(self, key: str, *, limit: int, window_seconds: int) -> RateLimitDecision:
        return self._decision(key, "check", limit, window_seconds)

    def record_failure(self, key: str, *, window_seconds: int) -> None:
        self._eval(key, "record_failure", 0, window_seconds, "", 0)

    def reserve_attempt(
        self,
        key: str,
        *,
        limit: int,
        window_seconds: int,
        reservation_ttl_seconds: int | None = None,
    ) -> AttemptReservation:
        token = str(uuid4())
        ttl = _effective_reservation_ttl(window_seconds, reservation_ttl_seconds)
        result = self._eval(key, "reserve", limit, window_seconds, token, ttl)
        allowed = bool(self._coerce_int(result[0]))
        retry_after = self._coerce_int(result[1]) if len(result) > 1 else 0
        if not allowed:
            return AttemptReservation(False, None, max(1, retry_after))
        return AttemptReservation(True, token, 0)

    def commit_failure(
        self,
        key: str,
        token: str,
        *,
        window_seconds: int,
    ) -> bool:
        result = self._eval(key, "commit", 0, window_seconds, token, 0)
        return bool(self._coerce_int(result[0]))

    def release_attempt(self, key: str, token: str) -> None:
        self._eval(key, "release", 0, 0, token, 0)

    def ping(self) -> None:
        try:
            healthy = bool(self._client.ping())
        except RedisError, OSError:
            raise RateLimiterUnavailableError() from None
        if not healthy:
            raise RateLimiterUnavailableError()

    def close(self) -> None:
        try:
            self._client.close()
        except RedisError, OSError:
            return None


def initialize_rate_limiter(config: Settings) -> RateLimiter:
    limiter: RateLimiter
    if config.redis_url is None:
        if config.environment in STRICT_ENVIRONMENTS:
            raise RateLimiterUnavailableError()
        limiter = InMemoryRateLimiter()
    else:
        try:
            client = Redis.from_url(
                config.redis_url.get_secret_value(),
                socket_connect_timeout=REDIS_CONNECT_TIMEOUT_SECONDS,
                socket_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
            )
        except RedisError, OSError, ValueError:
            raise RateLimiterUnavailableError() from None
        limiter = RedisRateLimiter(client)

    try:
        limiter.ping()
    except RateLimiterUnavailableError:
        limiter.close()
        raise
    return limiter


_active_lock = threading.Lock()
_active_rate_limiter: RateLimiter | None = None


def set_active_rate_limiter(limiter: RateLimiter) -> None:
    global _active_rate_limiter
    with _active_lock:
        _active_rate_limiter = limiter


def get_active_rate_limiter() -> RateLimiter:
    global _active_rate_limiter
    with _active_lock:
        if _active_rate_limiter is None:
            if settings.environment in STRICT_ENVIRONMENTS:
                raise RateLimiterUnavailableError()
            _active_rate_limiter = InMemoryRateLimiter()
        return _active_rate_limiter


def clear_active_rate_limiter(limiter: RateLimiter) -> None:
    global _active_rate_limiter
    with _active_lock:
        if _active_rate_limiter is limiter:
            _active_rate_limiter = None
