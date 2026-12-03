"""Deliver custodial tokens from the investment treasury to the investor wallet.

A fiat purchase mints into the investment relayer account, which *is* the
treasury. The `custodial_position` ledger records what the platform holds for
the investor; delivering is a separate LunarXY `transfer` from that treasury to
the wallet the investor has bound **now**, plus an atomic move from
`available_amount` to `delivered_amount`.

Safety rules, in order:

* The order must be `confirmed`, its receipt `paid`, and the position must match
  that order, so a delivery cannot be carved out of a purchase that was never
  settled.
* The investor must have an active wallet binding that still matches the
  account's current wallet.
* The recipient is checked against the on-chain Compliant-ID registry before
  anything is signed; an unreachable registry is a `503`, never a pass.
* The position is flipped `held -> delivering` with a conditional UPDATE before
  submission, so two operators cannot both transfer the same entitlement.
* The debit is a second conditional UPDATE (`available_amount >= amount`) that
  runs in the same transaction as the `custodial_delivery` audit row. A failed or
  unknown on-chain outcome leaves the ledger untouched.
* `available_amount > 0`, `amount > 0` and `amount <= available_amount`.

Unknown submission outcome keeps the position `delivering` on purpose: a retry
could move tokens twice. Reconciliation and an operator resolve it, exactly like
an unknown fiat-mint outcome.
"""

import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import case
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette import status
from stellar_sdk import Keypair, scval

from api.v1.models import models_invest, models_security, models_user
from api.v1.services.compliance import assert_wallet_compliance
from api.v1.services.idempotency import run_idempotent
from api.v1.services.orders import CONFIRMED
from blockchain.nft_utils import _require_relayer_funds
from blockchain.stellar.stellar_utils import invoke_and_wait
from vault.vault_client import SecretBackendError, SecretNotFoundError, get_vault_client

DELIVERY_COMMAND = "custodial_delivery"

HELD = "held"
DELIVERING = "delivering"
DELIVERED = "delivered"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_position(db: Session, position_id: int) -> models_security.CustodialPosition:
    position = (
        db.query(models_security.CustodialPosition)
        .filter(models_security.CustodialPosition.id == int(position_id))
        .first()
    )
    if not position:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.Custodial position not found",
        )
    return position


def _require_positive_amount(amount) -> int:
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="server.Delivery amount must be a positive integer",
        )
    return amount


def _receipt_for(db: Session, order_id: str):
    return (
        db.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == str(order_id))
        .first()
    )


def _binding_for(db: Session, user_id: int):
    return (
        db.query(models_security.WalletBinding)
        .filter(models_security.WalletBinding.user_id == int(user_id))
        .first()
    )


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


def _validate(db: Session, *, position_id: int, amount: int):
    """Load and check the order, receipt, invest, investor and wallet binding."""
    position = get_position(db, position_id)
    order = (
        db.query(models_security.InvestOrder)
        .filter(models_security.InvestOrder.id == str(position.order_id))
        .first()
    )
    if not order or order.status != CONFIRMED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order is not confirmed",
        )

    receipt = _receipt_for(db, order.id)
    if not receipt or receipt.status != "paid":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Payment receipt is not paid",
        )

    if (
        int(order.user_id) != int(position.user_id)
        or int(order.invest_id) != int(position.invest_id)
        or int(order.amount) != int(position.amount)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Custodial position does not match its order",
        )

    investor = (
        db.query(models_user.User)
        .filter(models_user.User.id == int(position.user_id))
        .first()
    )
    if not investor:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order points at a missing investor",
        )

    invest = (
        db.query(models_invest.Invest)
        .filter(models_invest.Invest.id == int(position.invest_id))
        .first()
    )
    if not invest or not str(invest.contract_address or "").strip():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Invest contract not deployed",
        )

    binding = _binding_for(db, investor.id)
    wallet = str(getattr(binding, "wallet_address", "") or "").strip()
    if not binding or not wallet:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Investor has no active wallet binding",
        )
    if wallet != str(investor.wallet_address or "").strip():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Wallet binding does not match the current wallet",
        )

    if position.status == DELIVERING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Delivery is already in progress for this position",
        )
    available = int(position.available_amount or 0)
    if available <= 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Custodial position has no available amount",
        )
    if amount > available:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Delivery amount exceeds the available amount",
        )

    return position, order, invest, investor, wallet


