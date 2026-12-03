"""One-off migration of plaintext document rows into the encrypted volume.

D-05 covered two stores that were written before `services/document_storage.py`
existed:

* `invest_order.proof_file` (fiat payment proofs);
* `users_documents_others.file` (supporting documents, including legacy rows
  that stored the payload inline as base64).

Run it after `alembic upgrade head`:

    uv run python -m api.v1.services.document_migration payment-proofs --dry-run
    uv run python -m api.v1.services.document_migration payment-proofs
    uv run python -m api.v1.services.document_migration user-documents
    uv run python -m api.v1.services.document_migration all

The command is idempotent: it only selects rows whose value is not already an
encrypted storage key, so a second run reports nothing and changes nothing.

A plaintext file is shredded only after the encrypted copy has been written,
read back, compared with the source digest and committed. If Vault fails the
row and its source are left untouched; the next run retries it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from typing import Optional

from sqlalchemy.orm import Session

# Every model module must be imported, exactly as `alembic/env.py` does: this
# CLI runs in its own interpreter, and a flush sorts tables by walking their
# foreign keys. Importing only the two stores this migration touches leaves
# `invest` (and the rest) out of `Base.metadata`, so updating `invest_order`
# raises `NoReferencedTableError` on `invest_order.invest_id` at commit time.
from api.v1.models import (  # noqa: F401
    models_blockchain,
    models_governor,
    models_invest,
    models_security,
    models_user,
)
from api.v1.services import audit, document_storage

LOGGER = logging.getLogger("eara.documents.migration")


class MigrationVerificationError(Exception):
    pass


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _verify_stored(
    stored: document_storage.StoredDocument,
    *,
    expected_sha256: str,
    expected_owner_id: int,
    expected_binding_id: Optional[str] = None,
) -> None:
    data, _mime, _meta = document_storage.read_document(
        stored.key,
        expected_kind=stored.kind,
        expected_owner_id=expected_owner_id,
        expected_binding_id=expected_binding_id,
    )
    if _sha256(data) != expected_sha256:
        raise MigrationVerificationError(
            f"decrypted document {stored.key} does not match the source digest"
        )


def _record_migration(
    db: Session,
    *,
    event: str,
    resource: str,
    user_id: int,
    resource_id: Optional[int],
    detail: str,
) -> None:
    audit.record(
        db,
        event=event,
        outcome=audit.SUCCESS,
        user_id=int(user_id),
        resource=resource,
        resource_id=resource_id,
        detail=detail[:120],
    )


def migrate_payment_proofs(
    *, db: Session, dry_run: bool = False
) -> list[dict]:
    rows = (
        db.query(models_security.InvestOrder)
        .filter(models_security.InvestOrder.proof_file.isnot(None))
        .all()
    )
    results: list[dict] = []
    root = document_storage.ensure_layout()

    for order in rows:
        value = str(order.proof_file or "")
        if not value or document_storage.is_encrypted_key(value):
            continue
        if dry_run:
            results.append(
                {"id": order.id, "action": "would_migrate", "source": value}
            )
            continue

        try:
            plaintext, mime, _source = document_storage.read_payment_proof(
                value, owner_id=order.user_id, order_id=order.id
            )
        except (FileNotFoundError, document_storage.DocumentStorageError):
            results.append({"id": order.id, "action": "skipped", "reason": "missing_source"})
            continue

        digest = _sha256(plaintext)
        work = root / ".tmp" / f"migrate-proof-{order.id}.bin"
        stored = None
        try:
            work.write_bytes(plaintext)
            stored = document_storage.store_document(
                kind=document_storage.KIND_PAYMENT_PROOF,
                owner_id=order.user_id,
                binding_id=str(order.id),
                source=work,
                mime=mime,
            )
            _verify_stored(
                stored,
                expected_sha256=digest,
                expected_owner_id=order.user_id,
                expected_binding_id=str(order.id),
            )
        except document_storage.DocumentStorageUnavailable:
            results.append({"id": order.id, "action": "failed", "reason": "vault_unavailable"})
            raise
        except BaseException:
            if stored is not None:
                document_storage.delete_document(stored.key)
            results.append({"id": order.id, "action": "failed", "reason": "verification"})
            raise
        finally:
            document_storage.shred_plaintext(work)

        order.proof_file = stored.key
        order.proof_storage_kind = "encrypted"
        order.proof_sha256 = stored.sha256
        try:
            db.commit()
        except BaseException:
            db.rollback()
            document_storage.delete_document(stored.key)
            raise

        # Only now is the plaintext safe to remove: the row points at a
        # ciphertext that was already read back and verified.
        document_storage.shred_plaintext(document_storage.legacy_source_path(value))

        _record_migration(
            db,
            event=audit.PAYMENT_PROOF_ACCESS,
            resource="payment_proof",
            user_id=order.user_id,
            resource_id=None,
            detail=f"migrated:{order.id}",
        )
        results.append({"id": order.id, "action": "migrated", "key": stored.key})

    return results


def migrate_user_documents(
    *, db: Session, dry_run: bool = False
) -> list[dict]:
    rows = db.query(models_user.UserDocumentsOthers).all()
    results: list[dict] = []
    root = document_storage.ensure_layout()

    for row in rows:
        value = str(row.file or "")
        if not value or document_storage.is_encrypted_key(value):
            continue
        if dry_run:
            source = (
                "base64"
                if document_storage.decode_legacy_base64(value) is not None
                else "file"
            )
            results.append(
                {"id": row.id, "action": "would_migrate", "source": source}
            )
            continue

        try:
            plaintext, mime, source = document_storage.read_user_document(
                value, expected_owner_id=row.user_id
            )
        except (FileNotFoundError, document_storage.DocumentStorageError):
            results.append({"id": row.id, "action": "skipped", "reason": "missing_source"})
            continue

        digest = _sha256(plaintext)
        work = root / ".tmp" / f"migrate-document-{row.id}.bin"
        stored = None
        try:
            work.write_bytes(plaintext)
            stored = document_storage.store_document(
                kind=document_storage.KIND_USER_DOCUMENT,
                owner_id=row.user_id,
                source=work,
                mime=mime,
            )
            _verify_stored(
                stored,
                expected_sha256=digest,
                expected_owner_id=row.user_id,
            )
        except document_storage.DocumentStorageUnavailable:
            results.append({"id": row.id, "action": "failed", "reason": "vault_unavailable"})
            raise
        except BaseException:
            if stored is not None:
                document_storage.delete_document(stored.key)
            results.append({"id": row.id, "action": "failed", "reason": "verification"})
            raise
        finally:
            document_storage.shred_plaintext(work)

        row.file = stored.key
        row.storage_kind = "encrypted"
        row.content_sha256 = stored.sha256
        if not row.document_type:
            row.document_type = stored.mime
        try:
            db.commit()
        except BaseException:
            db.rollback()
            document_storage.delete_document(stored.key)
            raise

        if source == "legacy_file":
            document_storage.shred_plaintext(
                document_storage.legacy_source_path(value)
            )

        _record_migration(
            db,
            event=audit.USER_DOCUMENT_ACCESS,
            resource="user_document",
            user_id=row.user_id,
            resource_id=row.id,
            detail=f"migrated:{source}",
        )
        results.append({"id": row.id, "action": "migrated", "key": stored.key})

    return results


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate plaintext documents")
    parser.add_argument(
        "command", choices=["payment-proofs", "user-documents", "all"]
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    from api.v1.database import SessionLocal

    session = SessionLocal()
    try:
        results: dict[str, list[dict]] = {}
        if args.command in ("payment-proofs", "all"):
            results["payment_proofs"] = migrate_payment_proofs(
                db=session, dry_run=args.dry_run
            )
        if args.command in ("user-documents", "all"):
            results["user_documents"] = migrate_user_documents(
                db=session, dry_run=args.dry_run
            )
    finally:
        session.close()

    if args.as_json:
        print(json.dumps(results, indent=2, default=str))
    else:
        for group, items in results.items():
            print(f"== {group} ==")
            for item in items:
                print(
                    f"{item.get('action'):>14}  "
                    f"{item.get('key') or item.get('id')}  "
                    f"{item.get('reason') or item.get('source') or ''}"
                )
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI
    sys.exit(main())
