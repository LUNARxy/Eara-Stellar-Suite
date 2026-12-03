"""Shared rate-limit store (D-02).

The application limiter has two backends:

* Redis when `RATE_LIMIT_REDIS_URL` is set. It is mandatory in production and
  is the only one that makes the budget shared between workers and replicas.
* The in-process table otherwise (one process: development and tests).

These tests pin the Redis half without a live server: `fakeredis[lua]` runs the
same scripts, so atomicity is exercised for real. They cover the shared budget,
the atomic window/expiry, the backoff parity with the process store, concurrent
failure accounting, the fail-closed 503 in production, and the rule that the
process store is never selected in production.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import fakeredis
import pytest
import redis as redis_lib
from fastapi import HTTPException

import config
from api.v1.services import rate_limit
from api.v1.services.rate_limit import AttemptLimiter, AttemptPolicy

LOGIN = "/v1/public/login/access_token"


class BrokenRedis:
    """Every command fails the way an unreachable Redis does."""

    def register_script(self, source):  # noqa: ARG002
        def call(*args, **kwargs):  # noqa: ARG001
            raise redis_lib.ConnectionError("store is down")

        return call

    def __getattr__(self, name):  # noqa: ARG004
        def call(*args, **kwargs):  # noqa: ARG001
            raise redis_lib.ConnectionError("store is down")

        return call


def _fake() -> fakeredis.FakeRedis:
    return fakeredis.FakeRedis(decode_responses=True)


def _policy(
    *, window=60.0, threshold=2, base=10.0, cap=25.0
) -> AttemptPolicy:
    return AttemptPolicy(
        window_seconds=window,
        threshold=threshold,
        backoff_base_seconds=base,
        backoff_max_seconds=cap,
    )


# ---------------------------------------------------------------------------
# One budget across processes
# ---------------------------------------------------------------------------


def test_window_budget_is_shared_between_two_instances():
    client = _fake()
    first = rate_limit.RedisWindowLimiter(client, "test:window:", 2, 60)
    second = rate_limit.RedisWindowLimiter(client, "test:window:", 2, 60)

    first.hit("ip:1")
    first.hit("ip:1")

    with pytest.raises(HTTPException) as blocked:
        second.hit("ip:1")

    assert blocked.value.status_code == 429
    assert int(blocked.value.headers["Retry-After"]) >= 1
    assert second.retry_after("ip:1") >= 1


def test_failure_budget_is_shared_between_two_instances():
    client = _fake()
    now = [0.0]
    policy = _policy()
    first = rate_limit.RedisAttemptLimiter(
        client, "test:attempt:", policy, clock=lambda: now[0]
    )
    second = rate_limit.RedisAttemptLimiter(
        client, "test:attempt:", policy, clock=lambda: now[0]
    )

    first.record_failure("account:abc")
    first.record_failure("account:abc")

    with pytest.raises(HTTPException) as blocked:
        second.check("account:abc")

    assert blocked.value.status_code == 429
    assert blocked.value.headers["Retry-After"] == "10"
    assert second.retry_after("account:abc") == 10


def test_window_hit_sets_an_expiry_in_the_same_operation():
    client = _fake()
    limiter = rate_limit.RedisWindowLimiter(client, "test:window:", 3, 60)

    limiter.hit("ip:1")

    ttl_ms = client.pttl("test:window:ip:1")
    assert 0 < ttl_ms <= 60_000, "a fresh counter must already carry its TTL"
    assert client.get("test:window:ip:1") == "1"


def test_failure_state_expires_and_success_clears_it():
    client = _fake()
    limiter = rate_limit.RedisAttemptLimiter(
        client, "test:attempt:", _policy(), clock=lambda: 0.0
    )

    limiter.record_failure("account:abc")
    assert client.exists("test:attempt:account:abc") == 1
    ttl_ms = client.pttl("test:attempt:account:abc")
    assert 0 < ttl_ms <= 60_000

    limiter.record_success("account:abc")
    assert client.exists("test:attempt:account:abc") == 0


# ---------------------------------------------------------------------------
# Parity with the process store
# ---------------------------------------------------------------------------


def test_backoff_grows_and_is_capped_on_redis():
    client = _fake()
    now = [0.0]
    limiter = rate_limit.RedisAttemptLimiter(
        client, "test:backoff:", _policy(), clock=lambda: now[0]
    )

    limiter.record_failure("k")
    limiter.record_failure("k")
    assert limiter.retry_after("k") == 10

    now[0] += 10
    limiter.record_failure("k")
    limiter.record_failure("k")
    assert limiter.retry_after("k") == 20, "second block must be longer"

    now[0] += 20
    limiter.record_failure("k")
    limiter.record_failure("k")
    assert limiter.retry_after("k") == 25, "backoff must stop at the cap"


def test_quiet_window_forgets_the_escalation_on_redis():
    client = _fake()
    now = [0.0]
    limiter = rate_limit.RedisAttemptLimiter(
        client,
        "test:quiet:",
        _policy(cap=10_000.0),
        clock=lambda: now[0],
    )

    limiter.record_failure("k")
    limiter.record_failure("k")
    assert limiter.retry_after("k") == 10

    now[0] += 10 + 61  # block expired and the window has been quiet
    limiter.record_failure("k")
    limiter.record_failure("k")
    assert limiter.retry_after("k") == 10, "a quiet window starts over"


def test_a_block_is_not_extended_by_further_failures():
    client = _fake()
    now = [0.0]
    limiter = rate_limit.RedisAttemptLimiter(
        client, "test:blocked:", _policy(threshold=1), clock=lambda: now[0]
    )

    assert limiter.record_failure("k") == 10
    now[0] += 4
    assert limiter.record_failure("k") == 6, "already cooling down"
    now[0] += 6
    assert limiter.retry_after("k") == 0


# ---------------------------------------------------------------------------
# Concurrency
# ---------------------------------------------------------------------------


def test_concurrent_failures_are_not_lost():
    client = _fake()
    limiter = rate_limit.RedisAttemptLimiter(
        client,
        "test:concurrent:",
        _policy(threshold=10_000, cap=10_000.0),
        clock=lambda: 0.0,
    )

    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(lambda _: limiter.record_failure("k"), range(50)))

    recorded = client.hget("test:concurrent:k", "f")
    assert recorded is not None
    assert len(recorded.split(",")) == 50, "every failure must be counted once"


def test_concurrent_window_hits_raise_exactly_the_excess():
    client = _fake()
    limiter = rate_limit.RedisWindowLimiter(client, "test:concurrent-window:", 20, 60)

    def hit(_):
        try:
            limiter.hit("ip:1")
            return 200
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(max_workers=16) as pool:
        codes = list(pool.map(hit, range(50)))

    assert codes.count(200) == 20
    assert codes.count(429) == 30
    assert int(client.get("test:concurrent-window:ip:1")) == 50


# ---------------------------------------------------------------------------
# Fail closed
# ---------------------------------------------------------------------------


def test_redis_failure_is_a_503_for_attempts():
    limiter = rate_limit.RedisAttemptLimiter(BrokenRedis(), "test:", _policy())

    with pytest.raises(HTTPException) as failed:
        limiter.check("k")

    assert failed.value.status_code == 503
    assert "unavailable" in failed.value.detail


def test_redis_failure_is_a_503_for_windows():
    limiter = rate_limit.RedisWindowLimiter(BrokenRedis(), "test:", 2, 60)

    with pytest.raises(HTTPException) as failed:
        limiter.hit("k")

    assert failed.value.status_code == 503


def test_redis_failure_on_a_login_attempt_returns_503(client, monkeypatch):
    """End-to-end: an unreachable store refuses the request, never allows it."""
    monkeypatch.setattr(config.settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(
        config.settings, "RATE_LIMIT_REDIS_URL", "redis://:secret@redis:6379/0"
    )
    monkeypatch.setattr(rate_limit, "_redis_client", lambda: BrokenRedis())
    rate_limit.reset_all()
    try:
        response = client.post(
            LOGIN,
            data={"username": "nobody@example.com", "password": "whatever"},
        )
        assert response.status_code == 503
        assert "unavailable" in response.json()["detail"]
    finally:
        rate_limit.reset_all()


def test_development_can_fall_back_only_when_explicitly_configured(
    monkeypatch,
):
    policy = _policy()
    now = [0.0]

    fallback = AttemptLimiter(policy, clock=lambda: now[0])
    limiter = rate_limit.RedisAttemptLimiter(
        BrokenRedis(), "test:", policy, clock=lambda: now[0], fallback=fallback
    )

    # Unreachable store + explicit fallback: the process counters decide.
    limiter.check("k")
    limiter.record_failure("k")
    limiter.record_failure("k")
    assert limiter.retry_after("k") == 10

    monkeypatch.setattr(config.settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(
        config.settings, "RATE_LIMIT_REDIS_FALLBACK_IN_PROCESS", False
    )
    assert rate_limit._fallback_allowed() is False

    monkeypatch.setattr(
        config.settings, "RATE_LIMIT_REDIS_FALLBACK_IN_PROCESS", True
    )
    assert rate_limit._fallback_allowed() is True

    # ... but never in production, whatever the flag says.
    monkeypatch.setattr(config.settings, "ENVIRONMENT", "production")
    assert rate_limit._fallback_allowed() is False


# ---------------------------------------------------------------------------
# Store selection
# ---------------------------------------------------------------------------


def test_production_selects_redis_and_never_the_process_store(monkeypatch):
    client = _fake()
    monkeypatch.setattr(config.settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(
        config.settings, "RATE_LIMIT_REDIS_URL", "redis://:secret@redis:6379/0"
    )
    # Even a stray flag cannot bring the process store back in production.
    monkeypatch.setattr(
        config.settings, "RATE_LIMIT_REDIS_FALLBACK_IN_PROCESS", True
    )
    monkeypatch.setattr(rate_limit, "_redis_client", lambda: client)
    rate_limit.reset_all()
    try:
        guard = rate_limit.login_guard(None, account="user@example.com")
        assert isinstance(guard.ip_limiter, rate_limit.RedisAttemptLimiter)
        assert isinstance(guard.account_limiter, rate_limit.RedisAttemptLimiter)
        assert guard.ip_limiter._fallback is None
        assert isinstance(
            rate_limit.registration_limiter(), rate_limit.RedisWindowLimiter
        )
    finally:
        rate_limit.reset_all()


def test_development_without_a_url_keeps_the_process_store(monkeypatch):
    monkeypatch.setattr(config.settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(config.settings, "RATE_LIMIT_REDIS_URL", "")
    rate_limit.reset_all()
    try:
        guard = rate_limit.login_guard(None, account="user@example.com")
        assert isinstance(guard.ip_limiter, rate_limit.AttemptLimiter)
        assert isinstance(
            rate_limit.registration_limiter(), rate_limit.WindowLimiter
        )
    finally:
        rate_limit.reset_all()
