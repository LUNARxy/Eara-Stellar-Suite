"""Maintenance: report investor-wallet issuer grants and reissue records.

Investor wallets must never be trusted issuers. This job finds trusted issuers
that belong to investors and reports them as requiring a governed removal: the
trusted set is changed only through the timelocked M-of-N
`propose_issuer_change` / `approve_issuer_change` / `execute_issuer_change`
flow, so this process never revokes a grant on its own.

It still reissues each affected investor's compliance record with the platform
issuer, when the record is not already attributed to it. `dry_run` only reads
and reports. Reissuing needs the platform issuer to be trusted; when it is not,
the job fails closed instead of writing a record that cannot be verified.
"""

import logging
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from api.v1.models import models_user
from api.v1.services.compliance import platform_issuer_public_key
from blockchain.stellar.stellar_utils import (
    get_compliance_record,
    get_trusted_issuers,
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
    db: Session,
    *,
    contract_id: str,
    platform_public_key: str,
    issuers: Optional[List[str]] = None,
) -> List[str]:
    if issuers is None:
        issuers = get_trusted_issuers(platform_public_key, contract_id)
    wallets = investor_wallets(db)
    return [
        issuer
        for issuer in issuers
        if issuer != platform_public_key and issuer in wallets
    ]


def run(db: Session, *, dry_run: bool = False) -> Dict:
    """Report issuer grants and reissue records. Raises on an unreadable registry."""
    if not COMPLIANT_ID_CONTRACT_ID:
        raise RuntimeError("CompliantId contract is not configured")

    secret = _compliance_secret()
    platform_public = platform_issuer_public_key(secret)
    issuers = get_trusted_issuers(platform_public, COMPLIANT_ID_CONTRACT_ID)
    platform_trusted = platform_public in issuers
    targets = find_investor_issuers(
        db,
        contract_id=COMPLIANT_ID_CONTRACT_ID,
        platform_public_key=platform_public,
        issuers=issuers,
    )

    if not dry_run and not platform_trusted:
        raise RuntimeError(
            "platform compliance issuer is not trusted on the registry; add it "
            "through the M-of-N issuer governance before reissuing records"
        )

    actions = []
    for wallet in targets:
        record = get_compliance_record(
            platform_public, COMPLIANT_ID_CONTRACT_ID, wallet
        )
        already_platform = bool(
            record is not None and record.get("issuer") == platform_public
        )
        action = {
            "wallet": wallet,
            "had_record": record is not None,
            "already_platform_issuer": already_platform,
            "requires_governance_proposal": True,
            "proposed_action": "remove",
            "reissued": False,
        }
        if not dry_run and record is not None and not already_platform:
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
                "Reissued record for %s with the platform issuer; removing its "
                "issuer grant requires an M-of-N proposal",
                wallet,
            )
        actions.append(action)

    return {
        "dry_run": dry_run,
        "platform_issuer_trusted": platform_trusted,
        "investor_issuers": len(actions),
        "requires_governance": len(actions),
        "actions": actions,
    }
