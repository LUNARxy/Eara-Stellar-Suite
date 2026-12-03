"""Conditional quota reservation for investment phases.

The reservation is an `UPDATE ... WHERE available >= amount` in the same
transaction that inserts the order. Two competing orders for the last unit:
one update matches the row, the other matches nothing and is rejected. If the
order write fails, the caller's rollback restores the quota.
"""

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette import status

from api.v1.models import models_invest


def get_quota(db: Session, invest_id: int, phase: str):
    return (
        db.query(models_invest.InvestPhaseQuota)
        .filter(models_invest.InvestPhaseQuota.invest_id == int(invest_id))
        .filter(models_invest.InvestPhaseQuota.phase == str(phase))
        .first()
    )


def ensure_quota(db: Session, invest_id: int, phase: str, max_tokens: int):
    """Create the quota row if it does not exist yet (nested, race-safe)."""
    row = get_quota(db, invest_id, phase)
    if row:
        return row
    row = models_invest.InvestPhaseQuota(
        invest_id=int(invest_id), phase=str(phase), available=int(max_tokens)
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        row = get_quota(db, invest_id, phase)
    return row


def reserve(db: Session, invest_id: int, phase: str, amount: int) -> int:
    """Reserve `amount` tokens. Returns the remaining quota."""
    if not isinstance(amount, int) or amount <= 0:
        raise ValueError("quota amount must be a positive integer")
    updated = (
        db.query(models_invest.InvestPhaseQuota)
        .filter(models_invest.InvestPhaseQuota.invest_id == int(invest_id))
        .filter(models_invest.InvestPhaseQuota.phase == str(phase))
        .filter(models_invest.InvestPhaseQuota.available >= amount)
        .update(
            {
                "available": models_invest.InvestPhaseQuota.available - amount,
            },
            synchronize_session=False,
        )
    )
    if updated != 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.superado maximo numero de tokens",
        )
    row = get_quota(db, invest_id, phase)
    return int(row.available)


def release(db: Session, invest_id: int, phase: str, amount: int) -> None:
    """Return a reservation to the phase (rejected/failed order)."""
    if not isinstance(amount, int) or amount <= 0:
        return
    db.query(models_invest.InvestPhaseQuota).filter(
        models_invest.InvestPhaseQuota.invest_id == int(invest_id)
    ).filter(models_invest.InvestPhaseQuota.phase == str(phase)).update(
        {"available": models_invest.InvestPhaseQuota.available + amount},
        synchronize_session=False,
    )


def set_max_tokens(
    db: Session, invest_id: int, phase: str, old_max: int, new_max: int
) -> None:
    """Apply an admin change of `max_tokens` to the running quota."""
    delta = int(new_max) - int(old_max)
    if delta == 0:
        return
    row = get_quota(db, invest_id, phase)
    if not row:
        ensure_quota(db, invest_id, phase, new_max)
        return
    if delta < 0:
        updated = (
            db.query(models_invest.InvestPhaseQuota)
            .filter(models_invest.InvestPhaseQuota.invest_id == int(invest_id))
            .filter(models_invest.InvestPhaseQuota.phase == str(phase))
            .filter(models_invest.InvestPhaseQuota.available >= -delta)
            .update(
                {"available": models_invest.InvestPhaseQuota.available + delta},
                synchronize_session=False,
            )
        )
        if updated != 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="server.Phase quota is already sold",
            )
    else:
        release(db, invest_id, phase, delta)
