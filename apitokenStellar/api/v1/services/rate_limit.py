"""Per-IP and per-account throttling for authentication and reset.

Task 8.5 of `security-hardening`. Two policies are modelled:

* `AttemptLimiter` counts *failures* inside a sliding window. Reaching the
  threshold blocks the key for `base * 2**step` seconds (capped), and each new
  block in the same window doubles the wait: the progressive backoff the spec
  asks for. A success clears the key, so one typo does not follow a user
  around.
* `WindowLimiter` is a plain fixed-window budget for actions where every call
  counts (registration, reset confirmations, KYC uploads).

Both raise the same `429` with the same body and a `Retry-After` header, so a
blocked request never says which key tripped or whether the account exists.

Two stores exist (D-02):

* **Redis** when `RATE_LIMIT_REDIS_URL` is set. It is mandatory in production
  and is the only store that makes the budget shared: several workers or
  replicas read and write the same keys, and counters survive a restart.
  Every decision is one Lua script, so a window hit (INCR + expiry) and a
  failure record (read state, prune, escalate, write state) are atomic.
* **In-process** when the URL is empty. That is correct for a single process
  (development, tests) and is never selected in production: the settings
  validator refuses to start without a URL, and the factory ignores the
  fallback flag there.

Redis failures fail closed. In production any error while deciding is a `503`,
never a silent allow: an attacker must not be able to disable throttling by
exhausting the store. Development and test may fall back to the process
counters, but only when `RATE_LIMIT_REDIS_FALLBACK_IN_PROCESS=true`. Deleting a
counter (`record_success`, `reset`) is bookkeeping, not an admission decision,
so a failure there is logged and ignored.
"""

from __future__ import annotations

import hashlib
import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, List, Optional

import redis as redis_lib
from fastapi import Depends, HTTPException, Request
from starlette import status

import config
from api.v1.base.base_login import UserCurrentLogin, _get_user_login

logger = logging.getLogger(__name__)

TOO_MANY_DETAIL = "server.Too many attempts, try again later"
UNAVAILABLE_DETAIL = "server.Rate limit backend unavailable"
RETRY_AFTER_HEADER = "Retry-After"

DEFAULT_REDIS_KEY_PREFIX = "eara:rl:"

# Bound the in-process table so a spray of random usernames cannot grow it
# without limit. Idle keys are dropped once the table passes this size.
MAX_TRACKED_KEYS = 10_000

# `2**step` grows fast; past this many doublings the cap is already reached.
MAX_BACKOFF_STEP = 16


def normalize_identifier(value: str) -> str:
    """E-mail or admin username, normalised (no raw PII in memory keys)."""
    return str(value or "").strip().lower()


def account_key(value: str) -> str:
    """Hash the identifier: keys stay correlatable without holding the address."""
    return hashlib.sha256(normalize_identifier(value).encode("utf-8")).hexdigest()


def client_ip(request: Optional[Request]) -> str:
    """Client address as resolved by the ASGI server.

    Uvicorn runs with `--proxy-headers`, so behind a trusted proxy this is the
    forwarded client address; the app never reads `X-Forwarded-For` itself
    (client-controlled). Without a proxy it is the socket peer.
    """
    if request is None:
        return "unknown"
    client = getattr(request, "client", None)
    return (getattr(client, "host", None) or "unknown")[:45]


def too_many(retry_after: int) -> HTTPException:
    seconds = max(1, int(math.ceil(retry_after)))
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=TOO_MANY_DETAIL,
        headers={RETRY_AFTER_HEADER: str(seconds)},
    )


