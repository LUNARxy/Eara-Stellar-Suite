"""Authoritative fiat wallet ledger in integer minor units (EUR cents).

`wallet_balance` is the only source of truth. Every movement updates it in the
same transaction that records the movement, and debits are conditional
(`balance >= amount`) so two concurrent claims cannot overdraw. The database
CHECK is the last line of defence.
"""

from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette import status

from api.v1.models import models_security


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_balance(db: Session, user_id: int) -> int:
    row = (
        db.query(models_security.WalletBalance)
        .filter(models_security.WalletBalance.user_id == int(user_id))
        .first()
    )
    return int(row.balance) if row else 0


def ensure_account(db: Session, user_id: int) -> models_security.WalletBalance:
    row = (
        db.query(models_security.WalletBalance)
        .filter(models_security.WalletBalance.user_id == int(user_id))
        .first()
    )
    if row:
        return row
    row = models_security.WalletBalance(
        user_id=int(user_id), balance=0, date_modified=_utcnow()
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        row = (
            db.query(models_security.WalletBalance)
            .filter(models_security.WalletBalance.user_id == int(user_id))
            .one()
        )
    return row


def credit(db: Session, user_id: int, amount: int) -> int:
    """Add `amount` minor units. Returns the new balance."""
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise ValueError("credit amount must be a positive integer")
    ensure_account(db, user_id)
    updated = (
        db.query(models_security.WalletBalance)
        .filter(models_security.WalletBalance.user_id == int(user_id))
        .update(
            {
                "balance": models_security.WalletBalance.balance + amount,
                "date_modified": _utcnow(),
            },
            synchronize_session=False,
        )
    )
    if updated != 1:
        raise RuntimeError("wallet balance row disappeared during credit")
    row = (
        db.query(models_security.WalletBalance)
        .filter(models_security.WalletBalance.user_id == int(user_id))
        .one()
    )
    return int(row.balance)


def debit(db: Session, user_id: int, amount: int) -> int:
    """Subtract `amount` atomically. Refuses to go negative.

    Raises `HTTPException(409)` when the balance does not cover the amount; the
    conditional update is what decides, never a read-then-write.
    """
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise ValueError("debit amount must be a positive integer")

    updated = (
        db.query(models_security.WalletBalance)
        .filter(models_security.WalletBalance.user_id == int(user_id))
        .filter(models_security.WalletBalance.balance >= amount)
        .update(
            {
                "balance": models_security.WalletBalance.balance - amount,
                "date_modified": _utcnow(),
            },
            synchronize_session=False,
        )
    )
    if updated != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Insufficient wallet balance",
        )
    row = (
        db.query(models_security.WalletBalance)
        .filter(models_security.WalletBalance.user_id == int(user_id))
        .one()
    )
    return int(row.balance)
