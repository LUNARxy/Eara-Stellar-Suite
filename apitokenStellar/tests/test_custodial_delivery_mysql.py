"""MySQL integration test for the custodial delivery settlement (H-1).

The suite runs on SQLite, where `SET` expressions are evaluated against the
pre-update row. MySQL evaluates them left to right, so a single `UPDATE` that
decremented `available_amount` and then tested it in a `CASE` never marked a
complete delivery `delivered`. That regression is invisible in SQLite, so it
needs a real server.

Opt-in, because it needs a migrated MySQL database:

    MYSQL_TEST_URL='mysql+pymysql://eara_migrate:<pw>@127.0.0.1:3307/apitoken' \\
        uv run pytest tests/test_custodial_delivery_mysql.py

The URL must point at a database whose schema is already at Alembic head (the
dev compose stack's `api-migrate` job does that). The test writes only rows it
owns - all ids carry a uuid suffix - and deletes them afterwards, so it can run
against a development database. Skipped when the variable is absent.
"""

import os
import uuid
from datetime import datetime, timezone

import pytest

from api.v1.models import models_invest, models_security, models_user
from api.v1.services import custodial_delivery

MYSQL_TEST_URL = os.environ.get("MYSQL_TEST_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not MYSQL_TEST_URL, reason="MYSQL_TEST_URL is not set (opt-in MySQL test)"
)

CONTRACT = "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"
POSITION_AMOUNT = 100


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture(scope="module")
def mysql():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(MYSQL_TEST_URL, pool_pre_ping=True)
    try:
        with engine.connect():
            pass
    except Exception as exc:  # noqa: BLE001 - the failure must name the variable
        pytest.skip(f"MYSQL_TEST_URL is unusable: {type(exc).__name__}")
    yield sessionmaker(bind=engine)
    engine.dispose()


@pytest.fixture
def seeded(mysql):
    session = mysql()
    suffix = uuid.uuid4().hex
    wallet = "G" + suffix.upper()[:55]

    user = models_user.User(
        email=f"mysql-deliver-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        wallet_address=wallet,
        date_created=_now(),
        date_modified=_now(),
    )
    admin = models_user.UserAdmin(
        user=f"mysql-admin-{suffix}",
        hashed_password="not-a-real-hash",
        date_created=_now(),
    )
    invest = models_invest.Invest(
        slug=f"mysql-deliver-{suffix}",
        is_draft=False,
        is_completed=False,
        is_paused=False,
        category_id=2,
        name="MySQL Delivery Test",
        title="MySQL Delivery Test",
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

    order = models_security.InvestOrder(
        id=str(uuid.uuid4()),
        user_id=user.id,
        invest_id=invest.id,
        kind="fiat",
        status="confirmed",
        amount=POSITION_AMOUNT,
        unit_price=1,
        total_payment=POSITION_AMOUNT,
        payment_token="native",
        treasury_address="GTREASURY",
        contract_address=CONTRACT,
        network="testnet",
        wallet_address=wallet,
        phase="round-1",
        date_created=_now(),
        date_modified=_now(),
    )
    session.add(order)
    session.flush()
    session.add_all(
        [
            models_security.PaymentReceipt(
                order_id=order.id,
                network="testnet",
                tx_hash=uuid.uuid4().hex + uuid.uuid4().hex,
                contract_address=CONTRACT,
                function_name="user_mint",
                caller_address="GTREASURY",
                amount=POSITION_AMOUNT,
                total_payment=POSITION_AMOUNT,
                payment_token="native",
                treasury_address="GTREASURY",
                status="paid",
                confirmed_at=_now(),
            ),
            models_security.CustodialPosition(
                user_id=user.id,
                invest_id=invest.id,
                order_id=order.id,
                amount=POSITION_AMOUNT,
                available_amount=POSITION_AMOUNT,
                delivered_amount=0,
                status="held",
            ),
            models_security.WalletBinding(
                user_id=user.id,
                wallet_address=wallet,
                network="testnet",
                bound_at=_now(),
            ),
        ]
    )
    session.commit()

    position_id = (
        session.query(models_security.CustodialPosition.id)
        .filter(models_security.CustodialPosition.order_id == order.id)
        .scalar()
    )
    ids = {
        "user_id": user.id,
        "admin_id": admin.id,
        "invest_id": invest.id,
        "order_id": order.id,
        "position_id": position_id,
        "wallet": wallet,
    }
    session.close()

    yield ids

    cleanup = mysql()
    try:
        cleanup.query(models_security.CustodialDelivery).filter(
            models_security.CustodialDelivery.position_id == ids["position_id"]
        ).delete(synchronize_session=False)
        cleanup.query(models_security.CustodialPosition).filter(
            models_security.CustodialPosition.id == ids["position_id"]
        ).delete(synchronize_session=False)
        cleanup.query(models_security.PaymentReceipt).filter(
            models_security.PaymentReceipt.order_id == ids["order_id"]
        ).delete(synchronize_session=False)
        cleanup.query(models_security.InvestOrder).filter(
            models_security.InvestOrder.id == ids["order_id"]
        ).delete(synchronize_session=False)
        cleanup.query(models_security.WalletBinding).filter(
            models_security.WalletBinding.user_id == ids["user_id"]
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
    finally:
        cleanup.close()


def _settle(mysql, ids, *, amount, tx_hash="mysqltx" + uuid.uuid4().hex):
    """Claim and settle exactly as `_deliver` does, without touching the chain."""
    session = mysql()
    try:
        order = session.get(models_security.InvestOrder, ids["order_id"])
        invest = session.get(models_invest.Invest, ids["invest_id"])
        custodial_delivery._claim_delivering(
            session, ids["position_id"], amount
        )
        custodial_delivery._apply_delivery(
            session,
            position_id=ids["position_id"],
            order=order,
            invest=invest,
            amount=amount,
            tx_hash=tx_hash,
            wallet=ids["wallet"],
            treasury="GTREASURY",
            admin_id=ids["admin_id"],
            idempotency_key=f"mysql-test-{uuid.uuid4().hex}",
        )
    finally:
        session.close()


def _position(mysql, position_id):
    session = mysql()
    try:
        return session.get(models_security.CustodialPosition, position_id)
    finally:
        session.close()


def test_full_delivery_ends_delivered_on_mysql(mysql, seeded):
    """H-1: MySQL's left-to-right `SET` order used to leave this `held`."""
    _settle(mysql, seeded, amount=POSITION_AMOUNT)

    position = _position(mysql, seeded["position_id"])
    assert position.available_amount == 0
    assert position.delivered_amount == POSITION_AMOUNT
    assert position.status == "delivered"


def test_partial_delivery_ends_held_on_mysql(mysql, seeded):
    _settle(mysql, seeded, amount=40)

    position = _position(mysql, seeded["position_id"])
    assert position.available_amount == 60
    assert position.delivered_amount == 40
    assert position.status == "held"


def test_a_duplicate_transaction_hash_is_refused_on_mysql(mysql, seeded):
    from fastapi import HTTPException

    fixed = "f" * 64
    _settle(mysql, seeded, amount=40, tx_hash=fixed)

    with pytest.raises(HTTPException) as exc:
        _settle(mysql, seeded, amount=10, tx_hash=fixed)
    assert exc.value.status_code == 409

    position = _position(mysql, seeded["position_id"])
    # The second debit rolled back with the duplicate audit row.
    assert position.available_amount == 60
    assert position.delivered_amount == 40
    assert position.status == "delivering"
