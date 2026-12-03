"""Staged distribution tests (OpenSpec 5.5)."""

import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from api.v1 import const
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_security, models_user
from api.v1.services import distributions
from api.v1.services.distributions import create_distribution, process_distribution
from api.v1.services.wallet_ledger import get_balance


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture
def seeded(migrated_database):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    invest = models_invest.Invest(
        slug=f"dist-{suffix}",
        is_draft=False,
        is_completed=False,
        is_paused=False,
        category_id=2,
        name="Distribution Test",
        title="Distribution Test",
        summary="summary",
        description="description",
        file="file.png",
        file_top="file.png",
        risk=1,
        is_important=False,
        hide_time_data=False,
        hide_date_start_round=False,
        hide_date_end_round=False,
        hide_profit_estimated=False,
        hide_risk=False,
        hide_value_round=False,
        hide_num_tokens=False,
        date_created=_now(),
    )
    users = [
        models_user.User(
            email=f"dist-{suffix}-{i}@example.com",
            hashed_password="not-a-real-hash",
            is_active=True,
            is_promoter=False,
            kyc_valid=1,
        )
        for i in range(2)
    ]
    session.add_all([invest, *users])
    session.commit()
    ids = {
        "invest_id": invest.id,
        "users": [user.id for user in users],
    }
    session.close()
    yield ids

    cleanup = SessionLocal()
    run_ids = [
        row[0]
        for row in cleanup.query(models_security.ProfitDistribution.id)
        .filter(models_security.ProfitDistribution.invest_id == ids["invest_id"])
        .all()
    ]
    if run_ids:
        cleanup.query(models_security.ProfitDistributionItem).filter(
            models_security.ProfitDistributionItem.distribution_id.in_(run_ids)
        ).delete(synchronize_session=False)
    cleanup.query(models_security.ProfitDistribution).filter(
        models_security.ProfitDistribution.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.UsersInvest).filter(
        models_user.UsersInvest.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    for uid in ids["users"]:
        cleanup.query(models_security.WalletBalance).filter(
            models_security.WalletBalance.user_id == uid
        ).delete(synchronize_session=False)
    cleanup.query(models_invest.Invest).filter(
        models_invest.Invest.id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.User).filter(
        models_user.User.id.in_(ids["users"])
    ).delete(synchronize_session=False)
    cleanup.commit()
    cleanup.close()


def test_distribution_runs_through_stages_and_credits_wallet(seeded):
    db = SessionLocal()
    run = create_distribution(
        db,
        invest_id=seeded["invest_id"],
        period_id="period-1",
        items=[
            {"user_id": seeded["users"][0], "profit": 500},
            {
                "user_id": seeded["users"][1],
                "profit": 700,
                "reinvest": 300,
                "refund": 400,
            },
        ],
    )
    assert run.status == "pending"

    result = process_distribution(db, run.id)
    assert result["status"] == "paid"

    profits = (
        db.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.type == const.USERS_INVEST_TYPE_PROFITS)
        .all()
    )
    deposits = (
        db.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.type == const.USERS_INVEST_TYPE_DEPOSIT)
        .all()
    )
    assert len(profits) == 2
    assert {p.value for p in profits} == {500, 700}
    # exactly one PROFITS movement per investor item
    per_user = {}
    for movement in profits:
        per_user[movement.user_id] = per_user.get(movement.user_id, 0) + 1
    assert sorted(per_user.values()) == [1, 1]
    assert len(deposits) == 1
    assert get_balance(db, seeded["users"][1]) == 400
    db.close()


def test_retry_skips_paid_items_and_never_recalculates(seeded, monkeypatch):
    db = SessionLocal()
    run = create_distribution(
        db,
        invest_id=seeded["invest_id"],
        period_id="period-2",
        items=[
            {"user_id": seeded["users"][0], "profit": 500},
            {"user_id": seeded["users"][1], "profit": 0, "refund": 400},
        ],
    )
    run_id = run.id
    db.close()

    original_credit = distributions.wallet_credit
    state = {"fail": True}

    def failing_credit(session, user_id, amount):
        if state["fail"]:
            raise RuntimeError("wallet down")
        return original_credit(session, user_id, amount)

    monkeypatch.setattr(distributions, "wallet_credit", failing_credit)

    db = SessionLocal()
    with pytest.raises(HTTPException) as exc:
        process_distribution(db, run_id)
    assert exc.value.status_code == 502
    db.close()

    check = SessionLocal()
    items = (
        check.query(models_security.ProfitDistributionItem)
        .filter(models_security.ProfitDistributionItem.distribution_id == run_id)
        .order_by(models_security.ProfitDistributionItem.id)
        .all()
    )
    assert [item.status for item in items] == ["paid", "pending"]
    first_movement = (
        check.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.user_id == seeded["users"][0])
        .filter(models_user.UsersInvest.type == const.USERS_INVEST_TYPE_PROFITS)
        .one()
    )
    assert first_movement.value == 500
    check.close()

    state["fail"] = False
    db = SessionLocal()
    result = process_distribution(db, run_id)
    assert result["status"] == "paid"
    db.close()

    check = SessionLocal()
    assert (
        check.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.user_id == seeded["users"][0])
        .filter(models_user.UsersInvest.type == const.USERS_INVEST_TYPE_PROFITS)
        .count()
        == 1
    )
    assert get_balance(check, seeded["users"][1]) == 400
    check.close()


def test_paid_distribution_is_not_processed_twice(seeded):
    db = SessionLocal()
    run = create_distribution(
        db,
        invest_id=seeded["invest_id"],
        period_id="period-3",
        items=[{"user_id": seeded["users"][0], "profit": 900}],
    )
    process_distribution(db, run.id)
    process_distribution(db, run.id)

    assert (
        db.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.type == const.USERS_INVEST_TYPE_PROFITS)
        .count()
        == 1
    )
    db.close()


def test_duplicate_distribution_is_refused(seeded):
    db = SessionLocal()
    create_distribution(
        db,
        invest_id=seeded["invest_id"],
        period_id="period-4",
        items=[{"user_id": seeded["users"][0], "profit": 100}],
    )
    db.close()

    with pytest.raises(HTTPException) as exc:
        create_distribution(
            SessionLocal(),
            invest_id=seeded["invest_id"],
            period_id="period-4",
            items=[{"user_id": seeded["users"][0], "profit": 200}],
        )
    assert exc.value.status_code == 409


def test_negative_or_empty_items_are_refused(seeded):
    with pytest.raises(HTTPException):
        create_distribution(
            SessionLocal(),
            invest_id=seeded["invest_id"],
            period_id="period-5",
            items=[{"user_id": seeded["users"][0], "profit": -1}],
        )
    with pytest.raises(HTTPException):
        create_distribution(
            SessionLocal(),
            invest_id=seeded["invest_id"],
            period_id="period-6",
            items=[{"user_id": seeded["users"][0], "profit": 0}],
        )
