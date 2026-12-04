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
* The binding and the account wallet are re-read under a row lock immediately
  before signing; a rebind that landed after validation aborts without signing.
* The debit is a `SELECT ... FOR UPDATE` plus an explicit calculation in Python,
  in the same transaction as the `custodial_delivery` audit row. It is not a
  single UPDATE: MySQL evaluates `SET` assignments left to right, so a statement
  that decremented `available_amount` and then tested `available_amount =
  amount` in a `CASE` read the already-decremented value and left a complete
  delivery `held`. The status is now set explicitly from the computed remainder.
* `available_amount > 0`, `amount > 0` and `amount <= available_amount`.

Unknown submission outcome keeps the position `delivering` on purpose: a retry
could move tokens twice. Reconciliation and an operator resolve it, exactly like
an unknown fiat-mint outcome.
"""

import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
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

#: Delivery operations log under their own namespace. Records carry ids, the
#: transaction hash and a safe error code: never `str(exc)` for a database
#: error, whose message repeats the failing statement and its parameters.
DELIVERY_LOGGER = logging.getLogger("eara.delivery")

#: MySQL duplicate-key error. The only integrity failure that means "this
#: transaction hash is already a delivery".
MYSQL_DUPLICATE_ENTRY = 1062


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


def _integrity_error_code(exc: IntegrityError) -> str:
    """The MySQL error number, or a dialect-neutral label. Never the statement."""
    orig = getattr(exc, "orig", None)
    errno = getattr(orig, "errno", None)
    if errno is None and getattr(orig, "args", None):
        first = orig.args[0]
        if isinstance(first, int):
            errno = first
    if errno is not None:
        return f"mysql:{int(errno)}"
    text = str(orig or exc)
    if "UNIQUE constraint failed" in text or "Duplicate entry" in text:
        return "duplicate_key"
    return type(orig or exc).__name__


def is_duplicate_delivery(exc: IntegrityError) -> bool:
    """True only for a duplicate key, i.e. the `(network, tx_hash)` unique index.

    A foreign-key or check-constraint failure is a different bug and must not be
    reported as "this transaction was already a delivery".
    """
    code = _integrity_error_code(exc)
    return code in {f"mysql:{MYSQL_DUPLICATE_ENTRY}", "duplicate_key"}


def _verify_binding_unchanged(db: Session, *, user_id: int, wallet: str) -> None:
    """Re-read the binding and the account under a row lock, right before signing.

    `_validate` ran before the position was claimed; a rebind landing in between
    would send the tokens to an address the investor no longer controls. Both
    rows are locked so the pair is read at one instant, then the transaction is
    closed before the network call: a row lock held across an RPC would turn a
    slow chain into a database stall. Nothing has been signed yet, so the caller
    returns the position to `held`.
    """
    investor = (
        db.query(models_user.User)
        .populate_existing()
        .filter(models_user.User.id == int(user_id))
        .with_for_update()
        .one_or_none()
    )
    binding = (
        db.query(models_security.WalletBinding)
        .populate_existing()
        .filter(models_security.WalletBinding.user_id == int(user_id))
        .with_for_update()
        .one_or_none()
    )
    account_wallet = str(getattr(investor, "wallet_address", "") or "").strip()
    bound_wallet = str(getattr(binding, "wallet_address", "") or "").strip()
    db.commit()  # release the locks before any external call

    if binding is None or bound_wallet != wallet or account_wallet != wallet:
        DELIVERY_LOGGER.warning(
            "custodial_delivery wallet changed user=%s binding_active=%s",
            user_id,
            binding is not None,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Wallet binding changed during delivery; nothing was signed",
        )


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
    """Debit the ledger and record the delivery in one transaction.

    The position is read `FOR UPDATE` and the amounts are computed here instead
    of in a single UPDATE. MySQL applies `SET` left to right, so a `CASE` that
    tested `available_amount` after assigning it saw the decremented value and
    never marked a complete delivery `delivered`. The explicit remainder also
    makes the `delivered`/`held` decision independent of statement order.
    """
    now = _utcnow()
    position = (
        db.query(models_security.CustodialPosition)
        .populate_existing()
        .filter(
            models_security.CustodialPosition.id == int(position_id),
            models_security.CustodialPosition.status == DELIVERING,
        )
        .with_for_update()
        .one_or_none()
    )
    if position is None:
        db.rollback()
        DELIVERY_LOGGER.error(
            "custodial_delivery position=%s tx=%s is no longer delivering",
            position_id,
            tx_hash,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Custodial position changed during delivery",
        )

    available = int(position.available_amount or 0)
    if available < int(amount):
        db.rollback()
        DELIVERY_LOGGER.error(
            "custodial_delivery position=%s has available=%s below amount=%s",
            position_id,
            available,
            amount,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Custodial position changed during delivery",
        )

    remaining = available - int(amount)
    position.available_amount = remaining
    position.delivered_amount = int(position.delivered_amount or 0) + int(amount)
    position.status = DELIVERED if remaining == 0 else HELD
    position.date_modified = now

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
        db.rollback()
        if not is_duplicate_delivery(exc):
            # A foreign-key or check-constraint failure is a bug in this path,
            # not a replay: the ledger move rolled back and the position stays
            # `delivering` because the chain may already have moved tokens.
            DELIVERY_LOGGER.error(
                "custodial_delivery position=%s tx=%s ledger write failed code=%s",
                position_id,
                tx_hash,
                _integrity_error_code(exc),
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="server.Custodial delivery could not be recorded",
            ) from exc
        # The transaction hash is already a delivery: the ledger must not credit
        # it twice. Only reachable if the same on-chain transaction is submitted
        # to this path twice, which the per-position lock already prevents.
        DELIVERY_LOGGER.error(
            "custodial_delivery position=%s tx=%s already recorded code=%s",
            position_id,
            tx_hash,
            _integrity_error_code(exc),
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
        # Re-read the binding right before signing: `_validate` ran before the
        # claim, and a rebind in between must not receive these tokens.
        _verify_binding_unchanged(db, user_id=investor.id, wallet=wallet)
        # On-chain compliance of the recipient. The registry itself applies the
        # level; the order's country is the expected record country, so a wallet
        # approved for a different jurisdiction is refused.
        assert_wallet_compliance(
            db,
            user=investor,
            wallet_address=wallet,
            expected_country=order.country,
        )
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
        DELIVERY_LOGGER.error(
            "custodial_delivery position=%s tx unknown error_class=%s",
            position.id,
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Delivery submission outcome is unknown; reconcile before retrying",
        ) from exc

    if not result.get("status"):
        _release_delivering(db, int(position.id))
        DELIVERY_LOGGER.error(
            "custodial_delivery position=%s failed on chain code=%s",
            position.id,
            str(result.get("code") or "on_chain_failure")[:64],
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="server.Delivery transaction failed on chain",
        )

    tx_hash = str(result.get("tx") or result.get("transaction_hash") or "")
    if not tx_hash:
        DELIVERY_LOGGER.error(
            "custodial_delivery position=%s returned no transaction hash",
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

    Idempotent per client-supplied `Idempotency-Key`, which is required (a `400`
    without it). There is no derived default: `position_id + amount` is not a
    request identity, so two legitimate partial deliveries of the same amount
    would collide and the second would replay the first response without
    transferring anything. The transaction hash is also unique per network in
    `custodial_delivery`.
    """
    amount = _require_positive_amount(amount)
    key = str(idempotency_key or "").strip()
    if not key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="server.Idempotency-Key header is required",
        )
    position = get_position(db, position_id)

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