def store_unavailable() -> HTTPException:
    """Fail closed: the store could not decide, so the request is refused."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=UNAVAILABLE_DETAIL,
    )


def _ceil_seconds(milliseconds: float) -> int:
    if milliseconds <= 0:
        return 0
    return max(1, int(math.ceil(milliseconds / 1000.0)))


@dataclass(frozen=True)
class AttemptPolicy:
    window_seconds: float
    threshold: int
    backoff_base_seconds: float
    backoff_max_seconds: float


# ---------------------------------------------------------------------------
# In-process store (single process: development and tests only)
# ---------------------------------------------------------------------------


@dataclass
class _AttemptState:
    failures: Deque[float] = field(default_factory=deque)
    step: int = 0
    blocked_until: float = 0.0
    last_seen: float = 0.0
    last_failure: float = float("-inf")


class AttemptLimiter:
    """Sliding-window failure counter with progressive backoff."""

    def __init__(
        self,
        policy: AttemptPolicy,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._policy = policy
        self._clock = clock
        self._lock = threading.Lock()
        self._state: Dict[str, _AttemptState] = {}

    # -- internals ---------------------------------------------------------
    def _prune(self, now: float) -> None:
        if len(self._state) <= MAX_TRACKED_KEYS:
            return
        window = self._policy.window_seconds
        stale = [
            key
            for key, state in self._state.items()
            if state.blocked_until <= now
            and now - state.last_seen > window
            and now - state.last_failure > window
        ]
        for key in stale:
            self._state.pop(key, None)

    # -- read --------------------------------------------------------------
    def retry_after(self, key: str) -> int:
        """Seconds the key must wait, or 0 when it may proceed."""
        now = self._clock()
        with self._lock:
            state = self._state.get(key)
            if state is None:
                return 0
            remaining = state.blocked_until - now
            return int(math.ceil(remaining)) if remaining > 0 else 0

    def check(self, key: str) -> None:
        delay = self.retry_after(key)
        if delay:
            raise too_many(delay)

    # -- write -------------------------------------------------------------
    def record_failure(self, key: str) -> int:
        """Register one failure; returns the new block length or 0."""
        now = self._clock()
        policy = self._policy
        with self._lock:
            self._prune(now)
            state = self._state.get(key)
            if state is None:
                state = _AttemptState(last_seen=now)
                self._state[key] = state
            state.last_seen = now

            window = policy.window_seconds
            if now - state.last_failure > window:
                # A quiet window forgets the escalation, not just the count.
                state.failures.clear()
                state.step = 0
            while state.failures and now - state.failures[0] > window:
                state.failures.popleft()

            if state.blocked_until > now:
                # Already cooling down: count it, but do not extend the wait.
                return int(math.ceil(state.blocked_until - now))

            state.failures.append(now)
            state.last_failure = now
            if len(state.failures) < policy.threshold:
                return 0

            delay = min(
                policy.backoff_base_seconds * (2 ** state.step),
                policy.backoff_max_seconds,
            )
            state.step = min(state.step + 1, MAX_BACKOFF_STEP)
            state.blocked_until = now + delay
            # The window restarts after the block, so the next threshold of
            # failures is needed before the (now longer) second block.
            state.failures.clear()
            return int(math.ceil(delay))

    def record_success(self, key: str) -> None:
        with self._lock:
            self._state.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._state.clear()


@dataclass
class _WindowState:
    window_started: float
    count: int


class WindowLimiter:
    """Fixed-window budget: every call counts, no failure semantics."""

    def __init__(
        self,
        limit: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = max(1, int(limit))
        self._window = float(window_seconds)
        self._clock = clock
        self._lock = threading.Lock()
        self._state: Dict[str, _WindowState] = {}

    def hit(self, key: str) -> None:
        now = self._clock()
        with self._lock:
            state = self._state.get(key)
            if state is None or now - state.window_started >= self._window:
                state = _WindowState(window_started=now, count=0)
                self._state[key] = state
            state.count += 1
            if state.count <= self._limit:
                return
            raise too_many(state.window_started + self._window - now)

    def retry_after(self, key: str) -> int:
        now = self._clock()
        with self._lock:
            state = self._state.get(key)
            if state is None or now - state.window_started >= self._window:
                return 0
            if state.count < self._limit:
                return 0
            return int(math.ceil(state.window_started + self._window - now))

    def reset(self) -> None:
        with self._lock:
            self._state.clear()


# ---------------------------------------------------------------------------
# Redis store (shared between workers and replicas)
# ---------------------------------------------------------------------------

# Fixed window: INCR and the first-hit expiry are one script, so a counter can
# never be created without a TTL. `current == 1 or ttl < 0` also repairs a key
# written by an older version or by hand.
_WINDOW_HIT_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
local ttl = redis.call('PTTL', KEYS[1])
if current == 1 or ttl < 0 then
    redis.call('PEXPIRE', KEYS[1], ARGV[1])
    ttl = tonumber(ARGV[1])
end
if current > tonumber(ARGV[2]) then
    return {1, ttl}
end
return {0, ttl}
"""

