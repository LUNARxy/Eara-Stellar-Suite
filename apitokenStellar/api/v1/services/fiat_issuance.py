"""Fiat issuance: sign a custodial `user_mint`, submit it, record the position.

Only an order that an administrator moved to `approved` — which requires a
stored payment proof — reaches this module. Tokens are minted by the investment
relayer (`user_mint` credits its caller) with the v2 tag-1 preimage, so the
backend never touches the administrator-only `mint`.

Three records are written in one transaction after the transaction succeeds:
the `payment_receipt`, the `custodial_position` and the `confirmed` order
status. Before any external call, an `idempotency_key` row serialises issuance
of the same order, so two concurrent approvals cannot both mint.
"""

import hashlib
import json
import logging

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette import status
from stellar_sdk import Keypair, scval

from api.v1.models import models_invest, models_security, models_user
from api.v1.services.orders import (
    APPROVED,
    CONFIRMED,
    FIAT_KIND,
    PENDING_PAYMENT,
    REJECTED,
    claim_approved,
    get_order,
)
from api.v1.services.custody_reconciliation import assert_invest_can_hold
from api.v1.services.quotes import QuoteError, create_quote
from api.v1.services.signed_mint import read_nonce_with_retries, sign_custodial_quote
from blockchain.nft_utils import _require_relayer_funds
from blockchain.stellar.mint_preimage import quote_id_bytes
from blockchain.stellar.stellar_utils import NonceUnavailableError, invoke_and_wait
from vault.vault_client import SecretBackendError, SecretNotFoundError, get_vault_client

ISSUE_COMMAND = "fiat_issue"


def _issue_key(order_id: str) -> str:
    return f"fiat-issue:{order_id}"


def _release_claim(db: Session, key: str) -> None:
    db.rollback()
    db.query(models_security.IdempotencyKey).filter(
        models_security.IdempotencyKey.idempotency_key == key
    ).delete()
    db.commit()


def _claim_issue(
    db: Session, *, order: models_security.InvestOrder, admin_id: int
) -> models_security.IdempotencyKey:
    """Take the single-flight lock for this order's issuance."""
    key = _issue_key(order.id)
    existing = (
        db.query(models_security.IdempotencyKey)
        .filter(models_security.IdempotencyKey.idempotency_key == key)
        .first()
    )
    if existing:
        if existing.response_status == 200:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="server.Order issuance was already executed",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order issuance is already in progress",
        )

    claim = models_security.IdempotencyKey(
        idempotency_key=key,
        user_id=int(order.user_id),
        command=ISSUE_COMMAND,
        request_hash=hashlib.sha256(str(order.id).encode()).hexdigest(),
    )
    db.add(claim)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order issuance is already in progress",
        ) from exc
    return claim


def _relayer_secret(invest_id: int) -> str:
    try:
        return str(get_vault_client().get_invest_relayer(invest_id))
    except SecretNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Invest relayer key not provisioned in Vault",
        ) from exc
    except SecretBackendError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Vault is unreachable",
        ) from exc


def _position_for(db: Session, order_id: str):
    return (
        db.query(models_security.CustodialPosition)
        .filter(models_security.CustodialPosition.order_id == str(order_id))
        .first()
    )


def _receipt_for(db: Session, order_id: str):
    return (
        db.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == str(order_id))
        .first()
    )


def _result(order, position, receipt) -> dict:
    return {
        "order_id": order.id,
        "status": order.status,
        "amount": int(order.amount),
        "total_payment": int(order.total_payment),
        "network": order.network,
        "custodial_position_id": position.id if position else None,
        "tx_hash": receipt.tx_hash if receipt else None,
    }


