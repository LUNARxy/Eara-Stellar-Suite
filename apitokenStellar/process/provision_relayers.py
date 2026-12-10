"""Provision the per-invest treasury (relayer) key in Vault.

The API writes this key when it deploys an invest, and again on demand if a
purchase is quoted for an invest whose key is somehow missing. This command is
the operational backfill: for invests created before that behaviour existed, or
after a Vault restore.

    cd apitokenStellar
    uv run python -m process.provision_relayers              # every deployed invest
    uv run python -m process.provision_relayers --invest 13  # one invest, any state
    uv run python -m process.provision_relayers --dry-run    # report only

Idempotent by construction: an existing key is adopted and never rotated, because
the account holds the investment's balance. Only public addresses are printed —
never the secret — so the output is safe to paste into a ticket.

Exit status:
    0  every requested invest has a treasury
    1  Vault or the database failed; that invest was not provisioned
    2  every treasury exists but at least one cannot pay mint fees (unfunded)
"""

import argparse
import sys

from stellar_sdk import Keypair
from stellar_sdk.exceptions import NotFoundError

from api.v1.database import SessionLocal
from api.v1.models import models_invest
from blockchain.nft_utils import MIN_RELAYER_XLM
from blockchain.stellar.stellar_utils import get_spendable_xlm_balance
from vault.vault_client import SecretBackendError, SecretNotFoundError, get_vault_client


def _balance_state(address: str):
    """Spendable XLM, or None when the account is unfunded / Horizon is down.

    A missing account is the clearest "cannot pay a fee", so it reports 0.0
    instead of unknown.
    """
    try:
        return float(get_spendable_xlm_balance(address))
    except NotFoundError:
        return 0.0
    except Exception as exc:  # noqa: BLE001 - Horizon being down must not abort
        print(f"  balance unavailable: {exc}", file=sys.stderr)
        return None


def _targets(db, invest_id):
    query = db.query(models_invest.Invest).order_by(models_invest.Invest.id)
    if invest_id is not None:
        query = query.filter(models_invest.Invest.id == int(invest_id))
    else:
        # Only deployed invests can be bought, so only those need a treasury.
        query = query.filter(models_invest.Invest.contract_address.isnot(None))
    return query.all()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--invest",
        type=int,
        default=None,
        help="provision this invest id only (default: every deployed invest)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would be created without writing to Vault",
    )
    args = parser.parse_args(argv)

    client = get_vault_client()
    db = SessionLocal()
    failed = False
    unfunded = False

    try:
        invests = _targets(db, args.invest)
        if not invests:
            print("no invests to provision")
            return 0

        for invest in invests:
            label = f"invest {invest.id} ({invest.slug})"

            if args.dry_run:
                try:
                    address = client.get_invest_relayer_address(invest.id)
                    print(f"{label}: present at {address}")
                except SecretNotFoundError:
                    print(f"{label}: missing, would create")
                continue

            try:
                secret, created = client.ensure_invest_relayer(
                    invest.id, lambda: Keypair.random().secret
                )
            except (SecretNotFoundError, SecretBackendError) as exc:
                print(f"{label}: Vault error: {exc}", file=sys.stderr)
                failed = True
                continue

            address = Keypair.from_secret(secret).public_key
            print(f"{label}: {'created' if created else 'already present'} at {address}")

            balance = _balance_state(address)
            if balance is None:
                continue
            state = "funded" if balance >= float(MIN_RELAYER_XLM) else "UNFUNDED"
            if state == "UNFUNDED":
                unfunded = True
            print(f"  spendable {balance:.7f} XLM ({state}, needs {MIN_RELAYER_XLM})")
    finally:
        db.close()

    if failed:
        return 1
    return 2 if unfunded else 0


if __name__ == "__main__":
    raise SystemExit(main())
