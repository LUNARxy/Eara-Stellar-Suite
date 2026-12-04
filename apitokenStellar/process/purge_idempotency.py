"""Delete expired `idempotency_key` rows once.

The repository has no scheduler, so this is a command, not a daemon:

    cd apitokenStellar
    uv run python -m process.purge_idempotency [--dry-run]

Rows are kept for `IDEMPOTENCY_RETENTION_HOURS` (24 h) after the command ran,
so an operator can still inspect the recorded response. After that nothing reads
them and the table only grows; a daily cron entry is enough.

Exit status:
    0  the purge ran (and committed, unless `--dry-run`)
    1  the run failed
"""

import argparse
import sys
from datetime import datetime, timezone

from api.v1.database import SessionLocal
from api.v1.models import models_security
from api.v1.services.idempotency import purge_expired


def _expired_query(db, now):
    return db.query(models_security.IdempotencyKey).filter(
        models_security.IdempotencyKey.expires_at.isnot(None),
        models_security.IdempotencyKey.expires_at < now,
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Purge expired idempotency keys.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="count the expired rows without deleting them",
    )
    args = parser.parse_args(argv)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db = SessionLocal()
    try:
        if args.dry_run:
            print(
                f"{_expired_query(db, now).count()} expired idempotency keys "
                "(dry run, nothing deleted)"
            )
            return 0
        removed = purge_expired(db, now=now)
        db.commit()
    except Exception as exc:  # noqa: BLE001 - the CLI must report and exit non-zero
        db.rollback()
        print(f"purge failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    finally:
        db.close()

    print(f"deleted {removed} expired idempotency keys")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
