"""Quota reservation tests (OpenSpec 5.4)."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from api.v1 import roles
from api.v1.base.base_login import _create_access_token
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_security, models_user
from api.v1.services import orders, quota
from stellar_sdk import Keypair

CONTRACT = "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture
def seeded(migrated_database, monkeypatch):
    monkeypatch.setattr(
        "api.v1.services.pricing.get_api_crypto_fiat_price", lambda *a, **k: 1.0
    )
    relayer = Keypair.random().public_key
    monkeypatch.setattr(
        orders,
        "get_vault_client",
        lambda: type(
            "V", (), {"get_invest_relayer_address": lambda self, _id: relayer}
        )(),
    )

    session = SessionLocal()
    suffix = uuid.uuid4().hex
    user = models_user.User(
        email=f"quota-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        wallet_address=Keypair.random().public_key,
    )
    admin = models_user.UserAdmin(
        user=f"admin-{suffix}", hashed_password="not-a-real-hash", date_created=_now()
    )
    invest = models_invest.Invest(
        slug=f"quota-{suffix}",
        is_draft=False,
        is_completed=False,
        is_paused=False,
        category_id=2,
        name="Quota Test",
        title="Quota Test",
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
        contract_address=CONTRACT,
        date_created=_now(),
    )
    session.add_all([user, admin, invest])
    session.flush()
    phase = models_invest.InvestMintPhases(
        invest_id=invest.id,
        phase="round-1",
        is_private=False,
        create_active=True,
        max_tokens=10,
        pay_with_eth=False,
        price_eth_wey="0",
        price_fiat=10000,
        symbol_fiat="EUR",
        num_tokens_min_to_buy=1,
        date_start=_now() - timedelta(days=1),
        date_end=_now() + timedelta(days=1),
        date_created=_now(),
        fee_percent=0.0,
    )
    tokens = models_invest.InvestMintERC20Tokens(
        invest_id=invest.id,
        token_symbol="XLM",
        token_decimals=0,
        token_address="native",
        date_created=_now(),
    )
    session.add_all([phase, tokens])
    session.commit()
    ids = {
        "user_id": user.id,
        "admin_id": admin.id,
        "invest_id": invest.id,
        "wallet": user.wallet_address,
    }
    session.close()
    yield ids

    cleanup = SessionLocal()
    cleanup.query(models_invest.InvestPhaseQuota).filter(
        models_invest.InvestPhaseQuota.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_security.InvestOrder).filter(
        models_security.InvestOrder.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_invest.InvestMintERC20Tokens).filter(
        models_invest.InvestMintERC20Tokens.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_invest.InvestMintPhases).filter(
        models_invest.InvestMintPhases.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_invest.Invest).filter(
        models_invest.Invest.id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.User).filter(
        models_user.User.id == ids["user_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.UserAdmin).filter(
        models_user.UserAdmin.id == ids["admin_id"]
    ).delete(synchronize_session=False)
    cleanup.commit()
    cleanup.close()


def _create(db, ctx, amount):
    order, _ = orders.create_order(
        db,
        user_id=ctx["user_id"],
        invest_id=ctx["invest_id"],
        num_tokens=amount,
        kind=orders.FIAT_KIND,
    )
    return order


def test_last_unit_cannot_be_oversold(seeded):
    first = SessionLocal()
    _create(first, seeded, 10)
    first.commit()
    first.close()

    second = SessionLocal()
    with pytest.raises(Exception) as exc:
        _create(second, seeded, 1)
        second.commit()
    assert getattr(exc.value, "status_code", None) in (400, 409)
    second.rollback()
    orders_count = (
        second.query(models_security.InvestOrder)
        .filter(models_security.InvestOrder.invest_id == seeded["invest_id"])
        .count()
    )
    second.close()
    assert orders_count == 1


def test_conditional_reservation_allows_exactly_one(seeded):
    setup = SessionLocal()
    quota.ensure_quota(setup, seeded["invest_id"], "round-1", 10)
    setup.commit()
    setup.close()

    first = SessionLocal()
    assert quota.reserve(first, seeded["invest_id"], "round-1", 10) == 0
    first.commit()
    first.close()

    second = SessionLocal()
    with pytest.raises(Exception):
        quota.reserve(second, seeded["invest_id"], "round-1", 1)
    second.close()

    check = SessionLocal()
    assert quota.get_quota(check, seeded["invest_id"], "round-1").available == 0
    check.close()


def test_failed_order_write_rolls_back_reservation(seeded, monkeypatch):
    session = SessionLocal()
    existing = _create(session, seeded, 1)
    session.commit()
    existing_id = existing.id
    session.close()

    session = SessionLocal()

    class _FixedUuid:
        def __str__(self):
            return existing_id

    monkeypatch.setattr(orders.uuid, "uuid4", lambda: _FixedUuid())
    with pytest.raises(IntegrityError):
        _create(session, seeded, 2)
        session.flush()
    session.rollback()

    check = SessionLocal()
    available = quota.get_quota(
        check, seeded["invest_id"], "round-1"
    ).available
    check.close()
    session.close()

    # The failed insert (1 + 2 reservations in the same session) is fully gone.
    assert available == 9


def test_reject_releases_quota(seeded):
    session = SessionLocal()
    order = _create(session, seeded, 4)
    session.commit()
    order_id = order.id
    session.close()

    session = SessionLocal()
    orders.reject_order(
        session, order_id=order_id, admin_id=seeded["admin_id"], reason="test"
    )
    session.close()

    check = SessionLocal()
    assert quota.get_quota(
        check, seeded["invest_id"], "round-1"
    ).available == 10
    check.close()


def test_database_rejects_negative_quota(seeded):
    session = SessionLocal()
    quota.ensure_quota(session, seeded["invest_id"], "round-1", 10)
    session.commit()
    with pytest.raises(IntegrityError):
        session.execute(
            text(
                "UPDATE invest_phase_quota SET available = -1 "
                "WHERE invest_id = :iid AND phase = :phase"
            ),
            {"iid": seeded["invest_id"], "phase": "round-1"},
        )
        session.commit()
    session.rollback()
    session.close()
