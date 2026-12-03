"""Signed-URL download of a KYC document (OpenSpec task 11.5).

This route is under `/v1/public` because a `<img>`/`<a>` tag cannot attach a
bearer token: the signed query string *is* the credential. It is not
unauthenticated, though. The signature covers the document id, the owner, the
requester's id and role, the purpose and the expiry, so:

* a URL minted for one document does not work for another;
* a URL minted for one principal does not work for another (the requester is
  re-read from the database on every request, so a deactivated account fails);
* a URL only works for `kyc_document_view`, never for any future purpose;
* it expires within `KYC_SIGNED_URL_TTL_SECONDS`, and a URL claiming a longer
  life than the configured ceiling is refused even if the HMAC is valid.

Every outcome — granted, expired, bad signature, out of scope, storage
unavailable — appends a `kyc_document_access` row to `security_audit_event`.
The granted path fails closed if that row cannot be written: a document is not
served without a record of it.
"""

import time
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session
from starlette import status

from api.v1 import roles
from api.v1.base.base_login import _principal_from_db
from api.v1.deps import _get_db
from api.v1.models import models_user
from api.v1.services import audit, kyc_storage

router = APIRouter()

_NOT_AVAILABLE = "server.KYC document not available"
_UNAVAILABLE = "server.KYC document storage is unavailable"

_EXTENSIONS = {
    "application/pdf": "pdf",
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
}


def _audit(
    db: Session,
    request: Request,
    *,
    outcome: str,
    user_id: Optional[int] = None,
    document_id: Optional[int] = None,
    detail: str,
) -> bool:
    return audit.record(
        db,
        event=audit.KYC_DOCUMENT_ACCESS,
        outcome=outcome,
        request=request,
        user_id=user_id,
        resource="kyc_document",
        resource_id=document_id,
        detail=detail,
    )


def _deny(
    db: Session,
    request: Request,
    *,
    detail: str,
    document_id: Optional[int] = None,
    user_id: Optional[int] = None,
    status_code: int = status.HTTP_403_FORBIDDEN,
) -> None:
    _audit(
        db,
        request,
        outcome=audit.DENIED,
        user_id=user_id,
        document_id=document_id,
        detail=detail,
    )
    raise HTTPException(status_code=status_code, detail=_NOT_AVAILABLE)


@router.get("/documents/{document_id}")
def download_kyc_document(
        *,
        request: Request,
        db: Session = Depends(_get_db),
        document_id: int,
        uid: int = Query(...),
        r: str = Query(...),
        purpose: str = Query(...),
        exp: int = Query(...),
        sig: str = Query(...),
):
    """Serve the decrypted document only when every claim still holds."""
    if purpose != kyc_storage.PURPOSE_VIEW:
        _deny(db, request, detail="wrong_purpose", document_id=document_id, user_id=uid)

    if not kyc_storage.expiry_is_acceptable(exp):
        _deny(db, request, detail="expired", document_id=document_id, user_id=uid)

    document = (
        db.query(models_user.UserDataDocuments)
        .filter(models_user.UserDataDocuments.id == document_id)
        .first()
    )
    if not document:
        # Same status as a bad signature: an unauthenticated caller must not be
        # able to enumerate which document ids exist.
        _deny(db, request, detail="not_found", document_id=document_id)

    if not kyc_storage.verify_download_signature(
        document_id=document.id,
        owner_user_id=document.user_id,
        requester_user_id=uid,
        requester_role=r,
        purpose=purpose,
        exp=exp,
        signature=sig,
    ):
        _deny(db, request, detail="bad_signature", document_id=document.id, user_id=uid)

    principal = _registered_principal(db, uid, r)
    if principal is None:
        _deny(
            db,
            request,
            detail="unknown_principal",
            document_id=document.id,
            user_id=uid,
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    if principal.role == roles.ROLE_USER and document.user_id != principal.id:
        _deny(db, request, detail="out_of_scope", document_id=document.id, user_id=uid)

    try:
        content, mime, encrypted = kyc_storage.read_stored_document(document.file)
    except FileNotFoundError:
        _deny(db, request, detail="missing_file", document_id=document.id, user_id=uid)
    except kyc_storage.KycStorageUnavailable:
        _audit(
            db,
            request,
            outcome=audit.FAILURE,
            user_id=uid,
            document_id=document.id,
            detail="vault_unavailable",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_UNAVAILABLE
        )
    except kyc_storage.KycStorageError:
        _audit(
            db,
            request,
            outcome=audit.FAILURE,
            user_id=uid,
            document_id=document.id,
            detail="corrupt_document",
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=_NOT_AVAILABLE
        )

    # A document is not served without a durable record of who read it.
    if not _audit(
        db,
        request,
        outcome=audit.SUCCESS,
        user_id=uid,
        document_id=document.id,
        detail="decrypted" if encrypted else "legacy_plaintext",
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_UNAVAILABLE
        )

    extension = _EXTENSIONS.get(mime, "bin")
    headers = {
        "Cache-Control": "no-store, max-age=0",
        "Pragma": "no-cache",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Content-Disposition": f'inline; filename="kyc-{document.id}.{extension}"',
    }
    return Response(content=content, media_type=mime, headers=headers)


def _registered_principal(db: Session, uid: int, role_claim: str) -> Any:
    """Load the principal named by the URL from the database.

    The role is part of the signature, so `r=admin` can only ever resolve in the
    administrators table and `r=user` in the investors table. A row that no
    longer exists, or an investor that is inactive, resolves to `None`.
    """
    if role_claim == "admin":
        role = roles.ROLE_ADMIN
    elif role_claim == "user":
        role = roles.ROLE_USER
    else:
        return None

    try:
        principal, _version = _principal_from_db(db, user_id=uid, role=role)
    except HTTPException:
        return None
    return principal
