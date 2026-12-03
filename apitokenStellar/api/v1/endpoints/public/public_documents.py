"""Signed-URL download of a `users_documents_others` supporting document.

The admin console used to receive these files as base64 inside the list
response. They are now enveloped on disk and served by this route, which is the
same pattern as `/v1/public/kyc/documents/{id}`:

* the HMAC in the query string is the credential, because an `<img>`/`<a>` tag
  cannot attach a bearer token;
* the signature covers the document id, the owner, the requester's id and role,
  the purpose and the expiry, so a URL minted for one document or principal does
  not work for another;
* the requester is re-read from the database on every request, so deactivation
  and role changes apply immediately;
* every outcome appends `user_document_access` to `security_audit_event`, and a
  successful read is refused if the audit row cannot be written.
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session
from starlette import status

from api.v1 import roles
from api.v1.deps import _get_db
from api.v1.endpoints.public.public_kyc import _registered_principal
from api.v1.models import models_user
from api.v1.services import audit, document_storage

router = APIRouter()

_NOT_AVAILABLE = "server.Document not available"
_UNAVAILABLE = "server.Document storage is unavailable"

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
        event=audit.USER_DOCUMENT_ACCESS,
        outcome=outcome,
        request=request,
        user_id=user_id,
        resource="user_document",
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


@router.get("/others/{document_id}")
def download_user_document(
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
    if purpose != document_storage.PURPOSE_USER_VIEW:
        _deny(db, request, detail="wrong_purpose", document_id=document_id, user_id=uid)

    if not document_storage.expiry_is_acceptable(exp):
        _deny(db, request, detail="expired", document_id=document_id, user_id=uid)

    document = (
        db.query(models_user.UserDocumentsOthers)
        .filter(models_user.UserDocumentsOthers.id == document_id)
        .first()
    )
    if not document:
        # Same status as a bad signature: an unauthenticated caller must not be
        # able to enumerate which document ids exist.
        _deny(db, request, detail="not_found", document_id=document_id)

    if not document_storage.verify_download_signature(
        document_id=document.id,
        owner_user_id=document.user_id,
        requester_user_id=uid,
        requester_role=r,
        purpose=purpose,
        exp=exp,
        signature=sig,
    ):
        _deny(
            db, request, detail="bad_signature", document_id=document.id, user_id=uid
        )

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
        content, mime, source = document_storage.read_user_document(
            document.file, expected_owner_id=document.user_id
        )
    except FileNotFoundError:
        _deny(db, request, detail="missing_file", document_id=document.id, user_id=uid)
    except document_storage.DocumentStorageUnavailable:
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
    except document_storage.DocumentStorageError:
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
        detail=source,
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
        "Content-Disposition": f'inline; filename="document-{document.id}.{extension}"',
    }
    return Response(content=content, media_type=mime, headers=headers)
