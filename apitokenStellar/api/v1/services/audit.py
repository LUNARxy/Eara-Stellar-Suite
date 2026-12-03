"""Append-only security audit trail.

Task 8.5 of `security-hardening`: authentication, password reset and
registration attempts are recorded so a brute force, an enumeration sweep or a
reset-token reuse can be reconstructed afterwards.

Rules:

* One row per attempt, written *after* the main transaction commits, so an
  audit failure can never roll back a legitimate login.
* The identifier is stored as a SHA-256 hash. The row correlates attempts
  without also becoming a second copy of the user table.
* `detail` is a short reason code (`bad_password`, `rate_limited`, ...). No
  password, token, hash or request body may be written here, ever.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Optional

from fastapi import Request
from sqlalchemy.orm import Session

from api.v1.models import models_security

LOGGER = logging.getLogger("eara.audit")

LOGIN = "login"
PASSWORD_RESET_REQUEST = "password_reset_request"
PASSWORD_RESET_CONFIRM = "password_reset_confirm"
REGISTRATION = "registration"
KYC_SUBMISSION = "kyc_submission"
# An administrative request for an invest outside the principal's scope.
INVEST_SCOPE = "invest_scope"
# A KYC document was opened through its signed URL, or removed by retention.
KYC_DOCUMENT_ACCESS = "kyc_document_access"
# A fiat payment proof was uploaded, read or removed.
PAYMENT_PROOF_ACCESS = "payment_proof_access"
# A `users_documents_others` supporting document was uploaded, read or removed.
USER_DOCUMENT_ACCESS = "user_document_access"

SUCCESS = "success"
FAILURE = "failure"
DENIED = "denied"


def _account_hash(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    normalised = str(value).strip().lower()
    if not normalised:
        return None
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


def _request_metadata(request: Optional[Request]) -> dict:
    if request is None:
        return {"ip_address": None, "user_agent": None, "request_id": None}
    agent = request.headers.get("user-agent")
    client = getattr(request, "client", None)
    return {
        "ip_address": (getattr(client, "host", None) or "")[:45] or None,
        "user_agent": (agent or "")[:255] or None,
        "request_id": (getattr(request.state, "request_id", None) or "")[:64] or None,
    }


def record(
    db: Session,
    *,
    event: str,
    outcome: str,
    request: Optional[Request] = None,
    account: Optional[str] = None,
    user_id: Optional[int] = None,
    resource: Optional[str] = None,
    resource_id: Optional[int] = None,
    detail: Optional[str] = None,
) -> bool:
    """Write one audit row. Returns `False` when it could not be written.

    Auditing must not break a legitimate login, so the write is best effort for
    the authentication events. A caller that *requires* a durable record (a KYC
    document read, task 11.5) can inspect the return value and fail closed.
    """
    try:
        db.add(
            models_security.SecurityAuditEvent(
                event=event,
                outcome=outcome,
                account_hash=_account_hash(account),
                user_id=int(user_id) if user_id is not None else None,
                resource=(str(resource)[:50] if resource else None),
                resource_id=int(resource_id) if resource_id is not None else None,
                detail=(str(detail)[:120] if detail else None),
                **_request_metadata(request),
            )
        )
        db.commit()
        return True
    except Exception:  # pragma: no cover - defensive
        db.rollback()
        LOGGER.warning(
            "security audit write failed: event=%s outcome=%s", event, outcome
        )
        return False
