"""Maintenance: revoke investor-wallet issuer grants and reissue records.

Investor wallets must never be trusted issuers. This job finds trusted issuers
that belong to investors, removes the grant and re-writes their compliance
record with the platform issuer. It is idempotent: a second run sees no
investor issuer left. `dry_run` only reads and reports.
"""

import logging
from typing import Dict, List

from sqlalchemy.orm import Session

from api.v1.models import models_user
from api.v1.services.compliance import platform_issuer_public_key
from blockchain.stellar.stellar_utils import (
    get_compliance_record,
    get_trusted_issuers,
    remove_trusted_issuer,
    set_compliance,
)
from config import COMPLIANT_ID_CONTRACT_ID
from vault.vault_client import SecretBackendError, SecretNotFoundError, get_vault_client


def _compliance_secret() -> str:
    try:
        return str(get_vault_client().get_platform_compliance_admin())
    except SecretNotFoundError as exc:
        raise RuntimeError("platform compliance issuer is not provisioned") from exc
    except SecretBackendError as exc:
        raise RuntimeError("Vault is unreachable") from exc


def investor_wallets(db: Session) -> set:
    rows = (
        db.query(models_user.User.wallet_address)
        .filter(models_user.User.wallet_address.isnot(None))
        .all()
    )
    return {str(row[0]).strip() for row in rows if row[0]}


def find_investor_issuers(
    db: Session, *, contract_id: str, platform_public_key: str
) -> List[str]:
    issuers = get_trusted_issuers(platform_public_key, contract_id)
    wallets = investor_wallets(db)
    return [
        issuer
        for issuer in issuers
        if issuer != platform_public_key and issuer in wallets
    ]


def run(db: Session, *, dry_run: bool = False) -> Dict:
    """Execute (or plan) the grant cleanup. Raises on an unreadable registry."""
    if not COMPLIANT_ID_CONTRACT_ID:
        raise RuntimeError("CompliantId contract is not configured")

    secret = _compliance_secret()
    platform_public = platform_issuer_public_key(secret)
    targets = find_investor_issuers(
        db, contract_id=COMPLIANT_ID_CONTRACT_ID, platform_public_key=platform_public
    )

    actions = []
    for wallet in targets:
        record = get_compliance_record(
            platform_public, COMPLIANT_ID_CONTRACT_ID, wallet
        )
        action = {
            "wallet": wallet,
            "had_record": record is not None,
            "revoked": False,
            "reissued": False,
        }
        if not dry_run:
            remove_trusted_issuer(secret, COMPLIANT_ID_CONTRACT_ID, wallet)
            action["revoked"] = True
            if record:
                set_compliance(
                    issuer_secret_key=secret,
                    contract_id=COMPLIANT_ID_CONTRACT_ID,
                    user_public_key=wallet,
                    status=record["status"],
                    level=record["level"],
                    expires_at=record["expires_at"],
                    country_code=record["country_code"],
                )
                action["reissued"] = True
            logging.info(
                "Revoked investor issuer grant for %s (record reissued=%s)",
                wallet,
                action["reissued"],
            )
        actions.append(action)

    return {
        "dry_run": dry_run,
        "investor_issuers": len(actions),
        "actions": actions,
    }
