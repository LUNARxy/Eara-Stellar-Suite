"""Signed wallet binding and rebinding.

Binding proves control of the wallet with a single-use challenge signed by that
wallet's Ed25519 key. The canonical payload is

    domain|user_id|wallet|nonce|issued_at|expires_at

with Unix-second timestamps. The backend issues the nonce, checks it is unused
and unexpired, verifies the signature, then rebinds in one transaction: the
previous binding moves to history, KYC resets, `token_version` increases and
active sessions are revoked.
"""

import calendar
import secrets
from datetime import datetime, timedelta, timezone
from typing import Dict

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette import status
from stellar_sdk import Keypair, StrKey

from api.v1.models import models_security
from blockchain.stellar.network import UnknownNetworkError, current_network_name

WALLET_BINDING_DOMAIN = "eara-stellar"
CHALLENGE_TTL_SECONDS = 300
MAX_SIGNATURE_HEX = 128


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _timestamp(value: datetime) -> int:
    return calendar.timegm(value.utctimetuple())


def _validate_wallet(wallet: str) -> str:
    value = str(wallet or "").strip()
    try:
        StrKey.decode_ed25519_public_key(value)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="server.Invalid wallet address",
        ) from exc
    return value


def canonical_message(
    domain: str, user_id: int, wallet: str, nonce: str, issued_at: int, expires_at: int
) -> bytes:
    return "|".join(
        [domain, str(int(user_id)), wallet, nonce, str(int(issued_at)), str(int(expires_at))]
    ).encode("utf-8")


def create_challenge(db: Session, *, user, wallet: str) -> Dict:
    wallet = _validate_wallet(wallet)
    other = (
        db.query(models_security.WalletBinding)
        .filter(models_security.WalletBinding.wallet_address == wallet)
        .filter(models_security.WalletBinding.user_id != int(user.id))
        .first()
    )
    if other:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Wallet is already bound to another account",
        )

    # The signed payload carries whole seconds but MySQL `DATETIME` (precision
    # 0) rounds half away from zero on write. A challenge issued at .5s or
    # later would therefore persist `floor(now) + 1` while the client signs
    # `floor(now)`, and the binding would answer 409 for the rest of that
    # window. Canonicalise once, store exactly those seconds, and read the
    # timestamps back from the row so the payload is literally what is stored.
    now = _utcnow().replace(microsecond=0)
    expires = now + timedelta(seconds=CHALLENGE_TTL_SECONDS)
    nonce = secrets.token_hex(32)
    challenge = models_security.WalletBindingChallenge(
        user_id=int(user.id),
        wallet=wallet,
        domain=WALLET_BINDING_DOMAIN,
        nonce=nonce,
        issued_at=now,
        expires_at=expires,
        date_created=now,
    )
    db.add(challenge)
    db.commit()
    db.refresh(challenge)

    issued_ts = _timestamp(challenge.issued_at)
    expires_ts = _timestamp(challenge.expires_at)
    return {
        "domain": WALLET_BINDING_DOMAIN,
        "user_id": int(user.id),
        "wallet": wallet,
        "nonce": nonce,
        "issued_at": issued_ts,
        "expires_at": expires_ts,
        "message": canonical_message(
            WALLET_BINDING_DOMAIN, user.id, wallet, nonce, issued_ts, expires_ts
        ).decode("utf-8"),
    }


def _claim_challenge(db: Session, challenge, now: datetime) -> None:
    updated = (
        db.query(models_security.WalletBindingChallenge)
        .filter(
            models_security.WalletBindingChallenge.id == challenge.id,
            models_security.WalletBindingChallenge.consumed_at.is_(None),
            models_security.WalletBindingChallenge.expires_at > now,
        )
        .update({"consumed_at": now}, synchronize_session=False)
    )
    if updated != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Challenge was already used or has expired",
        )


def bind_wallet(
    db: Session,
    *,
    user,
    wallet: str,
    nonce: str,
    issued_at: int,
    expires_at: int,
    signature: str,
) -> Dict:
    wallet = _validate_wallet(wallet)
    signature_hex = str(signature or "").strip().lower()
    if len(signature_hex) != MAX_SIGNATURE_HEX:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="server.Invalid signature",
        )
    try:
        signature_bytes = bytes.fromhex(signature_hex)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="server.Invalid signature",
        ) from exc

    challenge = (
        db.query(models_security.WalletBindingChallenge)
        .filter(models_security.WalletBindingChallenge.nonce == str(nonce or ""))
        .first()
    )
    if not challenge:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.Challenge not found",
        )
    if (
        int(challenge.user_id) != int(user.id)
        or challenge.wallet != wallet
        or challenge.domain != WALLET_BINDING_DOMAIN
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Challenge does not match this binding",
        )

    stored_issued = _timestamp(challenge.issued_at)
    stored_expires = _timestamp(challenge.expires_at)
    if int(issued_at) != stored_issued or int(expires_at) != stored_expires:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Challenge does not match this binding",
        )

    now = _utcnow()
    if challenge.consumed_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Challenge was already used",
        )
    if challenge.expires_at <= now:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Challenge has expired",
        )

    message = canonical_message(
        WALLET_BINDING_DOMAIN,
        user.id,
        wallet,
        challenge.nonce,
        stored_issued,
        stored_expires,
    )
    try:
        Keypair.from_public_key(wallet).verify(message, signature_bytes)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="server.Signature does not prove control of this wallet",
        ) from exc

    other = (
        db.query(models_security.WalletBinding)
        .filter(models_security.WalletBinding.wallet_address == wallet)
        .filter(models_security.WalletBinding.user_id != int(user.id))
        .first()
    )
    if other:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Wallet is already bound to another account",
        )

    try:
        network = current_network_name()
    except UnknownNetworkError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Stellar network is not configured",
        ) from exc

    _claim_challenge(db, challenge, now)

    current = (
        db.query(models_security.WalletBinding)
        .filter(models_security.WalletBinding.user_id == int(user.id))
        .first()
    )
    rebound = False
    if current and current.wallet_address == wallet:
        # Same wallet: consume the challenge, change nothing else.
        db.commit()
        return {
            "wallet": wallet,
            "rebound": False,
            "kyc_valid": int(user.kyc_valid or 0),
            "token_version": int(user.token_version or 0),
        }

    if current:
        db.add(
            models_security.WalletBindingHistory(
                user_id=int(user.id),
                wallet_address=current.wallet_address,
                network=current.network,
                acting_user_id=int(user.id),
                bound_at=current.bound_at,
                revoked_at=now,
                reason="wallet_rebind",
            )
        )
        current.wallet_address = wallet
        current.bound_at = now
        rebound = True
    else:
        db.add(
            models_security.WalletBinding(
                user_id=int(user.id),
                wallet_address=wallet,
                network=network,
                bound_at=now,
            )
        )

    user.wallet_address = wallet
    user.kyc_valid = 0
    user.token_version = int(user.token_version or 0) + 1
    db.query(models_security.UserSession).filter(
        models_security.UserSession.user_id == int(user.id),
        models_security.UserSession.is_revoked.is_(False),
    ).update(
        {"is_revoked": True, "revoked_reason": "wallet_rebind"},
        synchronize_session=False,
    )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Wallet is already bound to another account",
        ) from exc

    db.refresh(user)
    return {
        "wallet": wallet,
        "rebound": rebound,
        "kyc_valid": int(user.kyc_valid or 0),
        "token_version": int(user.token_version or 0),
    }