def _claim_delivering(db: Session, position_id: int, amount: int) -> None:
    """Flip `held -> delivering` atomically; only one caller can win."""
    now = _utcnow()
    updated = (
        db.query(models_security.CustodialPosition)
        .filter(
            models_security.CustodialPosition.id == int(position_id),
            models_security.CustodialPosition.status == HELD,
            models_security.CustodialPosition.available_amount >= int(amount),
        )
        .update(
            {"status": DELIVERING, "date_modified": now},
            synchronize_session=False,
        )
    )
    if updated != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Delivery is already in progress for this position",
        )
    db.commit()


def _release_delivering(db: Session, position_id: int) -> None:
    """Return an unsubmitted position to `held`. Never touches the amounts."""
    db.query(models_security.CustodialPosition).filter(
        models_security.CustodialPosition.id == int(position_id),
        models_security.CustodialPosition.status == DELIVERING,
    ).update(
        {"status": HELD, "date_modified": _utcnow()},
        synchronize_session=False,
    )
    db.commit()


def _apply_delivery(
    db: Session,
    *,
    position_id: int,
    order: models_security.InvestOrder,
    invest: models_invest.Invest,
    amount: int,
    tx_hash: str,
    wallet: str,
    treasury: str,
    admin_id: int,
    idempotency_key: Optional[str],
) -> None:
    """Debit the ledger and record the delivery in one transaction."""
    now = _utcnow()
    updated = (
        db.query(models_security.CustodialPosition)
        .filter(
            models_security.CustodialPosition.id == int(position_id),
            models_security.CustodialPosition.status == DELIVERING,
            models_security.CustodialPosition.available_amount >= int(amount),
        )
        .update(
            {
                "available_amount": models_security.CustodialPosition.available_amount
                - int(amount),
                "delivered_amount": models_security.CustodialPosition.delivered_amount
                + int(amount),
                "status": case(
                    (
                        models_security.CustodialPosition.available_amount == int(amount),
                        DELIVERED,
                    ),
                    else_=HELD,
                ),
                "date_modified": now,
            },
            synchronize_session=False,
        )
    )
    if updated != 1:
        db.rollback()
        logging.error(
            "Custodial position %s changed during delivery; ledger not debited",
            position_id,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Custodial position changed during delivery",
        )

    db.add(
        models_security.CustodialDelivery(
            position_id=int(position_id),
            order_id=str(order.id),
            invest_id=int(invest.id),
            user_id=int(order.user_id),
            admin_id=int(admin_id),
            amount=int(amount),
            treasury_address=treasury,
            wallet_address=wallet,
            network=str(order.network),
            tx_hash=tx_hash,
            idempotency_key=str(idempotency_key or "") or None,
            date_created=now,
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        # The transaction hash is already a delivery: the ledger must not credit
        # it twice. Only reachable if the same on-chain transaction is submitted
        # to this path twice, which the per-position lock already prevents.
        db.rollback()
        logging.error(
            "Custodial delivery for position %s reuses tx %s: %s",
            position_id,
            tx_hash,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.This transaction was already recorded as a delivery",
        ) from exc


def _deliver(
    db: Session,
    *,
    position_id: int,
    amount: int,
    admin_id: int,
    idempotency_key: Optional[str],
):
    position, order, invest, investor, wallet = _validate(
        db, position_id=position_id, amount=amount
    )

    relayer_secret = _relayer_secret(int(invest.id))
    treasury = Keypair.from_secret(relayer_secret).public_key

    # The treasury signs every delivery, so it pays the fee. An unfunded
    # account is an operator error; fail before claiming or signing, like the
    # custodial mint path does.
    _require_relayer_funds(treasury)

    # Serialise before the external calls: the status change is committed, so a
    # second worker sees `delivering` and stops before it can sign anything.
    _claim_delivering(db, int(position.id), amount)

    try:
        # On-chain compliance of the recipient. Country restriction is applied
        # by the registry itself; a registry failure is a 503 (fail closed).
        assert_wallet_compliance(db, user=investor, wallet_address=wallet)
    except Exception:
        # Nothing was signed, so the position is safe to return to `held`.
        _release_delivering(db, int(position.id))
        raise

    args = [
        scval.to_address(treasury),
        scval.to_address(wallet),
        scval.to_int128(int(amount)),
    ]
    try:
        result = invoke_and_wait(
            secret_key=relayer_secret,
            contract_id=str(invest.contract_address),
            function_name="transfer",
            args=args,
        )
    except Exception as exc:
        # Submission outcome unknown. Keep `delivering`: retrying could transfer
        # a second time if the first transaction actually landed.
        logging.error(
            "Custodial delivery submission failed for position %s: %s",
            position.id,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Delivery submission outcome is unknown; reconcile before retrying",
        ) from exc

    if not result.get("status"):
        _release_delivering(db, int(position.id))
        logging.error(
            "Custodial delivery failed on chain for position %s: %s",
            position.id,
            result.get("message"),
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="server.Delivery transaction failed on chain",
        )

    tx_hash = str(result.get("tx") or result.get("transaction_hash") or "")
    if not tx_hash:
        logging.error(
            "Custodial delivery for position %s returned no transaction hash",
            position.id,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Delivery transaction hash is missing; reconcile before retrying",
        )

    _apply_delivery(
        db,
        position_id=int(position.id),
        order=order,
        invest=invest,
        amount=amount,
        tx_hash=tx_hash,
        wallet=wallet,
        treasury=treasury,
        admin_id=admin_id,
        idempotency_key=idempotency_key,
    )

    db.refresh(position)
    return status.HTTP_200_OK, {
        "position_id": int(position.id),
        "order_id": str(order.id),
        "invest_id": int(invest.id),
        "user_id": int(order.user_id),
        "wallet": wallet,
        "treasury": treasury,
        "network": str(order.network),
        "amount": int(amount),
        "available_amount": int(position.available_amount),
        "delivered_amount": int(position.delivered_amount),
        "status": position.status,
        "tx_hash": tx_hash,
    }


def deliver_position(
    db: Session,
    *,
    position_id: int,
    amount,
    admin_id: int,
    idempotency_key: Optional[str] = None,
) -> dict:
    """Deliver `amount` tokens from the invest treasury to the investor's wallet.

    Idempotent per key: a client-supplied `Idempotency-Key` (or the derived
    `custodial-delivery:{position_id}:{amount}`) returns the first response for a
    retry instead of transferring again. The transaction hash is also unique per
    network in `custodial_delivery`.
    """
    amount = _require_positive_amount(amount)
    position = get_position(db, position_id)
    key = str(idempotency_key or "").strip() or (
        f"custodial-delivery:{int(position.id)}:{amount}"
    )

    status_code, body, _executed = run_idempotent(
        db,
        key=key,
        command=DELIVERY_COMMAND,
        payload={
            "position_id": int(position.id),
            "amount": amount,
            "user_id": int(position.user_id),
        },
        fn=lambda: _deliver(
            db,
            position_id=int(position.id),
            amount=amount,
            admin_id=int(admin_id),
            idempotency_key=key,
        ),
    )
    if int(status_code) != status.HTTP_200_OK:
        raise HTTPException(status_code=int(status_code), detail=body)
    return body