# Failure state for one key, in a hash (no JSON: the Lua environment of some
# Redis doubles has no cjson, and a hash is easier to inspect):
#   f  failure timestamps (ms), comma separated
#   s  backoff step
#   b  blocked-until (ms)
#   l  last failure (ms)
# The whole read/decide/write runs inside Redis, so two workers cannot both see
# the last allowed attempt or overwrite each other's escalation.
_ATTEMPT_FAILURE_SCRIPT = """
local window = tonumber(ARGV[1])
local threshold = tonumber(ARGV[2])
local base = tonumber(ARGV[3])
local cap = tonumber(ARGV[4])
local max_step = tonumber(ARGV[5])
local now = tonumber(ARGV[6])

local values = redis.call('HMGET', KEYS[1], 'f', 's', 'b', 'l')
local failures_raw = values[1]
local step = tonumber(values[2] or 0)
local blocked_until = tonumber(values[3] or 0)
local last_failure = tonumber(values[4] or -1)

if blocked_until > now then
    -- Already cooling down: count nothing, do not extend the wait.
    redis.call('PEXPIRE', KEYS[1], math.max(1, math.floor(blocked_until - now + window)))
    return {0, blocked_until - now}
end

if last_failure >= 0 and now - last_failure > window then
    -- A quiet window forgets the escalation, not just the count.
    failures_raw = ''
    step = 0
end

local kept = {}
if failures_raw and #failures_raw > 0 then
    for part in string.gmatch(failures_raw, '([^,]+)') do
        local seen = tonumber(part)
        if seen and now - seen <= window then
            table.insert(kept, seen)
        end
    end
end
table.insert(kept, now)

if #kept < threshold then
    redis.call('HSET', KEYS[1], 'f', table.concat(kept, ','), 's', step, 'b', 0, 'l', now)
    redis.call('PEXPIRE', KEYS[1], math.max(1, math.floor(window)))
    return {0, 0}
end

local delay = base * (2 ^ step)
if delay > cap then
    delay = cap
end
step = step + 1
if step > max_step then
    step = max_step
end

-- The window restarts after the block, so the next threshold of failures is
-- needed before the (now longer) second block.
redis.call('HSET', KEYS[1], 'f', '', 's', step, 'b', now + delay, 'l', now)
-- Keep the block and the quiet-window memory alive for their full duration.
redis.call('PEXPIRE', KEYS[1], math.max(1, math.floor(delay + window)))
return {1, delay}
"""


def _script(client, source: str):
    """Cached EVALSHA when the client supports it, plain EVAL otherwise."""
    register = getattr(client, "register_script", None)
    if callable(register):
        return register(source)

    def call(*, keys: List[str], args: List[object]):
        return client.eval(source, len(keys), *keys, *args)

    return call


