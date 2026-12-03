"""Canonical order/receipt confirmation.

A transaction hash submitted by a client is not evidence: it must be decoded
into the mint invocation it actually performed and compared, field by field,
with the stored order. Only a match credits the purchase.

The database is the idempotency boundary. `UNIQUE(order_id)` keeps one receipt
per order, `UNIQUE(network, tx_hash)` keeps one order per transaction, and the
`processing -> paid` conditional update lets exactly one worker apply the
credit. A short lease lets an interrupted confirmation resume without letting
polling duplicate work.
"""

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette import status
from stellar_sdk.soroban_rpc import GetTransactionStatus

from api.v1 import const
from api.v1.models import models_security, models_user
from api.v1.services import quota
from api.v1.services.orders import (
    CONFIRMED,
    CRYPTO_KIND,
    FAILED,
    FIAT_KIND,
    SUBMITTED,
    get_order,
)
from blockchain.stellar.mint_evidence import (
    FUNCTION_USER_MINT,
    FUNCTION_USER_MINT_WITH_TOKEN,
    EvidenceError,
    MintInvocation,
    parse_invocation,
)
from blockchain.stellar.network import current_network_name
from blockchain.stellar.stellar_utils import (
    TransactionLookupError,
    fetch_transaction_response,
    resolve_payment_token_address,
)

CONFIRM_TIMEOUT_SECONDS = 5.0
# A claim older than this can be resumed: the worker died, or the RPC hung past
# the per-attempt timeout. It is a lease, not a permanent lock.
PROCESSING_LEASE_SECONDS = 120

_TX_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class ReceiptMismatch(Exception):
    """The on-chain invocation does not match the stored order."""

    def __init__(self, field: str):
        self.field = field
        super().__init__(f"receipt mismatch: {field}")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def normalize_tx_hash(value) -> str:
    """Validate a transaction hash synchronously; malformed values are a 422."""
    text = str(value or "").strip().lower()
    if not _TX_HASH_RE.match(text):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="server.Invalid transaction hash",
        )
    return text


def expected_function(order) -> str:
    if order.kind == CRYPTO_KIND:
        return FUNCTION_USER_MINT_WITH_TOKEN
    if order.kind == FIAT_KIND:
        return FUNCTION_USER_MINT
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="server.Order kind has no signed mint",
    )


def _expected_caller(order) -> str:
    # Crypto is self-service: the payer's wallet signs and is credited. Fiat is
    # custodial: the investment relayer is the caller, recorded as the order's
    # treasury address when the order was created.
    if order.kind == CRYPTO_KIND:
        return str(order.wallet_address or "")
    return str(order.treasury_address or "")


def consumed_quote_ids(db: Session, order_id: str) -> set:
    """Quote ids actually signed for this order.

    A quote that was never consumed cannot have produced a valid signature, so
    requiring `consumed_at` binds the on-chain invocation to a backend-issued
    authorization for this order.
    """
    rows = (
        db.query(models_security.MintQuote.quote_id)
        .filter(models_security.MintQuote.order_id == str(order_id))
        .filter(models_security.MintQuote.consumed_at.isnot(None))
        .all()
    )
    return {row[0] for row in rows}


def verify_invocation(
    order,
    evidence: MintInvocation,
    *,
    network: str,
    quote_ids: set,
) -> None:
    """Compare every canonical field of the invocation with the order.

    Raises `ReceiptMismatch` naming the field (never its value) on the first
    difference. This is the only place a submitted transaction becomes trust.
    """
    if evidence.network != network or str(order.network) != network:
        raise ReceiptMismatch("network")
    if evidence.contract != str(order.contract_address):
        raise ReceiptMismatch("contract")
    if evidence.function != expected_function(order):
        raise ReceiptMismatch("function")
    if evidence.caller != _expected_caller(order):
        raise ReceiptMismatch("caller")
    if int(evidence.amount) != int(order.amount):
        raise ReceiptMismatch("amount")
    if int(evidence.total_payment) != int(order.total_payment):
        raise ReceiptMismatch("total_payment")
    if evidence.quote_id not in quote_ids:
        raise ReceiptMismatch("quote_id")

    if order.kind == CRYPTO_KIND:
        expected_token = resolve_payment_token_address(order.payment_token)
        if evidence.payment_token != expected_token:
            raise ReceiptMismatch("payment_token")
        if evidence.treasury != str(order.treasury_address):
            raise ReceiptMismatch("treasury")
    else:
        if evidence.payment_token is not None or evidence.treasury is not None:
            raise ReceiptMismatch("payment_fields")