def approve_and_issue(
    db: Session, *, order_id: str, admin_id: int
) -> dict:
    """Approve a verified fiat order, mint it and confirm it.

    Approval requires a proof file and is a conditional `pending_payment ->
    approved` update. An already-confirmed order returns its recorded result,
    so a retry cannot mint twice.
    """
    order = get_order(db, order_id)
    if order.kind != FIAT_KIND:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Only fiat orders use the custodial issuance flow",
        )
    if order.status == CONFIRMED:
        return _result(order, _position_for(db, order.id), _receipt_for(db, order.id))
    if order.status in (REJECTED,) or order.status not in (PENDING_PAYMENT, APPROVED):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order is not awaiting verification",
        )

    order = claim_approved(db, order_id=order.id, admin_id=admin_id)
    claim = _claim_issue(db, order=order, admin_id=admin_id)

    invest = (
        db.query(models_invest.Invest)
        .filter(models_invest.Invest.id == int(order.invest_id))
        .first()
    )
    investor = (
        db.query(models_user.User)
        .filter(models_user.User.id == int(order.user_id))
        .first()
    )
    if not invest or not investor:
        _release_claim(db, claim.idempotency_key)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order points at a missing user or investment",
        )

    try:
        # Reconciliation gates new custody: an over-allocated, inconsistent or
        # unverifiable treasury blocks issuance before anything is signed.
        assert_invest_can_hold(db, invest.id)
        quote = create_quote(
            db, order=order, wallet_address=order.wallet_address, rounding_residual=0
        )
        relayer_secret = _relayer_secret(invest.id)
        relayer_keypair = Keypair.from_secret(relayer_secret)
        relayer_address = relayer_keypair.public_key
        _require_relayer_funds(relayer_address)
        nonce = read_nonce_with_retries(relayer_address, str(invest.contract_address))
        signed = sign_custodial_quote(
            db,
            quote=quote,
            order=order,
            invest=invest,
            investor=investor,
            relayer_address=relayer_address,
            nonce=nonce,
        )
    except NonceUnavailableError as exc:
        _release_claim(db, claim.idempotency_key)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Error reading the on-chain nonce",
        ) from exc
    except QuoteError as exc:
        _release_claim(db, claim.idempotency_key)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"server.Quote rejected: {exc.code}",
        ) from exc
    except HTTPException:
        # Nothing was submitted: signing, compliance, Vault or the price quote
        # failed, so the issuance lock is safe to release for a retry.
        _release_claim(db, claim.idempotency_key)
        raise

    args = [
        scval.to_address(relayer_address),
        scval.to_int128(int(order.amount)),
        scval.to_int128(int(order.total_payment)),
        scval.to_bytes(quote_id_bytes(quote.quote_id)),
        scval.to_uint64(int(nonce)),
        scval.to_uint64(int(signed["expires_at"])),
        scval.to_bytes(bytes.fromhex(signed["signature"])),
    ]

    try:
        result = invoke_and_wait(
            secret_key=relayer_secret,
            contract_id=str(invest.contract_address),
            function_name="user_mint",
            args=args,
        )
    except Exception as exc:
        # Submission outcome unknown (RPC error or timeout). Keep the claim:
        # retrying could mint a second time if the first transaction landed.
        logging.error("Fiat mint submission failed for order %s: %s", order.id, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Mint submission outcome is unknown; reconcile before retrying",
        ) from exc

    if not result.get("status"):
        # Definitive on-chain failure: no tokens were minted, so a retry with a
        # fresh quote is safe.
        _release_claim(db, claim.idempotency_key)
        logging.error(
            "Fiat mint failed on chain for order %s: %s", order.id, result.get("message")
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="server.Mint transaction failed on chain",
        )

    tx_hash = str(result.get("tx") or result.get("transaction_hash") or "")
    if not tx_hash:
        logging.error("Fiat mint for order %s returned no transaction hash", order.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Mint transaction hash is missing",
        )

    position = models_security.CustodialPosition(
        user_id=int(order.user_id),
        invest_id=int(order.invest_id),
        order_id=str(order.id),
        amount=int(order.amount),
        available_amount=int(order.amount),
        delivered_amount=0,
        status="held",
    )
    receipt = models_security.PaymentReceipt(
        order_id=str(order.id),
        network=str(order.network),
        tx_hash=tx_hash,
        contract_address=str(invest.contract_address),
        function_name="user_mint",
        caller_address=relayer_address,
        amount=int(order.amount),
        total_payment=int(order.total_payment),
        payment_token=str(order.payment_token),
        treasury_address=str(order.treasury_address),
        status="paid",
        confirmed_at=order.verified_at,
    )
    order.status = CONFIRMED

    db.add_all([position, receipt])
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # The mint landed but the records did not commit. Keep the issuance
        # claim so a retry cannot mint again; reconciliation resolves it.
        logging.error(
            "Could not record custodial position for order %s (tx %s): %s",
            order.id,
            tx_hash,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Mint succeeded but its records could not be committed",
        ) from exc

    claim = (
        db.query(models_security.IdempotencyKey)
        .filter(
            models_security.IdempotencyKey.idempotency_key
            == _issue_key(order.id)
        )
        .one()
    )
    claim.response_status = 200
    claim.response_body = json.dumps(
        {
            "order_id": str(order.id),
            "status": order.status,
            "tx_hash": tx_hash,
        }
    )
    db.commit()

    db.refresh(order)
    db.refresh(position)
    return _result(order, position, receipt)