class RedisAttemptLimiter:
    """AttemptLimiter semantics backed by an atomic Redis script."""

    def __init__(
        self,
        client,
        key_prefix: str,
        policy: AttemptPolicy,
        clock: Callable[[], float] = time.time,
        fallback: Optional[AttemptLimiter] = None,
    ) -> None:
        self._client = client
        self._prefix = key_prefix
        self._policy = policy
        self._clock = clock
        self._fallback = fallback
        self._script = _script(client, _ATTEMPT_FAILURE_SCRIPT)

    def _key(self, key: str) -> str:
        return f"{self._prefix}{key}"

    def _now_ms(self) -> int:
        return int(self._clock() * 1000)

    def _blocked_until_ms(self, key: str) -> Optional[int]:
        raw = self._client.hget(self._key(key), "b")
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        try:
            return int(float(raw))
        except (TypeError, ValueError):
            return None

    def _unavailable(self, key: str) -> int:
        if self._fallback is not None:
            logger.warning(
                "rate_limit.redis_unavailable scope=%s; using the in-process fallback",
                self._prefix,
            )
            return self._fallback.retry_after(key)
        raise store_unavailable()

    def retry_after(self, key: str) -> int:
        try:
            blocked_until = self._blocked_until_ms(key)
        except (redis_lib.RedisError, OSError):
            return self._unavailable(key)
        if blocked_until is None:
            return 0
        return _ceil_seconds(blocked_until - self._now_ms())

    def check(self, key: str) -> None:
        delay = self.retry_after(key)
        if delay:
            raise too_many(delay)

    def record_failure(self, key: str) -> int:
        policy = self._policy
        arguments = [
            int(policy.window_seconds * 1000),
            int(policy.threshold),
            int(policy.backoff_base_seconds * 1000),
            int(policy.backoff_max_seconds * 1000),
            MAX_BACKOFF_STEP,
            self._now_ms(),
        ]
        try:
            result = self._script(keys=[self._key(key)], args=arguments)
        except (redis_lib.RedisError, OSError):
            if self._fallback is not None:
                logger.warning(
                    "rate_limit.redis_unavailable scope=%s; using the in-process fallback",
                    self._prefix,
                )
                return self._fallback.record_failure(key)
            raise store_unavailable()
        if not result:
            return 0
        return _ceil_seconds(float(result[1]))

    def record_success(self, key: str) -> None:
        # A failed delete must not turn a correct password into an error: the
        # admission decision already ran, and the leftover counter is bounded
        # by its TTL.
        try:
            self._client.delete(self._key(key))
        except (redis_lib.RedisError, OSError):
            if self._fallback is not None:
                self._fallback.record_success(key)
            logger.warning(
                "rate_limit.redis_unavailable scope=%s; success not cleared",
                self._prefix,
            )

    def reset(self) -> None:
        self._delete_prefix()
        if self._fallback is not None:
            self._fallback.reset()

    def _delete_prefix(self) -> None:
        try:
            keys = list(self._client.scan_iter(match=f"{self._prefix}*", count=500))
            if keys:
                self._client.delete(*keys)
        except (redis_lib.RedisError, OSError):
            logger.warning(
                "rate_limit.redis_unavailable scope=%s; reset skipped", self._prefix
            )


class RedisWindowLimiter:
    """Fixed-window budget backed by one atomic INCR + expiry script."""

    def __init__(
        self,
        client,
        key_prefix: str,
        limit: int,
        window_seconds: float,
        clock: Callable[[], float] = time.time,
        fallback: Optional[WindowLimiter] = None,
    ) -> None:
        self._client = client
        self._prefix = key_prefix
        self._limit = max(1, int(limit))
        self._window = float(window_seconds)
        self._clock = clock
        self._fallback = fallback
        self._script = _script(client, _WINDOW_HIT_SCRIPT)

    def _key(self, key: str) -> str:
        return f"{self._prefix}{key}"

    def _unavailable_or_fallback(self, key: str) -> int:
        if self._fallback is not None:
            logger.warning(
                "rate_limit.redis_unavailable scope=%s; using the in-process fallback",
                self._prefix,
            )
            return self._fallback.retry_after(key)
        raise store_unavailable()

    def hit(self, key: str) -> None:
        try:
            exceeded, ttl_ms = self._script(
                keys=[self._key(key)],
                args=[int(self._window * 1000), self._limit],
            )
        except (redis_lib.RedisError, OSError):
            if self._fallback is not None:
                logger.warning(
                    "rate_limit.redis_unavailable scope=%s; using the in-process fallback",
                    self._prefix,
                )
                return self._fallback.hit(key)
            raise store_unavailable()
        if int(exceeded):
            raise too_many(_ceil_seconds(float(ttl_ms)))

    def retry_after(self, key: str) -> int:
        try:
            current = self._client.get(self._key(key))
            ttl_ms = self._client.pttl(self._key(key))
        except (redis_lib.RedisError, OSError):
            return self._unavailable_or_fallback(key)
        if current is None:
            return 0
        if isinstance(current, bytes):
            current = current.decode("utf-8")
        try:
            count = int(current)
        except (TypeError, ValueError):
            return 0
        if count < self._limit:
            return 0
        if not ttl_ms or int(ttl_ms) < 0:
            return 0
        return _ceil_seconds(float(ttl_ms))

    def reset(self) -> None:
        try:
            keys = list(self._client.scan_iter(match=f"{self._prefix}*", count=500))
            if keys:
                self._client.delete(*keys)
        except (redis_lib.RedisError, OSError):
            logger.warning(
                "rate_limit.redis_unavailable scope=%s; reset skipped", self._prefix
            )


