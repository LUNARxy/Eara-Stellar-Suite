"""Signed URLs for KYC documents (OpenSpec task 11.5).

The document bytes are not inlined in the profile payload any more: the
administrator (or the investor, for their own file) asks for a short-lived URL
here and the browser fetches it from the public download endpoint, which is what
the audit trail records.

Two user-visible consequences, both reported with the task instead of silently
changing the frontends:

* `GET /v1/private/users/user` now returns `download_url` and
  `download_expires_at` on each `list_documents` item and leaves `file` as
  `null`. A client that still reads `doc.file` as base64 must switch.
* The URL is relative. A client prefixes its configured API base URL, the same
  way it does for every other request.

Authorization mirrors `read_user`: an administrator may mint a URL for any KYC
document, an investor only for their own. The URL is bound to the requester's
id and role, the document and the purpose, so it cannot be forwarded to another
principal and still work.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from starlette import status

from api.v1 import roles
from api.v1.base.base import _can_access_roles
from api.v1.base.base_login import UserCurrentLogin, _get_user_login
from api.v1.deps import _get_db
from api.v1.models import models_user
from api.v1.services import kyc_storage

router = APIRouter()


@router.get("/documents/{document_id}/url")
def read_signed_document_url(
        *,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(
            _can_access_roles(roles_can_access=[roles.ROLE_ADMIN, roles.ROLE_USER])
        ),
        document_id: int,
):
    """Mint a short-lived download URL for one KYC document."""
    document = (
        db.query(models_user.UserDataDocuments)
        .filter(models_user.UserDataDocuments.id == document_id)
        .first()
    )
    if not document:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.KYC document not found",
        )

    if current_user.role == roles.ROLE_USER and document.user_id != current_user.id:
        # Same not-found response as a missing row: an investor cannot probe
        # which document ids exist.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.KYC document not found",
        )

    signed = kyc_storage.build_download_url(
        document_id=document.id,
        owner_user_id=document.user_id,
        requester_user_id=current_user.id,
        requester_role="admin" if current_user.role == roles.ROLE_ADMIN else "user",
    )

    return {
        "id": document.id,
        "url": signed["url"],
        "expires_at": signed["expires_at"],
        "purpose": signed["purpose"],
        "document_type": document.document_type,
        "file_type": document.file_type,
    }
