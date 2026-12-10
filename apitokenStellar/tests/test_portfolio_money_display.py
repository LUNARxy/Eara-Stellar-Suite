"""Activity and portfolio amounts keep their scale and their currency.

The investor activity table printed the stored minor units with a hardcoded
`$`: 90_597_764 stroops rendered as `90.597.764 $` instead of `9,0597764 XLM`.
The scale was lost in the response, because `display_minor` returns stroops for
XLM, and no response carried the currency at all.

These tests pin the response contract: the legacy `value` / `price_token` keys
keep their shape for existing consumers, and the display pair (`*_display` +
`currency`) is what a screen must render.
"""

import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from api.v1 import const
from api.v1.base.base_login import _get_password_hash
from api.v1.base.base_portfolio import (
    _get_user_invest_all_for_activity,
    _get_users_invest_buy,
)
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_user

PASSWORD = "S3cure-Passphrase-For-Tests"


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Fixture:
    """Minimal investor + project + activity rows."""

    def __init__(self):
        self.user_ids = []
        self.invest_ids = []

    def user(self):
        session = SessionLocal()
        try:
            user = models_user.User(
                email=f"money-user-{uuid.uuid4().hex}@example.com",
                hashed_password=_get_password_hash(PASSWORD),
                is_active=True,
                is_promoter=False,
                kyc_valid=1,
                token_version=0,
                wallet_address=f"GWALLET{uuid.uuid4().hex[:16]}",
            )
            session.add(user)
            session.commit()
            self.user_ids.append(user.id)
            return user.id
        finally:
            session.close()

    def invest(self):
        session = SessionLocal()
        try:
            invest = models_invest.Invest(
                slug=f"money-invest-{uuid.uuid4().hex}",
                is_draft=False,
                is_completed=False,
                is_paused=False,
                category_id=2,
                name="Money Invest",
                title="Money Invest",
                summary="summary",
                description="description",
                file="file.png",
                file_top="file_top.png",
                risk=1,
                is_important=False,
                date_created=_now(),
            )
            session.add(invest)
            session.commit()
            self.invest_ids.append(invest.id)
            return invest.id
        finally:
            session.close()

    def buy(self, user_id, invest_id, *, currency, price_token, value, num_tokens=100):
        session = SessionLocal()
        try:
            row = models_user.UsersInvest(
                user_id=user_id,
                invest_id=invest_id,
                num_tokens=num_tokens,
                currency=currency,
                price_token=price_token,
                value=value,
                fees=0,
                date_created=_now(),
                type=const.USERS_INVEST_TYPE_BUY,
                phase=1,
            )
            session.add(row)
            session.commit()
            return row.id
        finally:
            session.close()

    def cleanup(self):
        session = SessionLocal()
        try:
            if self.user_ids:
                session.query(models_user.UsersInvest).filter(
                    models_user.UsersInvest.user_id.in_(self.user_ids)
                ).delete(synchronize_session=False)
            if self.user_ids:
                session.query(models_user.User).filter(
                    models_user.User.id.in_(self.user_ids)
                ).delete(synchronize_session=False)
            if self.invest_ids:
                session.query(models_invest.Invest).filter(
                    models_invest.Invest.id.in_(self.invest_ids)
                ).delete(synchronize_session=False)
            session.commit()
        finally:
            session.close()


@pytest.fixture
def money_world(migrated_database):
    world = Fixture()
    try:
        yield world
    finally:
        world.cleanup()


def _activity(world, user_id):
    session = SessionLocal()
    try:
        return _get_user_invest_all_for_activity(
            db=session, user_id=user_id, skip=0, limit=10
        )
    finally:
        session.close()


def test_crypto_activity_exposes_scale_and_currency(money_world):
    """The two reported XLM rows render 9,0597764 and 905,97764 once scaled."""
    user_id = money_world.user()
    invest_id = money_world.invest()
    first = money_world.buy(
        user_id, invest_id, currency="XLM", price_token=90_597_764, value=9_059_776_400
    )
    second = money_world.buy(
        user_id, invest_id, currency="XLM", price_token=91_160_196, value=9_116_019_600
    )

    rows = {item.id: item for item in _activity(money_world, user_id)["list"]}

    assert rows[first].currency == "XLM"
    assert rows[first].price_token_display == "9.0597764"
    assert rows[first].value_display == "905.9776400"
    assert rows[second].price_token_display == "9.1160196"
    assert rows[second].value_display == "911.6019600"

    # The legacy keys are untouched: existing consumers still read stroops.
    assert rows[first].price_token == 90_597_764
    assert rows[first].value == 9_059_776_400
    assert rows[first].fees_display == "0.0000000"


def test_fiat_activity_keeps_two_decimals(money_world):
    user_id = money_world.user()
    invest_id = money_world.invest()
    row = money_world.buy(
        user_id, invest_id, currency="EUR", price_token=650, value=1_300
    )

    item = {item.id: item for item in _activity(money_world, user_id)["list"]}[row]

    assert item.currency == "EUR"
    assert item.price_token == Decimal("6.50")
    assert item.price_token_display == "6.50"
    assert item.value_display == "13.00"


def test_portfolio_table_rows_carry_the_same_contract(money_world):
    """The expandable portfolio history reads the same stored rows."""
    user_id = money_world.user()
    invest_id = money_world.invest()
    money_world.buy(
        user_id, invest_id, currency="XLM", price_token=90_597_764, value=9_059_776_400
    )

    session = SessionLocal()
    try:
        rows = _get_users_invest_buy(db=session, user_id=user_id, invest_id=0)
    finally:
        session.close()

    assert len(rows) == 1
    assert rows[0].currency == "XLM"
    assert rows[0].value_display == "905.9776400"
    assert rows[0].price_token_display == "9.0597764"