# ---------------------------------------------------------------------------
# Store selection
# ---------------------------------------------------------------------------


def _redis_url() -> str:
    return str(getattr(config.settings, "RATE_LIMIT_REDIS_URL", "") or "").strip()


def _redis_key_prefix() -> str:
    value = str(
        getattr(config.settings, "RATE_LIMIT_REDIS_KEY_PREFIX", "") or ""
    ).strip()
    return value or DEFAULT_REDIS_KEY_PREFIX


def _fallback_allowed() -> bool:
    """The process store is a development convenience, never a production one."""
    settings = config.settings
    if str(settings.ENVIRONMENT or "").strip().lower() == "production":
        return False
    return bool(getattr(settings, "RATE_LIMIT_REDIS_FALLBACK_IN_PROCESS", False))


_redis_clients: Dict[str, object] = {}
_redis_clients_lock = threading.Lock()


def _redis_client():
    """One connection pool per URL, built lazily.

    Redis-py connects on the first command, so this does not block startup.
    Timeouts are short: a hung store must fail the request (503), not hold it.
    """
    url = _redis_url()
    if not url:
        return None
    settings = config.settings
    timeout = float(getattr(settings, "RATE_LIMIT_REDIS_TIMEOUT_SECONDS", 1.0))
    with _redis_clients_lock:
        client = _redis_clients.get(url)
        if client is None:
            client = redis_lib.Redis.from_url(
                url,
                decode_responses=True,
                socket_connect_timeout=timeout,
                socket_timeout=timeout,
                health_check_interval=30,
            )
            _redis_clients[url] = client
        return client


def _attempt_limiter(name: str, policy: AttemptPolicy):
    client = _redis_client()
    if client is None:
        return AttemptLimiter(policy)
    fallback = AttemptLimiter(policy) if _fallback_allowed() else None
    return RedisAttemptLimiter(
        client,
        f"{_redis_key_prefix()}{name}:",
        policy,
        fallback=fallback,
    )


def _window_limiter(name: str, limit: int, window_seconds: float):
    client = _redis_client()
    if client is None:
        return WindowLimiter(limit, window_seconds)
    fallback = (
        WindowLimiter(limit, window_seconds) if _fallback_allowed() else None
    )
    return RedisWindowLimiter(
        client,
        f"{_redis_key_prefix()}{name}:",
        limit,
        window_seconds,
        fallback=fallback,
    )


# ---------------------------------------------------------------------------
# Guard and policy wiring
# ---------------------------------------------------------------------------


@dataclass
class AttemptGuard:
    """The two keys a single attempt is measured against."""

    ip_limiter: Any
    account_limiter: Any
    ip_key: str
    account_key: str

    def check(self) -> None:
        delay = max(
            self.ip_limiter.retry_after(self.ip_key),
            self.account_limiter.retry_after(self.account_key),
        )
        if delay:
            raise too_many(delay)

    def failure(self) -> int:
        return max(
            self.ip_limiter.record_failure(self.ip_key),
            self.account_limiter.record_failure(self.account_key),
        )

    def success(self) -> None:
        # Only the account key is forgiven: an attacker who owns one valid
        # account must not be able to reset the per-IP budget with it.
        self.account_limiter.record_success(self.account_key)


_limiters: Dict[str, object] = {}
_limiters_lock = threading.Lock()