def _receipt_for(db: Session, order_id: str):
    return (
        db.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == str(order_id))
        .first()
    )


def _state(order, receipt) -> dict:
    return {
        "order_id": order.id,
        "status": order.status,
        "receipt_status": receipt.status if receipt else None,
        "tx_hash": receipt.tx_hash if receipt else None,
        "credited": bool(receipt and receipt.status == "paid"),
        "failure_reason": receipt.failure_reason if receipt else None,
    }


def prepare_receipt(db: Session, order, tx_hash: str):
    """Create or repoint the single receipt row for an order.

    A paid receipt is never repointed. The `(network, tx_hash)` unique
    constraint is what stops one transaction from being claimed by two orders.
    """
    receipt = _receipt_for(db, order.id)
    token_address = (
        resolve_payment_token_address(order.payment_token)
        if order.kind == CRYPTO_KIND
        else str(order.payment_token)
    )

    if receipt is None:
        receipt = models_security.PaymentReceipt(
            order_id=str(order.id),
            network=str(order.network),
            tx_hash=tx_hash,
            contract_address=str(order.contract_address),
            function_name=expected_function(order),
            caller_address=_expected_caller(order),
            amount=int(order.amount),
            total_payment=int(order.total_payment),
            payment_token=token_address,
            treasury_address=str(order.treasury_address),
            status="pending",
        )
        db.add(receipt)
    elif receipt.status == "paid":
        return receipt
    elif receipt.tx_hash != tx_hash:
        receipt.tx_hash = tx_hash
        receipt.status = "pending"
        receipt.failure_reason = None

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Transaction hash is already recorded for another order",
        ) from exc

    db.refresh(receipt)
    return receipt


def claim_receipt(db: Session, receipt, now: Optional[datetime] = None) -> bool:
    """Take the single-flight claim for processing this receipt."""
    current = now or _utcnow()
    lease_cutoff = current - timedelta(seconds=PROCESSING_LEASE_SECONDS)

    updated = (
        db.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.id == receipt.id)
        .filter(
            or_(
                models_security.PaymentReceipt.status.in_(("pending", "failed")),
                and_(
                    models_security.PaymentReceipt.status == "processing",
                    models_security.PaymentReceipt.date_modified < lease_cutoff,
                ),
            )
        )
        .update(
            {
                "status": "processing",
                "failure_reason": None,
                "date_modified": current,
            },
            synchronize_session=False,
        )
    )
    if updated != 1:
        db.rollback()
        db.refresh(receipt)
        return False

    db.commit()
    db.refresh(receipt)
    return True


def _set_receipt(db: Session, receipt, *, status: str, reason: Optional[str] = None):
    receipt.status = status
    receipt.failure_reason = reason
    receipt.date_modified = _utcnow()
    db.commit()
    db.refresh(receipt)


def _reject(db: Session, order, receipt, field: str):
    logging.warning(
        "Receipt verification rejected order %s (tx %s): %s",
        order.id,
        receipt.tx_hash,
        field,
    )
    _set_receipt(
        db, receipt, status="failed", reason=f"receipt mismatch: {field}"[:500]
    )
    return _state(order, receipt)


def _credit(db: Session, order, receipt, evidence: MintInvocation):
    """Apply the credit exactly once, in one transaction."""
    now = _utcnow()
    updated = (
        db.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.id == receipt.id)
        .filter(models_security.PaymentReceipt.status == "processing")
        .update(
            {
                "status": "paid",
                "confirmed_at": now,
                "date_modified": now,
                "failure_reason": None,
            },
            synchronize_session=False,
        )
    )
    if updated != 1:
        # Another worker already credited this receipt.
        db.rollback()
        db.refresh(receipt)
        return _state(order, receipt)

    credit = models_user.UsersInvest(
        user_id=int(order.user_id),
        invest_id=int(order.invest_id),
        num_tokens=int(order.amount),
        currency="XLM",
        price_token=int(order.unit_price),
        value=int(order.total_payment),
        fees=0,
        type=const.USERS_INVEST_TYPE_BUY,
        buy_subtype=const.BUY_SUBTYPE_PAYMENT_CRYPTO,
        phase=order.phase,
        tx=receipt.tx_hash,
    )
    order.status = CONFIRMED
    db.add(credit)

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        logging.error(
            "Could not commit credit for order %s (tx %s): %s",
            order.id,
            receipt.tx_hash,
            exc,
        )
        db.refresh(receipt)
        return _state(order, receipt)

    logging.info(
        "Order %s confirmed from tx %s (%s tokens)",
        order.id,
        receipt.tx_hash,
        order.amount,
    )
    return _state(order, receipt)


