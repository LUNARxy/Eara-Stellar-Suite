"""Authentication throttling, uniform answers and password reset (task 8.5).

Maps to OpenSpec `session-security`:

* SS-15 repeated failures trigger backoff (`test_repeated_failures_trigger_backoff`,
  `test_backoff_grows_and_is_capped`)
* SS-16 an unknown account looks like a wrong password
  (`test_unknown_account_matches_wrong_password`)
* SS-17 reset tokens are single use and expiring
  (`test_reset_token_single_use_and_expiry`)
* SS-18 an independent proxy layer exists
  (`test_proxy_config_provides_an_independent_limit`)

Plus the supporting checks the spec text asks for: per-IP isolation, audit
records and a uniform reset-request answer.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest


def _without_request_id(response):
    """Body minus the per-request correlation id (task 12.5)."""
    payload = response.json()
    payload.pop("request_id", None)
    return payload

import config
from api.v1.base import base_login
from api.v1.base.base_login import _get_password_hash
from api.v1.database import SessionLocal
from api.v1.emails import emails
from api.v1.models import models_security, models_user
from api.v1.services import sessions
from api.v1.services import password_reset as reset_service
from api.v1.services import rate_limit
from api.v1.services.rate_limit import AttemptLimiter, AttemptPolicy

PASSWORD = "S3cure-Passphrase-For-Tests"
NEW_PASSWORD = "An0ther-Secure-Passphrase"
LOGIN = "/v1/public/login/access_token"
REFRESH = "/v1/public/login/access_token_refresh"
RESET_REQUEST = "/v1/public/login/password_reset/request"
RESET_CONFIRM = "/v1/public/login/password_reset/confirm"
LEGACY_RECOVERY = "/v1/public/login/email_recovery_pass/victim@example.com"
REPO_ROOT = Path(__file__).resolve().parents[2]


def _create_investor() -> dict:
    suffix = uuid.uuid4().hex
    email = f"ratelimit-{suffix}@example.com"
    session = SessionLocal()
    user = models_user.User(
        email=email,
        hashed_password=_get_password_hash(PASSWORD),
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        token_version=0,
    )
    session.add(user)
    session.commit()
    payload = {"id": user.id, "email": email}
    session.close()
    return payload


def _cleanup(users: list[dict], extra_emails: list[str] | None = None) -> None:
    session = SessionLocal()
    ids = [item["id"] for item in users]
    emails_seen = [item["email"] for item in users] + list(extra_emails or [])
    if ids:
        session.query(models_security.PasswordResetToken).filter(
            models_security.PasswordResetToken.user_id.in_(ids)
        ).delete(synchronize_session=False)
        session.query(models_security.UserSession).filter(
            models_security.UserSession.user_id.in_(ids)
        ).delete(synchronize_session=False)
        session.query(models_user.User).filter(
            models_user.User.id.in_(ids)
        ).delete(synchronize_session=False)
    for email in emails_seen:
        session.query(models_security.SecurityAuditEvent).filter(
            models_security.SecurityAuditEvent.account_hash
            == reset_service.hash_token(email.strip().lower())
        ).delete(synchronize_session=False)
    session.query(models_security.SecurityAuditEvent).filter(
        models_security.SecurityAuditEvent.user_id.in_(ids or [0])
    ).delete(synchronize_session=False)
    session.commit()
    session.close()


@pytest.fixture
def investor(migrated_database):
    user = _create_investor()
    yield user
    _cleanup([user])


def _login(client, email: str, password: str = PASSWORD):
    return client.post(LOGIN, data={"username": email, "password": password})


def _refresh_cookie(response) -> str | None:
    for line in response.headers.get_list("set-cookie"):
        if line.startswith(f"{sessions.refresh_cookie_name()}="):
            return line.split(";", 1)[0].split("=", 1)[1]
    return None


# ---------------------------------------------------------------------------
# Application-layer limits
# ---------------------------------------------------------------------------


def test_repeated_failures_trigger_backoff(client):
    email = f"backoff-{uuid.uuid4().hex}@example.com"
    threshold = int(config.settings.AUTH_LOGIN_ACCOUNT_FAILURES)

    for _ in range(threshold):
        response = _login(client, email, "definitely-wrong")
        assert response.status_code == 400, response.text

    blocked = _login(client, email, "definitely-wrong")
    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"]
    assert int(blocked.headers["Retry-After"]) >= 1
    assert "Too many" in blocked.json()["detail"]

    # A blocked account cannot log in even with the right password.
    still_blocked = _login(client, email, PASSWORD)
    assert still_blocked.status_code == 429

    _cleanup([], extra_emails=[email])


def test_backoff_grows_and_is_capped():
    now = [0.0]
    limiter = AttemptLimiter(
        AttemptPolicy(
            window_seconds=60,
            threshold=2,
            backoff_base_seconds=10,
            backoff_max_seconds=25,
        ),
        clock=lambda: now[0],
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


def test_quiet_window_forgets_the_escalation():
    now = [0.0]
    limiter = AttemptLimiter(
        AttemptPolicy(
            window_seconds=60,
            threshold=2,
            backoff_base_seconds=10,
            backoff_max_seconds=10_000,
        ),
        clock=lambda: now[0],
    )
    limiter.record_failure("k")
    limiter.record_failure("k")
    assert limiter.retry_after("k") == 10

    now[0] += 10 + 61  # block expired and the window has been quiet
    limiter.record_failure("k")
    limiter.record_failure("k")
    assert limiter.retry_after("k") == 10, "a quiet window starts over"


def test_success_clears_the_account_counter(client):
    user = _create_investor()
    threshold = int(config.settings.AUTH_LOGIN_ACCOUNT_FAILURES)
    try:
        for _ in range(threshold - 1):
            assert _login(client, user["email"], "wrong").status_code == 400
        assert _login(client, user["email"], PASSWORD).status_code == 200
        # The earlier typos were forgiven, so a fresh miss does not block.
        assert _login(client, user["email"], "wrong").status_code == 400
        assert _login(client, user["email"], PASSWORD).status_code == 200
    finally:
        _cleanup([user])


def test_unknown_account_matches_wrong_password(client, monkeypatch):
    user = _create_investor()
    unknown_email = f"nobody-{uuid.uuid4().hex}@example.com"

    calls: list[int] = []
    original_verify = base_login.pwd_context.verify

    def counting_verify(secret, hashed):
        calls.append(1)
        return original_verify(secret, hashed)

    monkeypatch.setattr(base_login.pwd_context, "verify", counting_verify)

    try:
        calls.clear()
        unknown = _login(client, unknown_email, "whatever")
        unknown_calls = len(calls)

        calls.clear()
        wrong = _login(client, user["email"], "whatever")
        wrong_calls = len(calls)

        assert unknown.status_code == wrong.status_code == 400
        # `request_id` is a per-request correlation id (task 12.5), so the two
        # bodies differ only by it; everything else must be indistinguishable.
        assert _without_request_id(unknown) == _without_request_id(wrong)
        assert unknown.headers.get("WWW-Authenticate") == wrong.headers.get(
            "WWW-Authenticate"
        )
        # One bcrypt verification on each path: the unknown account is not
        # cheaper to test, which is what closes the timing oracle.
        assert unknown_calls == 1
        assert wrong_calls == 1
    finally:
        _cleanup([user], extra_emails=[unknown_email])


def test_per_ip_limit_blocks_other_accounts(client, monkeypatch):
    monkeypatch.setattr(config.settings, "AUTH_LOGIN_IP_FAILURES", 2)
    rate_limit.reset_all()
    user = _create_investor()
    addresses = [f"spray-{uuid.uuid4().hex}@example.com" for _ in range(3)]
    try:
        for address in addresses[:2]:
            assert _login(client, address, "wrong").status_code == 400

        blocked = _login(client, addresses[2], "wrong")
        assert blocked.status_code == 429

        # The right password from the same IP is refused too: the IP budget is
        # not bypassed by knowing one credential.
        assert _login(client, user["email"], PASSWORD).status_code == 429
    finally:
        _cleanup([user], extra_emails=addresses)


# ---------------------------------------------------------------------------
# Password reset
# ---------------------------------------------------------------------------


def _capture_reset_email(monkeypatch) -> dict:
    sent: dict = {}

    async def fake_send(**kwargs):
        sent.update(kwargs)

    monkeypatch.setattr(emails, "send_email_password_reset", fake_send)
    return sent


def _request_reset(client, email: str):
    return client.post(RESET_REQUEST, json={"email": email, "language": "en"})


def test_reset_request_is_uniform_for_unknown_account(client, monkeypatch):
    sent = _capture_reset_email(monkeypatch)
    user = _create_investor()
    unknown_email = f"nobody-{uuid.uuid4().hex}@example.com"
    try:
        known = _request_reset(client, user["email"])
        unknown = _request_reset(client, unknown_email)

        assert known.status_code == unknown.status_code == 200
        assert known.json() == unknown.json() == {"ok": True}
        assert sent.get("token"), "a real account gets a token"
        sent.clear()

        _request_reset(client, unknown_email)
        assert not sent, "no mail is generated for an unknown account"
    finally:
        _cleanup([user], extra_emails=[unknown_email])


def test_reset_token_single_use_and_expiry(client, monkeypatch):
    sent = _capture_reset_email(monkeypatch)
    user = _create_investor()
    try:
        assert _request_reset(client, user["email"]).status_code == 200
        token = sent["token"]

        # --- single use ---------------------------------------------------
        first = client.post(
            RESET_CONFIRM, json={"token": token, "new_password": NEW_PASSWORD}
        )
        assert first.status_code == 200, first.text

        reused = client.post(
            RESET_CONFIRM, json={"token": token, "new_password": NEW_PASSWORD}
        )
        assert reused.status_code == 400
        assert reused.json()["detail"] == "server.Invalid or expired reset token"

        # The new password works and the old one does not.
        assert _login(client, user["email"], PASSWORD).status_code == 400
        assert _login(client, user["email"], NEW_PASSWORD).status_code == 200

        # --- expiry -------------------------------------------------------
        session = SessionLocal()
        expired_token = "expired-" + uuid.uuid4().hex
        now = datetime.utcnow()
        session.add(
            models_security.PasswordResetToken(
                user_id=user["id"],
                token_hash=reset_service.hash_token(expired_token),
                expires_at=now - timedelta(minutes=1),
                date_created=now - timedelta(minutes=30),
            )
        )
        session.commit()
        session.close()

        expired = client.post(
            RESET_CONFIRM,
            json={"token": expired_token, "new_password": NEW_PASSWORD},
        )
        assert expired.status_code == 400
        assert _without_request_id(expired) == _without_request_id(reused), (
            "expired and reused look the same"
        )
    finally:
        _cleanup([user])


def test_reset_revokes_sessions_and_increments_token_version(client, monkeypatch):
    sent = _capture_reset_email(monkeypatch)
    user = _create_investor()
    try:
        login = _login(client, user["email"], PASSWORD)
        assert login.status_code == 200
        refresh_token = _refresh_cookie(login)
        csrf = login.json()["csrf_token"]

        assert _request_reset(client, user["email"]).status_code == 200
        confirmed = client.post(
            RESET_CONFIRM,
            json={"token": sent["token"], "new_password": NEW_PASSWORD},
        )
        assert confirmed.status_code == 200, confirmed.text

        client.cookies.clear()
        client.cookies.set(sessions.refresh_cookie_name(), refresh_token)
        rotated = client.get(REFRESH, headers={"X-CSRF-Token": csrf})
        assert rotated.status_code == 401, "the reset must kill open sessions"

        session = SessionLocal()
        version = session.query(models_user.User).filter(
            models_user.User.id == user["id"]
        ).one().token_version
        session.close()
        assert version >= 1
    finally:
        _cleanup([user])


def test_a_new_request_invalidates_the_previous_token(client, monkeypatch):
    sent = _capture_reset_email(monkeypatch)
    user = _create_investor()
    try:
        assert _request_reset(client, user["email"]).status_code == 200
        first_token = sent["token"]

        assert _request_reset(client, user["email"]).status_code == 200
        second_token = sent["token"]
        assert second_token != first_token

        stale = client.post(
            RESET_CONFIRM,
            json={"token": first_token, "new_password": NEW_PASSWORD},
        )
        assert stale.status_code == 400

        fresh = client.post(
            RESET_CONFIRM,
            json={"token": second_token, "new_password": NEW_PASSWORD},
        )
        assert fresh.status_code == 200
    finally:
        _cleanup([user])


def test_reset_confirm_is_throttled_per_ip(client, monkeypatch):
    monkeypatch.setattr(config.settings, "AUTH_RESET_CONFIRM_IP_ATTEMPTS", 2)
    rate_limit.reset_all()
    for _ in range(2):
        response = client.post(
            RESET_CONFIRM,
            json={"token": "x" * 43, "new_password": NEW_PASSWORD},
        )
        assert response.status_code == 400
    blocked = client.post(
        RESET_CONFIRM, json={"token": "y" * 43, "new_password": NEW_PASSWORD}
    )
    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"]


def test_legacy_temporary_password_recovery_is_gone(client):
    response = client.get(LEGACY_RECOVERY)
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Audit and the second layer
# ---------------------------------------------------------------------------


def test_attempts_are_audited_without_secrets(client):
    email = f"audit-{uuid.uuid4().hex}@example.com"
    secret_marker = "AUDIT-MUST-NOT-STORE-THIS-PASSWORD"
    try:
        _login(client, email, secret_marker)

        session = SessionLocal()
        row = (
            session.query(models_security.SecurityAuditEvent)
            .filter(
                models_security.SecurityAuditEvent.event == "login",
                models_security.SecurityAuditEvent.outcome == "failure",
            )
            .order_by(models_security.SecurityAuditEvent.id.desc())
            .first()
        )
        assert row is not None
        assert row.detail == "unknown_account"
        assert row.account_hash == reset_service.hash_token(email)
        assert row.ip_address
        for column in (row.detail, row.account_hash, row.user_agent):
            assert secret_marker not in (column or "")
        session.close()

        # The audit row is not a second copy of the address.
        session = SessionLocal()
        stored = (
            session.query(models_security.SecurityAuditEvent)
            .filter(
                models_security.SecurityAuditEvent.account_hash
                == reset_service.hash_token(email)
            )
            .all()
        )
        assert stored
        assert all(email not in (row.account_hash or "") for row in stored)
        session.close()
    finally:
        _cleanup([], extra_emails=[email])


def test_proxy_config_provides_an_independent_limit():
    conf = (REPO_ROOT / "docker" / "proxy" / "nginx.conf").read_text()
    assert "limit_req_zone $binary_remote_addr" in conf
    assert "limit_req zone=auth_per_ip" in conf
    assert "limit_req zone=auth_write_per_ip" in conf
    assert "limit_req_status 429" in conf
    assert "proxy_pass http://eara_api" in conf
    # An application-layer setting must not be the only defence.
    assert "access_token" in conf and "password_reset" in conf
