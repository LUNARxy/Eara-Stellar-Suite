"""Report investor-wallet issuer grants and reissue their compliance records.

    cd apitokenStellar
    uv run python -m process.compliance_issuer_grants --dry-run
    uv run python -m process.compliance_issuer_grants

`--dry-run` reads the registry and prints the plan without writing. The job
never revokes a grant: an investor issuer is reported as requiring an M-of-N
issuer-change proposal, while records already attributed to another issuer are
reissued with the platform issuer. Re-running is safe: a record already
attributed to the platform issuer is not rewritten.

Exit status: 0 on success, 1 when the registry or Vault could not be read.
"""

import argparse
import json
import sys

from api.v1.database import SessionLocal
from api.v1.services.compliance_maintenance import run


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report the required issuer proposals without writing to the chain",
    )
    args = parser.parse_args(argv)

    db = SessionLocal()
    try:
        result = run(db, dry_run=args.dry_run)
    except Exception as exc:  # noqa: BLE001 - CLI reports and exits non-zero
        print(f"compliance issuer cleanup failed: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()

    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
