"""Run the deployment reconciliation job once.

Compares the contract id and WASM hash recorded in `invest` with what the
network has, promotes a deployment that finished on-chain but never recorded
its result, and marks a diverging one `failed`. It never deploys.

    cd apitokenStellar
    uv run python -m process.reconcile_deployments

Exit status:
    0  every deployment reconciled, deployed or still in progress
    2  at least one mismatch or interrupted deployment was reported
    1  the run itself failed
"""

import json
import sys

from api.v1.database import SessionLocal
from api.v1.services.deployment import (
    STATUS_DEPLOYED,
    STATUS_IN_PROGRESS,
    STATUS_RECONCILED,
    reconcile_deployments,
)

_OK = {STATUS_DEPLOYED, STATUS_RECONCILED, STATUS_IN_PROGRESS}


def main() -> int:
    db = SessionLocal()
    try:
        reports = reconcile_deployments(db)
    except Exception as exc:  # noqa: BLE001 - the CLI must report and exit non-zero
        db.rollback()
        print(f"deployment reconciliation failed: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()

    if not reports:
        print("no deployments to reconcile")
        return 0

    print(json.dumps(reports, indent=2, default=str))
    return 0 if all(report["status"] in _OK for report in reports) else 2


if __name__ == "__main__":
    raise SystemExit(main())
