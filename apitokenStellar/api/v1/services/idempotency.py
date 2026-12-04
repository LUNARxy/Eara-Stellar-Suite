"""Idempotency keys for financial commands.

A financial command is executed at most once per key. The `idempotency_key`
unique constraint is the lock: the first caller inserts the claim and runs the
command; a retry with the same key and payload returns the stored response
without running it again; a retry with a different payload is rejected.

The command must be safe to re-run from a clean transaction when it fails, and
must not have committed before raising. Rows are kept for
`IDEMPOTENCY_RETENTION_HOURS` so an operator can inspect the original result.
"""

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette import status

from api.v1.models import models_security

IDEMPOTENCY_RETENTION_HOURS = 24
MAX_KEY_LENGTH = 128

CommandResult = Tuple[int, Dict, bool]


class IdempotencyError(Exception):
    """The key was reused with a different request or is already running."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def request_hash(payload: Dict) -> str:
    """Stable digest of the command's inputs, without secrets in the clear."""
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def purge_expired(db: Session, *, now: Optional[datetime] = None) -> int:
    """Delete idempotency claims whose retention window has passed.

    Rows are kept for `IDEMPOTENCY_RETENTION_HOURS` so an operator can inspect
    the original response; nothing reads them after that (a key older than the
    window is accepted as new again). `process.purge_idempotency` calls this.
    """
    cutoff = now or _utcnow()
    return (
        db.query(models_security.IdempotencyKey)
        .filter(
            models_security.IdempotencyKey.expires_at.isnot(None),
            models_security.IdempotencyKey.expires_at < cutoff,
        )
        .delete(synchronize_session=False)
    )


def _stored_response(row) -> CommandResult:
    try:
        body = json.loads(row.response_body or "{}")
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {"result": body}
    return int(row.response_status or 200), body, False


def run_idempotent(
    db: Session,
    *,
    key: str,
    command: str,
    payload: Dict,
    fn: Callable[[], Tuple[int, Dict]],
) -> CommandResult:
    """Run `fn` once per key and return `(status, body, executed)`.

    `fn` returns `(status_code, body)`. It may commit its own movement; the
    claim row is committed first, so two callers cannot both execute.
    """
    normalized = str(key or "").strip()
    if not normalized:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="server.Idempotency key is required",
        )
    if len(normalized) > MAX_KEY_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="server.Idempotency key is too long",
        )

    digest = request_hash(payload)
    existing = (
        db.query(models_security.IdempotencyKey)
        .filter(models_security.IdempotencyKey.idempotency_key == normalized)
        .first()
    )
    if existing:
        if existing.request_hash != digest:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="server.Idempotency key was reused with a different request",
            )
        if existing.response_status is not None:
            return _stored_response(existing)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Command with this idempotency key is already in progress",
        )

    claim = models_security.IdempotencyKey(
        idempotency_key=normalized,
        user_id=payload.get("user_id"),
        command=command,
        request_hash=digest,
        expires_at=_utcnow() + timedelta(hours=IDEMPOTENCY_RETENTION_HOURS),
    )
    db.add(claim)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Command with this idempotency key is already in progress",
        ) from exc

    try:
        status_code, body = fn()
    except Exception:
        # The command failed and did not commit a movement, so the key is safe
        # to release for a retry.
        db.rollback()
        db.query(models_security.IdempotencyKey).filter(
            models_security.IdempotencyKey.idempotency_key == normalized
        ).delete()
        db.commit()
        raise

    row = (
        db.query(models_security.IdempotencyKey)
        .filter(models_security.IdempotencyKey.idempotency_key == normalized)
        .one()
    )
    row.response_status = int(status_code)
    row.response_body = json.dumps(body, default=str)
    try:
        db.commit()
    except Exception:  # noqa: BLE001 - the movement is already committed
        db.rollback()
        logging.exception(
            "Could not store idempotency response for key %s", normalized
        )
    return int(status_code), body, True
