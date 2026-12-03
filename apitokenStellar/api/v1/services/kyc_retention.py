"""Retention, secure deletion and legacy migration for KYC documents.

OpenSpec `security-hardening` task 11.5 and the `data-protection` scenario
"Retention deletes the document".

Run it as a job, not from a request:

    uv run python -m api.v1.services.kyc_retention purge --dry-run
    uv run python -m api.v1.services.kyc_retention purge
    uv run python -m api.v1.services.kyc_retention migrate-legacy

`purge` walks the KYC volume, reads each `.meta` sidecar and deletes every
document whose `retention_until` is in the past. Deletion means overwrite then
unlink (`kyc_storage.delete_document`), removes the sidecar, drops the
`users_data_documents` row and appends an audit event.

`migrate-legacy` is the one-off bridge for files uploaded before this task: it
encrypts each plaintext `private/upload_files/...` KYC file, rewrites the row to
the encrypted key and shreds the original. Until it runs, those old files are
still plaintext on disk, so run it before the first production review.

Backups are separate: `services.kyc_backup` writes an archive that is encrypted
with a Transit-wrapped data key. A retention purge cannot reach into an older
backup archive; the operational rule is that backups expire on their own
schedule and a restore is followed by `purge`, which is what the spec's
"and from backups according to the retention policy" means in practice. That
step is documented in docs/kyc-protection.md.
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from sqlalchemy.orm import Session

from api.v1.models import models_user
from api.v1.services import audit, kyc_storage

LOGGER = logging.getLogger("eara.kyc.retention")


def _parse_instant(value) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def purge_expired(
    *,
    now: Optional[datetime] = None,
    dry_run: bool = False,
    db: Optional[Session] = None,
    on_delete: Optional[Callable[[str], None]] = None,
) -> list[dict]:
    """Delete every document whose retention window has closed.

    Returns one record per examined document so a dry run is useful and a real
    run leaves a machine-readable trail.
    """
    instant = now or datetime.now(timezone.utc)
    results: list[dict] = []

    for meta_path, meta in kyc_storage.iter_metadata():
        key = meta.get("storage_key")
        if not key:
            results.append({"key": str(meta_path), "action": "skipped", "reason": "no_key"})
            continue

        retention_until = _parse_instant(meta.get("retention_until"))
        if retention_until is None:
            results.append({"key": key, "action": "skipped", "reason": "no_retention"})
            continue
        if retention_until > instant:
            results.append(
                {
                    "key": key,
                    "action": "retained",
                    "retention_until": retention_until.isoformat(),
                }
            )
            continue

        if dry_run:
            results.append(
                {
                    "key": key,
                    "action": "would_delete",
                    "retention_until": retention_until.isoformat(),
                }
            )
            continue

        deleted = kyc_storage.delete_document(key)
        if db is not None:
            db.query(models_user.UserDataDocuments).filter(
                models_user.UserDataDocuments.file == key
            ).delete(synchronize_session=False)
            db.commit()
        if on_delete is not None:
            on_delete(key)
        if db is not None:
            audit.record(
                db,
                event=audit.KYC_DOCUMENT_ACCESS,
                outcome=audit.SUCCESS,
                user_id=meta.get("user_id"),
                resource="kyc_document",
                detail=f"retention_deleted:{key}"[:120],
            )
        results.append(
            {
                "key": key,
                "action": "deleted" if deleted else "missing",
                "retention_until": retention_until.isoformat(),
            }
        )

    return results


def migrate_legacy(
    *, db: Session, dry_run: bool = False
) -> list[dict]:
    """Encrypt plaintext KYC files recorded before task 11.5.

    The original file is shredded only after the encrypted copy and the updated
    row are durable. A Vault outage stops the migration instead of leaving a
    half-encrypted set: rows already converted stay converted and the rest are
    retried on the next run (the query only selects unencrypted rows).
    """
    rows = (
        db.query(models_user.UserDataDocuments)
        .filter(models_user.UserDataDocuments.file.isnot(None))
        .all()
    )
    results: list[dict] = []
    root = kyc_storage.ensure_layout()

    for row in rows:
        if kyc_storage.is_encrypted_key(row.file):
            continue

        source = Path("private") / str(row.file)
        if not source.is_file():
            results.append({"id": row.id, "action": "skipped", "reason": "missing_source"})
            continue
        if dry_run:
            results.append({"id": row.id, "action": "would_migrate", "key": row.file})
            continue

        mime = _mime_for(source, row.document_type)
        work = root / ".tmp" / f"migrate-{row.id}-{Path(row.file).name}"
        try:
            shutil.copyfile(source, work)
            stored = kyc_storage.store_document(
                user_id=row.user_id,
                source=work,
                mime=mime,
                file_type=row.file_type,
            )
        except kyc_storage.KycStorageUnavailable:
            results.append({"id": row.id, "action": "failed", "reason": "vault_unavailable"})
            raise
        finally:
            _shred(work)

        row.file = stored.key
        row.document_type = stored.document_type
        db.commit()
        _shred(source)
        results.append({"id": row.id, "action": "migrated", "key": stored.key})

    return results


def _mime_for(source: Path, document_type: Optional[str]) -> str:
    if document_type == "pdf":
        return "application/pdf"
    try:
        import magic

        return magic.from_file(str(source), mime=True)
    except Exception:  # pragma: no cover - libmagic missing
        return "application/octet-stream"


def _shred(path: Path) -> None:
    kyc_storage.shred_plaintext(path)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="KYC retention and legacy migration")
    parser.add_argument("command", choices=["purge", "migrate-legacy"])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if args.command == "purge":
        from api.v1.database import SessionLocal

        session = SessionLocal()
        try:
            results = purge_expired(dry_run=args.dry_run, db=session)
        finally:
            session.close()
    else:
        from api.v1.database import SessionLocal

        session = SessionLocal()
        try:
            results = migrate_legacy(db=session, dry_run=args.dry_run)
        finally:
            session.close()

    if args.as_json:
        print(json.dumps(results, indent=2))
    else:
        for item in results:
            print(f"{item.get('action'):>14}  {item.get('key') or item.get('id')}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI
    sys.exit(main())
