"""Provision the signing keys the backend needs into Vault.

Run with `python -m docker.seed_vault`. Idempotent: an existing secret is left
untouched, so re-running never rotates a key whose public counterpart is already
registered on-chain.

What it provisions:

  platform/deploy             pays the wasm upload and contract creation fees.
                              Generated: nothing on-chain references it.
  platform/compliance-admin   trusted-issuer key of the global Compliant-ID
                              registry. Copied from
                              STELLAR_COMPLIANCE_ADMIN_SECRET_KEY when set,
                              because the live registry already trusts that
                              address and a generated one would not be accepted
                              as an issuer. On the hardened registry in this
                              repository issuer authority is separate from
                              committee membership; the earlier testnet registry
                              has a single admin.
  invests/{id}/signer         Ed25519 key that signs user_mint messages. Copied
                              from the legacy `invest.sign_secret` column when it
                              still holds a value, because the contract already
                              stores its public key as SignerKey.
  invests/{id}/relayer        source account for custodial mints. Generated:
                              nothing ever wrote the legacy `pooled_wallet_key`.

The legacy columns are read with raw SQL, and only if they still exist, so this
script works both before and after they are dropped.

The relayer account pays the transaction fee of every custodial mint, so it
needs XLM. This script does NOT fund it: it prints the address instead.
"""

import os
import sys

from sqlalchemy import text
from stellar_sdk import Keypair as StellarKeypair

from api.v1.database import SessionLocal
from api.v1.models import models_invest
from vault.vault_client import SecretBackendError, SecretNotFoundError, get_vault_client


def _column_exists(db, table: str, column: str) -> bool:
    rows = db.execute(
        text(
            "select 1 from information_schema.columns "
            "where table_schema = database() and table_name = :t and column_name = :c"
        ),
        {"t": table, "c": column},
    ).fetchall()
    return bool(rows)


def _legacy_value(db, table: str, column: str, invest_id: int):
    """Read a plaintext column that may or may not still exist."""
    if not _column_exists(db, table, column):
        return None
    row = db.execute(
        text(f"select {column} from {table} where id = :i"), {"i": invest_id}
    ).fetchone()
    return row[0] if row else None


def _provision(label: str, getter, setter, value: str) -> None:
    """Store a secret unless it already exists."""
    try:
        getter()
        print(f"{label}: already provisioned, leaving it untouched")
        return
    except SecretNotFoundError:
        pass
    except SecretBackendError as exc:
        print(f"{label}: Vault error: {exc}", file=sys.stderr)
        raise

    setter(value)
    print(f"{label}: stored")


def main() -> int:
    client = get_vault_client()

    # ─── Platform keys ────────────────────────────────────────────────────────
    _provision(
        "platform/deploy",
        client.get_platform_deploy,
        client.store_platform_deploy,
        StellarKeypair.random().secret,
    )

    compliance_key = os.environ.get("STELLAR_COMPLIANCE_ADMIN_SECRET_KEY", "").strip()
    if compliance_key:
        _provision(
            "platform/compliance-admin",
            client.get_platform_compliance_admin,
            client.store_platform_compliance_admin,
            compliance_key,
        )
    else:
        print(
            "platform/compliance-admin: skipped (STELLAR_COMPLIANCE_ADMIN_SECRET_KEY "
            "is not set, so there is no on-chain admin to preserve)"
        )

    # ─── Invest keys ──────────────────────────────────────────────────────────
    db = SessionLocal()
    try:
        invests = db.query(models_invest.Invest).order_by(models_invest.Invest.id).all()
        if not invests:
            print("no invests found; nothing to provision per invest")
            return 0

        for invest in invests:
            label = f"invest {invest.id} ({invest.slug})"

            # The signer key must match the contract's stored SignerKey, so the
            # legacy plaintext column is the authority while it still exists.
            # Generating a new one would silently break signed mints.
            legacy_signer = _legacy_value(db, "invest", "sign_secret", invest.id)
            if legacy_signer:
                _provision(
                    f"{label} signer",
                    lambda i=invest.id: client.get_invest_signer(i),
                    lambda v, i=invest.id: client.store_invest_signer(i, v),
                    legacy_signer,
                )
            else:
                _provision(
                    f"{label} signer",
                    lambda i=invest.id: client.get_invest_signer(i),
                    lambda v, i=invest.id: client.store_invest_signer(i, v),
                    StellarKeypair.random().secret,
                )

            # The relayer has no legacy column to preserve: nobody ever wrote
            # one, which is why the custodial path used to fail with
            # Address('None'). Generate it (adopting a legacy plaintext value if
            # one is still there) and print the address to fund. The write is
            # compare-and-swap, the same one the API uses, so a seed running
            # alongside a live API cannot create a second treasury.
            legacy_relayer = _legacy_value(db, "invest", "pooled_wallet_key", invest.id)
            _secret, created = client.ensure_invest_relayer(
                invest.id,
                lambda v=legacy_relayer: v or StellarKeypair.random().secret,
            )
            status = "stored" if created else "already provisioned, leaving it untouched"
            print(f"{label} relayer: {status}")

            relayer_secret = client.get_invest_relayer(invest.id)
            relayer_address = StellarKeypair.from_secret(relayer_secret).public_key
            print(f"  -> relayer address {relayer_address} (must hold XLM to pay mint fees)")
    finally:
        db.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
