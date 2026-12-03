"""KYC approval writes compliance as the dedicated platform issuer.

Issuer authority is not KYC state: approving an investor never makes their
wallet a trusted issuer. The backend signs `set_compliance` with the platform
compliance key from Vault (`eara/platform/compliance-admin`), and that key is
the single issuer every record is attributable to.
"""

import logging
import time
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session
from starlette import status
from stellar_sdk import Keypair

from api.v1.models import models_user
from blockchain.stellar.stellar_utils import (
    check_compliance_with_country,
    get_compliance_record,
    is_trusted_issuer,
    set_compliance,
)
from config import COMPLIANT_ID_CONTRACT_ID
from vault.vault_client import SecretBackendError, SecretNotFoundError, get_vault_client

DEFAULT_COMPLIANCE_LEVEL = 1
COMPLIANCE_VALIDITY_DAYS = 365


def user_country(db: Session, user_id: int) -> Optional[str]:
    """Country used for the compliance record (physical person, then legal)."""
    country = (
        db.query(models_user.UserDataPhysicalPerson.country)
        .filter(models_user.UserDataPhysicalPerson.user_id == int(user_id))
        .scalar()
    )
    if country:
        return str(country).strip().upper()
    country = (
        db.query(models_user.UserDataLegalPerson.company_country)
        .filter(models_user.UserDataLegalPerson.user_id == int(user_id))
        .scalar()
    )
    if country:
        return str(country).strip().upper()
    return None


def _compliance_secret() -> str:
    try:
        return str(get_vault_client().get_platform_compliance_admin())
    except SecretNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Platform compliance issuer is not provisioned in Vault",
        ) from exc
    except SecretBackendError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Vault is unreachable",
        ) from exc


def platform_issuer_public_key(secret: str) -> str:
    return Keypair.from_secret(secret).public_key


def ensure_platform_issuer_trusted(contract_id: str, platform_public_key: str) -> None:
    """Fail closed unless the platform issuer is already trusted.

    The trusted set is governed by the Compliant-ID committee: adding an issuer
    is a timelocked M-of-N proposal (`propose_issuer_change` /
    `approve_issuer_change` / `execute_issuer_change`). The backend holds no
    administrator key and must never grant issuer authority to itself, so a
    missing grant is an operator action, not a write this function performs.
    """
    try:
        trusted = is_trusted_issuer(platform_public_key, contract_id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Compliance registry unavailable",
        ) from exc

    if not trusted:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "server.Platform compliance issuer is not a trusted issuer; "
                "add it through the M-of-N issuer governance "
                "(propose_issuer_change / approve_issuer_change / "
                "execute_issuer_change)"
            ),
        )


def approve_wallet_compliance(db: Session, *, user) -> dict:
    """Write/refresh the compliance record for an approved KYC wallet.

    Raises before returning if the registry cannot be written: a KYC approval
    that is not on-chain is not an approval.
    """
    if not COMPLIANT_ID_CONTRACT_ID:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Stellar CompliantId contract is not configured",
        )
    wallet = str(getattr(user, "wallet_address", "") or "").strip()
    if not wallet:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.User has no bound wallet",
        )
    country = user_country(db, user.id)
    if not country:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.KYC country is required before approval",
        )

    secret = _compliance_secret()
    platform_public = platform_issuer_public_key(secret)
    try:
        ensure_platform_issuer_trusted(COMPLIANT_ID_CONTRACT_ID, platform_public)
        expires_at = int(time.time()) + COMPLIANCE_VALIDITY_DAYS * 86400
        set_compliance(
            issuer_secret_key=secret,
            contract_id=COMPLIANT_ID_CONTRACT_ID,
            user_public_key=wallet,
            status="Verified",
            level=DEFAULT_COMPLIANCE_LEVEL,
            expires_at=expires_at,
            country_code=country[:32],
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Compliance registry write failed",
        ) from exc

    return {
        "issuer": platform_public,
        "wallet": wallet,
        "status": "Verified",
        "level": DEFAULT_COMPLIANCE_LEVEL,
        "expires_at": expires_at,
        "country_code": country[:32],
    }


def assert_wallet_compliance(
    db: Session,
    *,
    user,
    wallet_address: Optional[str] = None,
    expected_country: Optional[str] = None,
    contract_id: Optional[str] = None,
    min_level: int = DEFAULT_COMPLIANCE_LEVEL,
) -> None:
    """The current wallet is the only authority for KYC decisions.

    Calls `check_compliance_with_country` and, when a country is required,
    requires the registry's record to carry that exact country. The DB flag is
    only a cache: a stale `kyc_valid=1` never allows an action.
    """
    registry = contract_id or COMPLIANT_ID_CONTRACT_ID
    if not registry:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Stellar CompliantId contract is not configured",
        )

    current_wallet = str(getattr(user, "wallet_address", "") or "").strip()
    wallet = str(wallet_address or current_wallet).strip()
    if not wallet or wallet != current_wallet:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="server.Wallet is not the account's current wallet",
        )

    try:
        compliant = check_compliance_with_country(wallet, registry, min_level)
        record = None
        if compliant and expected_country:
            record = get_compliance_record(wallet, registry, wallet)
    except Exception as exc:
        logging.error("Compliance lookup failed for wallet %s: %s", wallet, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Compliance registry unavailable",
        ) from exc

    country_ok = True
    if expected_country:
        country_ok = (
            record is not None
            and record["country_code"].strip().upper()
            == str(expected_country).strip().upper()
        )

    if not compliant or not country_ok:
        if int(getattr(user, "kyc_valid", 0) or 0) != 3:
            user.kyc_valid = 3
            db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="server.Wallet is not compliant for this purchase",
        )

    if int(getattr(user, "kyc_valid", 0) or 0) != 1:
        user.kyc_valid = 1
        db.commit()
