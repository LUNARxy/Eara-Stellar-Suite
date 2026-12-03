"""Single-use, expiring password reset tokens.

Task 8.5 of `security-hardening`. The previous flow generated a temporary
password, wrote it into `users.change_hashed_password` and e-mailed it; it was
reusable for 24 h, never invalidated the old password and answered `404` for an
unknown address (an enumeration oracle). This module replaces it:

* `request_token` issues a 256-bit random token, stores only its SHA-256 hash,
  expires it after `AUTH_RESET_TOKEN_TTL_MINUTES` (15 by default) and consumes
  every outstanding token for the account. The caller answers the same way
  whether or not the account exists.
* `confirm` consumes the token with a conditional UPDATE (`consumed_at IS
  NULL`), so two concurrent confirms cannot both succeed, then changes the
  password, clears any legacy temporary password, increments `token_version`
  and revokes every refresh session. A reused, unknown or expired token is the
  same `ResetTokenInvalid`.

Delivery is out of band (e-mail) and must never block the response: the
endpoints schedule it as a background task, which is also what keeps the
request time flat for unknown accounts.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

import config
from api.v1 import roles
from api.v1.base.base_login import _get_password_hash
from api.v1.models import models_security, models_user
from api.v1.services import sessions

# 32 bytes -> 43 characters of urlsafe text, far beyond guessing.
RESET_TOKEN_BYTES = 32

REUSED = "reused"
EXPIRED = "expired"
UNKNOWN = "unknown"


class ResetTokenInvalid(Exception):
    """Uniform failure: unknown, expired or already consumed."""

    def __init__(self, reason: str = UNKNOWN) -> None:
        super().__init__(reason)
        self.reason = reason


def _now() -> datetime:
    """Naive UTC, matching the rest of the schema."""
    return datetime.utcnow()


def hash_token(value: str) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def normalize_email(value: str) -> str:
    return str(value or "").strip().lower()


def _ttl_minutes() -> int:
    return max(1, int(config.settings.AUTH_RESET_TOKEN_TTL_MINUTES))


def request_token(
    db: Session, *, email: str, requested_ip: Optional[str] = None
) -> Optional[str]:
    """Issue a token for an active account.

    Returns the plaintext token once (for the e-mail), or `None` when the
    account does not exist or is inactive. Callers must answer identically in
    both cases.
    """
    normalised = normalize_email(email)
    if not normalised:
        return None

    user = (
        db.query(models_user.User)
        .filter(
            models_user.User.email == normalised,
            models_user.User.is_active.is_(True),
        )
        .first()
    )
    if not user:
        return None

    now = _now()
    # One live token per account: a second request invalidates the first, so a
    # leaked mail cannot be used after the user asks for another.
    db.query(models_security.PasswordResetToken).filter(
        models_security.PasswordResetToken.user_id == user.id,
        models_security.PasswordResetToken.consumed_at.is_(None),
    ).update({"consumed_at": now}, synchronize_session=False)

    token = secrets.token_urlsafe(RESET_TOKEN_BYTES)
    db.add(
        models_security.PasswordResetToken(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=now + timedelta(minutes=_ttl_minutes()),
            requested_ip=(requested_ip or "")[:45] or None,
            date_created=now,
        )
    )
    db.commit()
    return token


def confirm(db: Session, *, token: str, new_password: str) -> int:
    """Consume a token and change the password. Returns the user id."""
    presented = str(token or "").strip()
    if not presented:
        raise ResetTokenInvalid(UNKNOWN)

    row = (
        db.query(models_security.PasswordResetToken)
        .filter(models_security.PasswordResetToken.token_hash == hash_token(presented))
        .first()
    )
    if row is None:
        raise ResetTokenInvalid(UNKNOWN)
    if row.consumed_at is not None:
        raise ResetTokenInvalid(REUSED)
    now = _now()
    if row.expires_at <= now:
        raise ResetTokenInvalid(EXPIRED)

    user = (
        db.query(models_user.User)
        .filter(models_user.User.id == row.user_id)
        .first()
    )
    if user is None or not user.is_active:
        raise ResetTokenInvalid(UNKNOWN)

    # Hash before the conditional update: the expensive work happens while the
    # token is still unconsumed, and a failure below rolls it all back.
    new_hash = _get_password_hash(new_password)

    consumed = (
        db.query(models_security.PasswordResetToken)
        .filter(
            models_security.PasswordResetToken.id == row.id,
            models_security.PasswordResetToken.consumed_at.is_(None),
        )
        .update({"consumed_at": now}, synchronize_session=False)
    )
    if consumed != 1:
        # Another request won the race; the token was already used.
        db.rollback()
        raise ResetTokenInvalid(REUSED)

    user.hashed_password = new_hash
    # Legacy temporary-password fields: nothing issues them any more, and a
    # leftover value must not keep working after a reset.
    user.change_hashed_password = None
    user.change_password_date = None
    # A password change invalidates every token minted before it (task 8.3).
    user.token_version = int(user.token_version or 0) + 1
    sessions.revoke_user_sessions(
        db,
        user.id,
        reason=sessions.PASSWORD_CHANGE,
        role=roles.ROLE_USER,
        commit=False,
    )
    db.add(user)
    db.commit()
    return int(user.id)
