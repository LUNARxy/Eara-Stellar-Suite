"""Profit distribution must credit the materialized wallet balance (5.2)."""

import uuid
from datetime import datetime, timedelta, timezone

from api.v1 import const, roles
from api.v1.base.base_login import _create_access_token
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_security, models_user
from api.v1.services.wallet_ledger import get_balance


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _auth(admin_id):
    token = _create_access_token(
        {"id": str(admin_id), "role": roles.ROLE_ADMIN, "username": "admin"},
        timedelta(minutes=10),
    )
    return {"Authorization": f"Bearer {token}"}


def test_profit_distribution_credits_wallet(
    migrated_database, client, monkeypatch
):
    from api.v1.endpoints.private import invest_profits

    async def no_email(*_args, **_kwargs):
        return None

    monkeypatch.setattr(
        invest_profits.emails, "send_email_profit_distribution", no_email
    )

    session = SessionLocal()
    suffix = uuid.uuid4().hex
    user = models_user.User(
        email=f"profit-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
    )
    admin = models_user.UserAdmin(
        user=f"admin-{suffix}", hashed_password="not-a-real-hash", date_created=_now()
    )
    invest = models_invest.Invest(
        slug=f"profit-{suffix}",
        is_draft=False,
        is_completed=False,
        is_paused=False,
        category_id=const.INVEST_CATEGORY_ID_INTEREST,
        name="Profit Test",
        title="Profit Test",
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
        profit_estimated=10.0,
        date_created=_now(),
    )
    session.add_all([user, admin, invest])
    session.flush()

    session.add(
        models_user.UsersInvest(
            user_id=user.id,
            invest_id=invest.id,
            num_tokens=100,
            currency="EUR",
            price_token=100,  # 1 EUR per token, in cents
            value=10000,  # 100 EUR
            fees=0,
            type=const.USERS_INVEST_TYPE_BUY,
            phase="round-1",
            date_created=_now(),
        )
    )
    session.add(
        models_user.UsersInvestProfitPercentage(
            invest_id=invest.id, user_id=user.id, profit_percentage=100
        )
    )
    session.commit()
    ids = (user.id, admin.id, invest.id)
    session.close()

    response = client.post(
        f"/v1/private/invest/profits/generate_percentage/{ids[2]}",
        headers=_auth(ids[1]),
    )
    assert response.status_code == 200, response.text

    check = SessionLocal()
    balance = get_balance(check, ids[0])
    deposits = (
        check.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.user_id == ids[0])
        .filter(
            models_user.UsersInvest.type
            == const.USERS_INVEST_TYPE_DEPOSIT
        )
        .all()
    )
    assert balance > 0
    assert len(deposits) == 1
    assert deposits[0].value == balance
    assert deposits[0].currency == "EUR"
    check.close()

    cleanup = SessionLocal()
    cleanup.query(models_security.WalletBalance).filter(
        models_security.WalletBalance.user_id == ids[0]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.UsersInvestProfitPercentage).filter(
        models_user.UsersInvestProfitPercentage.invest_id == ids[2]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.UsersInvest).filter(
        models_user.UsersInvest.user_id == ids[0]
    ).delete(synchronize_session=False)
    cleanup.query(models_invest.InvestProfit).filter(
        models_invest.InvestProfit.invest_id == ids[2]
    ).delete(synchronize_session=False)
    cleanup.query(models_invest.Invest).filter(
        models_invest.Invest.id == ids[2]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.User).filter(models_user.User.id == ids[0]).delete(
        synchronize_session=False
    )
    cleanup.query(models_user.UserAdmin).filter(
        models_user.UserAdmin.id == ids[1]
    ).delete(synchronize_session=False)
    cleanup.commit()
    cleanup.close()
