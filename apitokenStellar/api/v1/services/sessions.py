"""Refresh-session lifecycle: cookies, rotation, reuse detection, revocation.

Tasks 8.1-8.4 of `security-hardening`. The refresh token is a 256-bit opaque
value delivered only in an `HttpOnly` cookie; the database keeps its hash, the
session id, the token family and the CSRF hash (`user_session`).

Rules implemented here:

* Rotation: every refresh marks the presented row `is_revoked` with reason
  `rotated` and inserts a new row in the same family.
* Reuse detection: presenting a row already revoked by rotation means the token
  leaked, so the whole family is revoked (`reuse_detected`).
* Server-side logout: the row and every descendant of its family are revoked.
* CSRF: cookie-authenticated mutations must echo the token whose hash is stored
  on the session. Checking the hash (not the raw value) is what makes the
  double-submit usable without storing a second plaintext secret.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Optional

from fastapi import HTTPException, Request, Response
from sqlalchemy.orm import Session
from starlette import status

import config
from api.v1 import roles
from api.v1.models import models_security

# Defaults, kept in sync with `config.Settings`; the runtime value is read from
# settings on every call so a developer can override it per environment.
REFRESH_COOKIE_NAME = "eara_refresh"
CSRF_COOKIE_NAME = "eara_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"

ROTATED = "rotated"
REUSE_DETECTED = "reuse_detected"
LOGOUT = "logout"
EXPIRED = "expired"
PASSWORD_CHANGE = "password_change"
ACCOUNT_DISABLED = "account_disabled"


def _settings():
    return config.settings


def _now() -> datetime:
    """Naive UTC, matching the rest of the schema."""
    return datetime.utcnow()


def hash_token(value: str) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def refresh_cookie_name() -> str:
    return _settings().AUTH_REFRESH_COOKIE_NAME or REFRESH_COOKIE_NAME


def csrf_cookie_name() -> str:
    return _settings().AUTH_CSRF_COOKIE_NAME or CSRF_COOKIE_NAME


def cookie_secure() -> bool:
    """Secure flag: explicit override, otherwise off only in development."""
    settings = _settings()
    if settings.AUTH_COOKIE_SECURE is not None:
        return bool(settings.AUTH_COOKIE_SECURE)
    return settings.ENVIRONMENT != "development"


def _cookie_common() -> dict:
    settings = _settings()
    common: dict = {
        "path": settings.AUTH_COOKIE_PATH,
        "samesite": settings.AUTH_COOKIE_SAMESITE,
        "secure": cookie_secure(),
    }
    if settings.AUTH_COOKIE_DOMAIN:
        common["domain"] = settings.AUTH_COOKIE_DOMAIN
    return common


def set_auth_cookies(
    response: Response,
    *,
    refresh_token: str,
    csrf_token: str,
    max_age: int,
) -> None:
    """Set the refresh cookie (script-invisible) and the CSRF cookie (readable).

    The CSRF cookie is deliberately *not* HttpOnly: JavaScript has to echo it in
    `X-CSRF-Token`, and it is not a credential. Cross-origin script still cannot
    read it, which is what makes the double submit a CSRF defence.
    """
    common = _cookie_common()
    response.set_cookie(
        refresh_cookie_name(),
        refresh_token,
        httponly=True,
        max_age=max_age,
        **common,
    )
    response.set_cookie(
        csrf_cookie_name(),
        csrf_token,
        httponly=False,
        max_age=max_age,
        **common,
    )


def clear_auth_cookies(response: Response) -> None:
    common = _cookie_common()
    response.delete_cookie(refresh_cookie_name(), **common)
    response.delete_cookie(csrf_cookie_name(), **common)


def _unauthorized(detail: str = "server.Refresh token is not valid") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _csrf_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="server.CSRF token missing or invalid",
    )


def _request_metadata(request: Optional[Request]) -> dict:
    if request is None:
        return {"user_agent": None, "ip_address": None}
    agent = request.headers.get("user-agent")
    client = getattr(request, "client", None)
    return {
        "user_agent": (agent or "")[:255] or None,
        "ip_address": (getattr(client, "host", None) or "")[:45] or None,
    }


def create_session(
    db: Session,
    *,
    user_id: int,
    role: str,
    request: Optional[Request] = None,
) -> dict:
    """Open a new refresh session. Returns the plaintext tokens, once."""
    settings = _settings()
    refresh_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    now = _now()
    session = models_security.UserSession(
        id=str(uuid.uuid4()),
        user_id=int(user_id),
        role=role,
        token_family=str(uuid.uuid4()),
        refresh_token_hash=hash_token(refresh_token),
        csrf_token_hash=hash_token(csrf_token),
        is_revoked=False,
        date_created=now,
        last_used_at=now,
        expires_at=now + timedelta(minutes=settings.AUTH_REFRESH_TOKEN_EXPIRE_MINUTES),
        **_request_metadata(request),
    )
    db.add(session)
    db.commit()
    return {
        "session": session,
        "refresh_token": refresh_token,
        "csrf_token": csrf_token,
        "max_age": int(settings.AUTH_REFRESH_TOKEN_EXPIRE_MINUTES * 60),
        "expires_in": int(settings.AUTH_ACCESS_TOKEN_EXPIRE_MINUTES * 60),
    }


def require_csrf(session: models_security.UserSession, presented: Optional[str]) -> None:
    """Reject a mutation that cannot prove it can read the CSRF value."""
    value = (presented or "").strip()
    if not value or not secrets.compare_digest(
        hash_token(value), session.csrf_token_hash or ""
    ):
        raise _csrf_error()


def _revoke_family(
    db: Session, session: models_security.UserSession, *, reason: str
) -> None:
    db.query(models_security.UserSession).filter(
        models_security.UserSession.token_family == session.token_family,
        models_security.UserSession.is_revoked.is_(False),
    ).update(
        {"is_revoked": True, "revoked_reason": reason},
        synchronize_session=False,
    )
    db.commit()


def authenticate_refresh(
    db: Session, *, presented_token: str, csrf_token: Optional[str]
) -> models_security.UserSession:
    """Validate a presented refresh token without rotating it yet.

    Reuse of a rotated token revokes the whole family here, before the caller
    gets a chance to issue new credentials. The caller then loads the current
    account state and, if it is still valid, calls `rotate_session`.
    """
    session = (
        db.query(models_security.UserSession)
        .filter(
            models_security.UserSession.refresh_token_hash
            == hash_token(presented_token)
        )
        .first()
    )
    if not session:
        raise _unauthorized()

    now = _now()
    if session.expires_at and session.expires_at <= now:
        if not session.is_revoked:
            session.is_revoked = True
            session.revoked_reason = EXPIRED
            db.commit()
        raise _unauthorized()

    require_csrf(session, csrf_token)

    if session.is_revoked:
        if session.revoked_reason == ROTATED:
            _revoke_family(db, session, reason=REUSE_DETECTED)
        raise _unauthorized()

    return session


def rotate_session(
    db: Session, session: models_security.UserSession, *, request: Optional[Request] = None
) -> dict:
    """Consume the presented row and issue a new one in the same family."""
    settings = _settings()
    now = _now()

    session.is_revoked = True
    session.revoked_reason = ROTATED
    session.last_used_at = now

    refresh_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    rotated = models_security.UserSession(
        id=str(uuid.uuid4()),
        user_id=session.user_id,
        role=session.role,
        token_family=session.token_family,
        refresh_token_hash=hash_token(refresh_token),
        csrf_token_hash=hash_token(csrf_token),
        is_revoked=False,
        date_created=now,
        last_used_at=now,
        expires_at=now + timedelta(minutes=settings.AUTH_REFRESH_TOKEN_EXPIRE_MINUTES),
        **_request_metadata(request),
    )
    db.add(rotated)
    db.commit()
    return {
        "session": rotated,
        "refresh_token": refresh_token,
        "csrf_token": csrf_token,
        "max_age": int(settings.AUTH_REFRESH_TOKEN_EXPIRE_MINUTES * 60),
        "expires_in": int(settings.AUTH_ACCESS_TOKEN_EXPIRE_MINUTES * 60),
    }


def revoke_session(
    db: Session, *, presented_token: str, csrf_token: Optional[str], reason: str = LOGOUT
) -> Optional[models_security.UserSession]:
    """Server-side logout: revoke the row and every descendant in its family."""
    session = (
        db.query(models_security.UserSession)
        .filter(
            models_security.UserSession.refresh_token_hash
            == hash_token(presented_token)
        )
        .first()
    )
    if not session:
        return None

    require_csrf(session, csrf_token)

    db.query(models_security.UserSession).filter(
        models_security.UserSession.token_family == session.token_family,
        models_security.UserSession.is_revoked.is_(False),
    ).update(
        {"is_revoked": True, "revoked_reason": reason},
        synchronize_session=False,
    )
    db.commit()
    return session


def revoke_user_sessions(
    db: Session,
    user_id: int,
    *,
    reason: str,
    role: str = roles.ROLE_USER,
    commit: bool = True,
) -> int:
    """Revoke every open session of one account, scoped to its principal table.

    `users` and `users_admins` keep separate id sequences, so id 7 exists in
    both tables and the session row cannot be identified by `user_id` alone.
    The default is the investor role because that is the only account type that
    changes a password or gets deactivated here; an administrator revocation
    has to pass `role=ROLE_ADMIN` explicitly.
    """
    revoked = (
        db.query(models_security.UserSession)
        .filter(
            models_security.UserSession.user_id == int(user_id),
            models_security.UserSession.role == role,
            models_security.UserSession.is_revoked.is_(False),
        )
        .update(
            {"is_revoked": True, "revoked_reason": reason},
            synchronize_session=False,
        )
    )
    if commit:
        db.commit()
    return int(revoked or 0)