def process_confirmation(
    db: Session, *, order_id: str, tx_hash: Optional[str] = None
) -> dict:
    """Fetch, verify and apply one confirmation attempt."""
    order = get_order(db, order_id)

    if order.kind != CRYPTO_KIND:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Only crypto orders are confirmed from a submitted hash",
        )
    if order.status == CONFIRMED or order.status == FAILED:
        return _state(order, _receipt_for(db, order.id))
    if order.status != SUBMITTED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order has not been submitted for confirmation",
        )

    receipt = _receipt_for(db, order.id)
    if tx_hash is None:
        if not receipt:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="server.No transaction hash recorded for this order",
            )
        tx_hash = receipt.tx_hash

    receipt = prepare_receipt(db, order, tx_hash)

    if not claim_receipt(db, receipt):
        db.refresh(order)
        return _state(order, receipt)

    try:
        tx = fetch_transaction_response(
            tx_hash, timeout_seconds=CONFIRM_TIMEOUT_SECONDS
        )
    except TransactionLookupError:
        # Could not check is not "not paid": keep the order submitted and let a
        # later poll or reconciliation retry.
        _set_receipt(db, receipt, status="pending", reason="rpc unavailable")
        return _state(order, receipt)

    if tx.status == GetTransactionStatus.NOT_FOUND:
        _set_receipt(db, receipt, status="pending")
        return _state(order, receipt)

    envelope_xdr = getattr(tx, "envelope_xdr", None)
    if not envelope_xdr:
        # A transaction status without an envelope cannot be attributed to this
        # order, so it proves nothing.
        _set_receipt(db, receipt, status="pending", reason="transaction envelope unavailable")
        return _state(order, receipt)

    try:
        evidence = parse_invocation(envelope_xdr, current_network_name())
    except EvidenceError as exc:
        _set_receipt(
            db, receipt, status="failed", reason=f"unparsable transaction: {exc}"[:500]
        )
        return _state(order, receipt)

    quote_ids = consumed_quote_ids(db, order.id)

    if tx.status == GetTransactionStatus.FAILED:
        try:
            verify_invocation(
                order, evidence, network=current_network_name(), quote_ids=quote_ids
            )
        except ReceiptMismatch as exc:
            return _reject(db, order, receipt, exc.field)

        order.status = FAILED
        quota.release(db, order.invest_id, order.phase, int(order.amount))
        _set_receipt(db, receipt, status="failed", reason="on-chain transaction failed")
        db.commit()
        db.refresh(order)
        return _state(order, receipt)

    if tx.status != GetTransactionStatus.SUCCESS:
        _set_receipt(db, receipt, status="pending", reason="transaction status unknown")
        return _state(order, receipt)

    try:
        verify_invocation(
            order, evidence, network=current_network_name(), quote_ids=quote_ids
        )
    except ReceiptMismatch as exc:
        return _reject(db, order, receipt, exc.field)

    return _credit(db, order, receipt, evidence)


def reconcile_by_hash(db: Session, tx_hash) -> Optional[dict]:
    """Resume confirmation for a hash the backend already recorded.

    Returns `None` when there is no backend receipt for the hash: a chain
    success alone never confirms an order.
    """
    normalized = normalize_tx_hash(tx_hash)
    receipt = (
        db.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.network == current_network_name())
        .filter(models_security.PaymentReceipt.tx_hash == normalized)
        .first()
    )
    if not receipt:
        return None
    return process_confirmation(
        db, order_id=receipt.order_id, tx_hash=normalized
    )
