"""Run the custodial reconciliation job once.

The repository has no scheduler, so this is a command, not a daemon: run it
from the API host on whatever cadence operations chooses (cron, a platform job,
or manually before enabling fiat issuance).

    cd apitokenStellar
    uv run python -m process.reconcile_custody

Exit status:
    0  every investment reconciled `ok` (or there was nothing to reconcile)
    2  at least one investment is over-allocated, inconsistent or unavailable
    1  the run itself failed and no report was committed

The verdict is stored in the `reconciliation_report` table; the latest row per
investment gates new custodial positions.
"""

import sys

from api.v1.database import SessionLocal
from api.v1.services.custody_reconciliation import STATUS_OK, reconcile_all


def main() -> int:
    db = SessionLocal()
    try:
        reports = reconcile_all(db)
        db.commit()
    except Exception as exc:  # noqa: BLE001 - the CLI must report and exit non-zero
        db.rollback()
        print(f"reconciliation failed: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()

    if not reports:
        print("no custodial positions to reconcile")
        return 0

    for report in reports:
        print(
            "invest={invest} status={status} available={available} "
            "balance={balance} orphaned={orphaned} checked_at={checked}".format(
                invest=report.invest_id,
                status=report.status,
                available=report.available_total,
                balance=report.treasury_balance,
                orphaned=report.orphaned_positions,
                checked=report.checked_at.isoformat(),
            )
        )

    print("reports stored in table: reconciliation_report")
    return 0 if all(report.status == STATUS_OK for report in reports) else 2


if __name__ == "__main__":
    raise SystemExit(main())
