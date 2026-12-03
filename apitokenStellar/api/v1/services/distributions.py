"""Staged profit distributions.

Amounts are computed once, when the distribution is created, and stored per
investor. Processing walks `pending` items, claims each with a conditional
update, writes exactly one PROFITS movement (plus the optional reinvest and
wallet-refund components) and commits per item. A retry resumes the same run:
`paid` items are skipped and nothing is recalculated.
"""

import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette import status

from api.v1 import const
from api.v1.models import models_security, models_user
from api.v1.services.wallet_ledger import credit as wallet_credit

STATUS_PENDING = "pending"
STATUS_PROCESSING = "processing"
STATUS_PAID = "paid"
STATUS_FAILED = "failed"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _summary(run) -> dict:
    return {
        "distribution_id": run.id,
        "invest_id": run.invest_id,
        "period_id": run.period_id,
        "status": run.status,
        "total_amount": int(run.total_amount),
    }


def create_distribution(
    db: Session,
    *,
    invest_id: int,
    period_id: str,
    items: List[Dict],
    profit_id: Optional[int] = None,
) -> models_security.ProfitDistribution:
    """Persist a run and its pre-computed per-investor amounts.

    `items` entries: `{user_id, profit, reinvest, refund}` in EUR minor units.
    """
    period = str(period_id or "").strip()
    if not period:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="server.Period id is required",
        )

    normalized = []
    for item in items:
        profit = int(item.get("profit", 0))
        reinvest = int(item.get("reinvest", 0))
        refund = int(item.get("refund", 0))
        if min(profit, reinvest, refund) < 0:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="server.Distribution amount cannot be negative",
            )
        if profit + reinvest + refund == 0:
            continue
        normalized.append(
            {
                "user_id": int(item["user_id"]),
                "profit": profit,
                "reinvest": reinvest,
                "refund": refund,
            }
        )
    if not normalized:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="server.Distribution has no amounts",
        )

    run = models_security.ProfitDistribution(
        invest_id=int(invest_id),
        period_id=period,
        total_amount=sum(item["profit"] for item in normalized),
        status=STATUS_PENDING,
        profit_id=profit_id,
        date_created=_utcnow(),
        date_modified=_utcnow(),
    )
    db.add(run)
    try:
        db.flush()
        for item in normalized:
            db.add(
                models_security.ProfitDistributionItem(
                    distribution_id=run.id,
                    user_id=item["user_id"],
                    profit_amount=item["profit"],
                    reinvest_amount=item["reinvest"],
                    refund_amount=item["refund"],
                    status=STATUS_PENDING,
                )
            )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Distribution already exists for this period",
        ) from exc
    db.refresh(run)
    return run


def _mark_run(db: Session, run, status_value: str) -> None:
    run.status = status_value
    run.date_modified = _utcnow()
    db.commit()
    db.refresh(run)


def _apply_item(db: Session, run, item) -> None:
    """Write the stored amounts for one item, exactly once."""
    claimed = (
        db.query(models_security.ProfitDistributionItem)
        .filter(
            models_security.ProfitDistributionItem.id == item.id,
            models_security.ProfitDistributionItem.status == STATUS_PENDING,
        )
        .update(
            {"status": STATUS_PAID, "date_modified": _utcnow()},
            synchronize_session=False,
        )
    )
    if claimed != 1:
        db.rollback()
        return

    if item.profit_amount > 0:
        db.add(
            models_user.UsersInvest(
                user_id=item.user_id,
                invest_id=run.invest_id,
                num_tokens=1,
                currency="EUR",
                price_token=int(item.profit_amount),
                value=int(item.profit_amount),
                fees=0,
                date_created=_utcnow(),
                type=const.USERS_INVEST_TYPE_PROFITS,
                profit_id=run.profit_id,
            )
        )
    if item.reinvest_amount > 0:
        db.add(
            models_user.UsersInvest(
                user_id=item.user_id,
                invest_id=run.invest_id,
                num_tokens=1,
                currency="EUR",
                price_token=int(item.reinvest_amount),
                value=int(item.reinvest_amount),
                fees=0,
                date_created=_utcnow(),
                type=const.USERS_INVEST_TYPE_BUY,
                buy_subtype=const.BUY_SUBTYPE_PAYMENT_PROFITS_INVEST,
                profit_id=run.profit_id,
            )
        )
    if item.refund_amount > 0:
        db.add(
            models_user.UsersInvest(
                user_id=item.user_id,
                invest_id=run.invest_id,
                num_tokens=1,
                currency="EUR",
                price_token=int(item.refund_amount),
                value=int(item.refund_amount),
                fees=0,
                date_created=_utcnow(),
                type=const.USERS_INVEST_TYPE_DEPOSIT,
                buy_subtype=const.DEPOSIT_SUBTYPE_PROFITS,
                profit_id=run.profit_id,
            )
        )
        wallet_credit(db, item.user_id, int(item.refund_amount))

    db.commit()


def process_distribution(db: Session, distribution_id: int) -> dict:
    """Advance a staged run; safe to call again after a failure."""
    run = (
        db.query(models_security.ProfitDistribution)
        .filter(models_security.ProfitDistribution.id == int(distribution_id))
        .first()
    )
    if not run:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.Distribution not found",
        )
    if run.status == STATUS_PAID:
        return _summary(run)

    if run.status in (STATUS_PENDING, STATUS_FAILED):
        updated = (
            db.query(models_security.ProfitDistribution)
            .filter(
                models_security.ProfitDistribution.id == run.id,
                models_security.ProfitDistribution.status.in_(
                    (STATUS_PENDING, STATUS_FAILED)
                ),
            )
            .update(
                {"status": STATUS_PROCESSING, "date_modified": _utcnow()},
                synchronize_session=False,
            )
        )
        if updated != 1:
            db.rollback()
        db.commit()
        db.refresh(run)
        if run.status == STATUS_PAID:
            return _summary(run)

    # A `processing` run is resumed: item-level claims make this safe.
    items = (
        db.query(models_security.ProfitDistributionItem)
        .filter(
            models_security.ProfitDistributionItem.distribution_id == run.id,
            models_security.ProfitDistributionItem.status == STATUS_PENDING,
        )
        .order_by(models_security.ProfitDistributionItem.id)
        .all()
    )

    for item in items:
        try:
            _apply_item(db, run, item)
        except Exception as exc:  # noqa: BLE001 - stage the failure, keep paid items
            db.rollback()
            logging.error(
                "Distribution %s failed at item %s: %s", run.id, item.id, exc
            )
            _mark_run(db, run, STATUS_FAILED)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="server.Distribution failed and can be retried",
            ) from exc

    remaining = (
        db.query(models_security.ProfitDistributionItem)
        .filter(
            models_security.ProfitDistributionItem.distribution_id == run.id,
            models_security.ProfitDistributionItem.status != STATUS_PAID,
        )
        .count()
    )
    _mark_run(db, run, STATUS_PAID if remaining == 0 else STATUS_FAILED)
    return _summary(run)
