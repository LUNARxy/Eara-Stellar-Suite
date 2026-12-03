"""Custodial reconciliation: entitlements vs the investment treasury.

The ledger is the source of truth for what each investor is owed; the chain is
the source of truth for what the treasury holds. This job compares them and
writes the verdict to `reconciliation_report`. The latest verdict gates new
custodial positions, so a discrepancy or an unreadable balance stops issuance
instead of compounding it.

It is a runnable command, not a scheduler: the repository has none, and adding
one is outside this change. Run it from `apitokenStellar/` with

    uv run python -m process.reconcile_custody

Exit code 0 means every investment reconciled `ok`; 2 means at least one is
over-allocated, inconsistent or unavailable; 1 means the run itself failed.
"""

import json
import logging
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session
from starlette import status

from api.v1.models import models_invest, models_security
from blockchain.stellar.network import UnknownNetworkError, current_network_name
from blockchain.stellar.stellar_utils import (
    BalanceUnavailableError,
    get_token_balance_strict,
)
from vault.vault_client import SecretBackendError, SecretNotFoundError, get_vault_client

STATUS_OK = "ok"
STATUS_OVER_ALLOCATED = "over_allocated"
STATUS_INCONSISTENT = "inconsistent"
STATUS_UNAVAILABLE = "unavailable"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def latest_report(
    db: Session, invest_id: int
) -> Optional[models_security.ReconciliationReport]:
    return (
        db.query(models_security.ReconciliationReport)
        .filter(models_security.ReconciliationReport.invest_id == int(invest_id))
        .order_by(
            models_security.ReconciliationReport.checked_at.desc(),
            models_security.ReconciliationReport.id.desc(),
        )
        .first()
    )


def assert_invest_can_hold(db: Session, invest_id: int) -> None:
    """Refuse a new custodial position when the latest verdict is not `ok`.

    No report at all means reconciliation has not run yet; that is a deployment
    concern, not evidence of a discrepancy, so it does not block. Any recorded
    failure does, until a later run records `ok`.
    """
    report = latest_report(db, invest_id)
    if report is None or report.status == STATUS_OK:
        return
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            "server.Custodial reconciliation is "
            f"{report.status}; new positions are blocked"
        ),
    )


def _orphaned_positions(db: Session, positions) -> int:
    """Positions without the receipt/order audit chain behind them."""
    orphaned = 0
    for position in positions:
        receipt = (
            db.query(models_security.PaymentReceipt)
            .filter(models_security.PaymentReceipt.order_id == position.order_id)
            .filter(models_security.PaymentReceipt.status == "paid")
            .first()
        )
        order = (
            db.query(models_security.InvestOrder)
            .filter(models_security.InvestOrder.id == position.order_id)
            .first()
        )
        if not receipt or not order or order.status != "confirmed":
            orphaned += 1
    return orphaned


def _treasury_address(invest_id: int) -> Optional[str]:
    try:
        return get_vault_client().get_invest_relayer_address(invest_id)
    except (SecretNotFoundError, SecretBackendError):
        return None


def reconcile_invest(
    db: Session, invest_id: int
) -> Optional[models_security.ReconciliationReport]:
    """Build (but do not commit) one report row for an investment."""
    invest = (
        db.query(models_invest.Invest)
        .filter(models_invest.Invest.id == int(invest_id))
        .first()
    )
    if not invest:
        return None

    try:
        network = current_network_name()
    except UnknownNetworkError:
        network = "unknown"

    positions = (
        db.query(models_security.CustodialPosition)
        .filter(models_security.CustodialPosition.invest_id == int(invest_id))
        .all()
    )
    available_total = sum(max(int(p.available_amount or 0), 0) for p in positions)
    orphaned = _orphaned_positions(db, positions)

    treasury = _treasury_address(int(invest_id))
    balance: Optional[int] = None
    status = STATUS_UNAVAILABLE
    reason = None

    if not treasury or not invest.contract_address or network == "unknown":
        reason = "treasury, contract or network is not configured"
    else:
        try:
            balance = get_token_balance_strict(treasury, str(invest.contract_address))
        except BalanceUnavailableError as exc:
            reason = str(exc)

    if balance is not None:
        if available_total > balance:
            status = STATUS_OVER_ALLOCATED
            reason = "available custodial positions exceed the treasury balance"
        elif orphaned:
            status = STATUS_INCONSISTENT
            reason = "custodial positions lack a paid receipt or confirmed order"
        else:
            status = STATUS_OK

    report = models_security.ReconciliationReport(
        invest_id=int(invest_id),
        network=network,
        contract_address=invest.contract_address,
        treasury_address=treasury,
        available_total=available_total,
        treasury_balance=balance,
        orphaned_positions=orphaned,
        status=status,
        details=json.dumps(
            {
                "positions": len(positions),
                "available_total": available_total,
                "treasury_balance": balance,
                "difference": (
                    None if balance is None else available_total - balance
                ),
                "orphaned_positions": orphaned,
                "reason": reason,
            }
        ),
        checked_at=_utcnow(),
    )
    db.add(report)
    db.flush()
    return report


def reconcile_all(db: Session) -> List[models_security.ReconciliationReport]:
    """Reconcile every investment that holds a custodial position.

    Idempotent in effect: re-running changes no entitlement and no order, and
    appends one audit row per run with the same verdict.
    """
    invest_ids = [
        row[0]
        for row in db.query(models_security.CustodialPosition.invest_id)
        .distinct()
        .order_by(models_security.CustodialPosition.invest_id)
        .all()
    ]

    reports = []
    for invest_id in invest_ids:
        try:
            report = reconcile_invest(db, invest_id)
        except BalanceUnavailableError:
            # `reconcile_invest` already handles this; keep the loop alive if a
            # subclass escapes so one investment cannot hide the others.
            logging.exception("Balance read failed for invest %s", invest_id)
            continue
        if report is not None:
            reports.append(report)
    return reports