def _settings():
    return config.settings


def _attempt_policy(threshold: int) -> AttemptPolicy:
    settings = _settings()
    return AttemptPolicy(
        window_seconds=float(settings.AUTH_RATE_LIMIT_WINDOW_SECONDS),
        threshold=max(1, int(threshold)),
        backoff_base_seconds=float(settings.AUTH_BACKOFF_BASE_SECONDS),
        backoff_max_seconds=float(settings.AUTH_BACKOFF_MAX_SECONDS),
    )


def _limiter(name: str, factory: Callable[[], Any]) -> Any:
    """Build each limiter once per process, after settings are loaded."""
    with _limiters_lock:
        limiter = _limiters.get(name)
        if limiter is None:
            limiter = factory()
            _limiters[name] = limiter
        return limiter


def _window() -> float:
    return float(_settings().AUTH_RATE_LIMIT_WINDOW_SECONDS)


def login_guard(request: Optional[Request], *, account: str) -> AttemptGuard:
    settings = _settings()
    ip_limiter = _limiter(
        "login-ip",
        lambda: _attempt_limiter(
            "login-ip", _attempt_policy(settings.AUTH_LOGIN_IP_FAILURES)
        ),
    )
    account_limiter = _limiter(
        "login-account",
        lambda: _attempt_limiter(
            "login-account", _attempt_policy(settings.AUTH_LOGIN_ACCOUNT_FAILURES)
        ),
    )
    return AttemptGuard(
        ip_limiter=ip_limiter,
        account_limiter=account_limiter,
        ip_key=f"ip:{client_ip(request)}",
        account_key=f"account:{account_key(account)}",
    )


def reset_request_guard(
    request: Optional[Request], *, account: str
) -> AttemptGuard:
    settings = _settings()
    ip_limiter = _limiter(
        "reset-request-ip",
        lambda: _attempt_limiter(
            "reset-request-ip",
            _attempt_policy(settings.AUTH_RESET_REQUEST_IP_ATTEMPTS),
        ),
    )
    account_limiter = _limiter(
        "reset-request-account",
        lambda: _attempt_limiter(
            "reset-request-account",
            _attempt_policy(settings.AUTH_RESET_REQUEST_ACCOUNT_ATTEMPTS),
        ),
    )
    return AttemptGuard(
        ip_limiter=ip_limiter,
        account_limiter=account_limiter,
        ip_key=f"ip:{client_ip(request)}",
        account_key=f"account:{account_key(account)}",
    )


def registration_limiter() -> Any:
    limit = int(_settings().AUTH_REGISTER_ATTEMPTS)
    return _limiter(
        "register", lambda: _window_limiter("register", limit, _window())
    )


def reset_confirm_limiter() -> Any:
    limit = int(_settings().AUTH_RESET_CONFIRM_IP_ATTEMPTS)
    return _limiter(
        "reset-confirm", lambda: _window_limiter("reset-confirm", limit, _window())
    )


def kyc_submission_limiter() -> Any:
    limit = int(_settings().AUTH_KYC_SUBMISSION_ATTEMPTS)
    return _limiter(
        "kyc-submission",
        lambda: _window_limiter("kyc-submission", limit, _window()),
    )


def reset_all() -> None:
    """Drop every counter and rebuild policies from current settings (tests)."""
    with _limiters_lock:
        instances = list(_limiters.values())
        _limiters.clear()
    for instance in instances:
        reset = getattr(instance, "reset", None)
        if callable(reset):
            reset()


def kyc_submission_guard(
    request: Request,
    current_user: UserCurrentLogin = Depends(_get_user_login),
) -> None:
    """Per-account and per-IP budget for KYC uploads.

    Declared as a FastAPI dependency so the endpoints keep their signatures.
    The account key is the authenticated id, never the `user_id` path value: an
    investor may only upload KYC for themselves, so keying on the path would
    let them rotate keys by sending a different id.
    """
    limiter = kyc_submission_limiter()
    limiter.hit(f"user:{int(current_user.id)}")
    limiter.hit(f"ip:{client_ip(request)}")
