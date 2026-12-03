"""Per-IP and per-account throttling for authentication and reset.

Task 8.5 of `security-hardening`. This stack has no Redis, so the backend is
in-process: a dictionary behind a lock, keyed by scope and principal. That is
deliberately the *first* layer, not a distributed guarantee:

* One process, one budget. Behind several workers each process keeps its own
  counters, so the independent proxy limit in `docker/proxy/nginx.conf` is
  required, not optional. See `docs/rate-limits.md`.
* State is lost on restart. Acceptable for a failure window measured in
  minutes, and every decision worth keeping is also written to
  `security_audit_event` by `services/audit.py`.

Two policies are modelled:

* `AttemptLimiter` counts *failures* inside a sliding window. Reaching the
  threshold blocks the key for `base * 2**step` seconds (capped), and each new
  block in the same window doubles the wait: the progressive backoff the spec
  asks for. A success clears the key, so one typo does not follow a user
  around.
* `WindowLimiter` is a plain fixed-window budget for actions where every call
  counts (registration, reset confirmations, KYC uploads).

Both raise the same `429` with the same body and a `Retry-After` header, so a
blocked request never says which key tripped or whether the account exists.
"""

from __future__ import annotations

import hashlib
import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Deque, Dict, Optional

from fastapi import Depends, HTTPException, Request
from starlette import status

import config
from api.v1.base.base_login import UserCurrentLogin, _get_user_login

TOO_MANY_DETAIL = "server.Too many attempts, try again later"
RETRY_AFTER_HEADER = "Retry-After"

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


@dataclass(frozen=True)
class AttemptPolicy:
    window_seconds: float
    threshold: int
    backoff_base_seconds: float
    backoff_max_seconds: float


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


@dataclass
class AttemptGuard:
    """The two keys a single attempt is measured against."""

    ip_limiter: AttemptLimiter
    account_limiter: AttemptLimiter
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


# ---------------------------------------------------------------------------
# Policy wiring
# ---------------------------------------------------------------------------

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


def _limiter(name: str, factory: Callable[[], object]):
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
        "login-ip", lambda: AttemptLimiter(_attempt_policy(settings.AUTH_LOGIN_IP_FAILURES))
    )
    account_limiter = _limiter(
        "login-account",
        lambda: AttemptLimiter(_attempt_policy(settings.AUTH_LOGIN_ACCOUNT_FAILURES)),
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
        lambda: AttemptLimiter(
            _attempt_policy(settings.AUTH_RESET_REQUEST_IP_ATTEMPTS)
        ),
    )
    account_limiter = _limiter(
        "reset-request-account",
        lambda: AttemptLimiter(
            _attempt_policy(settings.AUTH_RESET_REQUEST_ACCOUNT_ATTEMPTS)
        ),
    )
    return AttemptGuard(
        ip_limiter=ip_limiter,
        account_limiter=account_limiter,
        ip_key=f"ip:{client_ip(request)}",
        account_key=f"account:{account_key(account)}",
    )


def registration_limiter() -> WindowLimiter:
    limit = int(_settings().AUTH_REGISTER_ATTEMPTS)
    return _limiter(
        "register", lambda: WindowLimiter(limit, _window())
    )


def reset_confirm_limiter() -> WindowLimiter:
    limit = int(_settings().AUTH_RESET_CONFIRM_IP_ATTEMPTS)
    return _limiter(
        "reset-confirm", lambda: WindowLimiter(limit, _window())
    )


def kyc_submission_limiter() -> WindowLimiter:
    limit = int(_settings().AUTH_KYC_SUBMISSION_ATTEMPTS)
    return _limiter(
        "kyc-submission", lambda: WindowLimiter(limit, _window())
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
