"""Database constraint tests for the security-hardening schema.

Every test violates exactly one constraint and expects `IntegrityError`. The
database is the last line of defence for the invariants in `design.md`, so the
tests exercise it directly rather than through an endpoint that could mask a
missing constraint.
"""

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import config as app_config
from api.v1 import roles
from api.v1.database import engine
from api.v1.models import models_invest, models_security, models_user

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture
def db(migrated_database):
    """A session on one connection with SQLite foreign keys enabled.

    The application-level `SessionLocal` does not enable `PRAGMA foreign_keys`
    on SQLite, so FK violations would be silently ignored here. The whole test
    runs inside a transaction that is rolled back, leaving the migrated test
    database unchanged.
    """
    connection = engine.connect()
    connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    connection.commit()
    transaction = connection.begin()
    session = Session(bind=connection)
    try:
        yield session
    finally:
        session.close()
        if transaction.is_active:
            transaction.rollback()
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
        connection.close()


def _seed(session):
    """Create one user, one admin, one invest and one fiat order."""
    user = models_user.User(
        email=f"user-{uuid.uuid4().hex}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        date_created=_now(),
        date_modified=_now(),
    )
    admin = models_user.UserAdmin(
        user=f"admin-{uuid.uuid4().hex}",
        hashed_password="not-a-real-hash",
        date_created=_now(),
    )
    invest = models_invest.Invest(
        slug=f"invest-{uuid.uuid4().hex}",
        is_draft=True,
        is_completed=False,
        is_paused=False,
        category_id=2,
        name="Constraint Test",
        title="Constraint Test",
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
    session.add_all([user, admin, invest])
    session.flush()

    order = _make_order(session, user.id, invest.id)
    return user, admin, invest, order


def _make_order(session, user_id, invest_id, **overrides):
    data = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "invest_id": invest_id,
        "kind": "fiat",
        "status": "pending_payment",
        "amount": 10,
        "unit_price": 100,
        "total_payment": 1000,
        "payment_token": "native",
        "treasury_address": "GTREASURY",
        "network": "testnet",
        "date_created": _now(),
        "date_modified": _now(),
    }
    data.update(overrides)
    order = models_security.InvestOrder(**data)
    session.add(order)
    session.flush()
    return order


def _make_quote(session, user_id, invest_id, order_id, **overrides):
    data = {
        "quote_id": uuid.uuid4().hex,
        "user_id": user_id,
        "invest_id": invest_id,
        "order_id": order_id,
        "wallet_address": "GWALLET",
        "amount": 10,
        "unit_price": 100,
        "total_payment": 1000,
        "rounding_residual": 0,
        "payment_token": "native",
        "treasury_address": "GTREASURY",
        "network": "testnet",
        "expires_at": _now() + timedelta(minutes=5),
        "date_created": _now(),
    }
    data.update(overrides)
    quote = models_security.MintQuote(**data)
    session.add(quote)
    session.flush()
    return quote


def _make_receipt(session, order_id, **overrides):
    data = {
        "order_id": order_id,
        "network": "testnet",
        "tx_hash": uuid.uuid4().hex,
        "contract_address": "CCONTRACT",
        "function_name": "user_mint",
        "caller_address": "GCALLER",
        "amount": 10,
        "total_payment": 1000,
        "payment_token": "native",
        "treasury_address": "GTREASURY",
        "status": "pending",
        "date_created": _now(),
        "date_modified": _now(),
    }
    data.update(overrides)
    receipt = models_security.PaymentReceipt(**data)
    session.add(receipt)
    session.flush()
    return receipt


# ---------------------------------------------------------------------------
# Quotes
# ---------------------------------------------------------------------------


def test_quote_id_is_unique(db):
    user, _, invest, order = _seed(db)
    quote_id = uuid.uuid4().hex
    _make_quote(db, user.id, invest.id, order.id, quote_id=quote_id)

    with pytest.raises(IntegrityError):
        _make_quote(db, user.id, invest.id, order.id, quote_id=quote_id)


def test_quote_total_must_equal_amount_times_unit_price(db):
    user, _, invest, order = _seed(db)

    with pytest.raises(IntegrityError):
        _make_quote(db, user.id, invest.id, order.id, total_payment=999)


def test_quote_amount_must_be_positive(db):
    user, _, invest, order = _seed(db)

    with pytest.raises(IntegrityError):
        _make_quote(db, user.id, invest.id, order.id, amount=-1, total_payment=-100)


# ---------------------------------------------------------------------------
# Orders and receipts
# ---------------------------------------------------------------------------


def test_order_id_is_single_use(db):
    user, _, invest, order = _seed(db)
    order_id = order.id
    # Drop the loaded instance from the identity map so the second insert
    # reaches the database primary key instead of conflicting in memory.
    db.expunge(order)

    with pytest.raises(IntegrityError):
        _make_order(db, user.id, invest.id, id=order_id)


def test_transaction_hash_is_unique_per_network(db):
    user, _, invest, order = _seed(db)
    other_order = _make_order(db, user.id, invest.id)
    tx_hash = uuid.uuid4().hex
    _make_receipt(db, order.id, tx_hash=tx_hash)

    with pytest.raises(IntegrityError):
        _make_receipt(db, other_order.id, tx_hash=tx_hash)


def test_transaction_hash_is_scoped_to_network(db):
    user, _, invest, order = _seed(db)
    other_order = _make_order(db, user.id, invest.id)
    tx_hash = uuid.uuid4().hex
    _make_receipt(db, order.id, tx_hash=tx_hash, network="testnet")

    # The same hash on another network is a different transaction.
    _make_receipt(db, other_order.id, tx_hash=tx_hash, network="mainnet")


def test_order_has_one_payment_outcome(db):
    user, _, invest, order = _seed(db)
    _make_receipt(db, order.id)

    with pytest.raises(IntegrityError):
        _make_receipt(db, order.id, tx_hash=uuid.uuid4().hex)


def test_receipt_requires_an_existing_order(db):
    with pytest.raises(IntegrityError):
        _make_receipt(db, str(uuid.uuid4()))


# ---------------------------------------------------------------------------
# Custodial positions
# ---------------------------------------------------------------------------


def test_custodial_position_cannot_exceed_its_entitlement(db):
    user, _, invest, order = _seed(db)
    position = models_security.CustodialPosition(
        user_id=user.id,
        invest_id=invest.id,
        order_id=order.id,
        amount=10,
        available_amount=10,
        delivered_amount=1,
        status="held",
        date_created=_now(),
        date_modified=_now(),
    )
    db.add(position)

    with pytest.raises(IntegrityError):
        db.flush()


def test_custodial_position_available_cannot_be_negative(db):
    user, _, invest, order = _seed(db)
    position = models_security.CustodialPosition(
        user_id=user.id,
        invest_id=invest.id,
        order_id=order.id,
        amount=10,
        available_amount=-1,
        delivered_amount=0,
        status="held",
        date_created=_now(),
        date_modified=_now(),
    )
    db.add(position)

    with pytest.raises(IntegrityError):
        db.flush()


# ---------------------------------------------------------------------------
# Idempotency, sessions, distributions
# ---------------------------------------------------------------------------


def test_idempotency_key_is_unique(db):
    key = uuid.uuid4().hex
    db.add(models_security.IdempotencyKey(
        idempotency_key=key, command="claim", request_hash="0" * 64,
        date_created=_now(),
    ))
    db.flush()

    db.add(models_security.IdempotencyKey(
        idempotency_key=key, command="claim", request_hash="1" * 64,
        date_created=_now(),
    ))
    with pytest.raises(IntegrityError):
        db.flush()


def test_refresh_token_hash_is_unique(db):
    user, _, _, _ = _seed(db)
    refresh_hash = uuid.uuid4().hex
    db.add(models_security.UserSession(
        id=str(uuid.uuid4()), user_id=user.id, token_family=str(uuid.uuid4()),
        refresh_token_hash=refresh_hash, csrf_token_hash="c" * 64,
        is_revoked=False, date_created=_now(),
        expires_at=_now() + timedelta(days=1),
    ))
    db.flush()

    db.add(models_security.UserSession(
        id=str(uuid.uuid4()), user_id=user.id, token_family=str(uuid.uuid4()),
        refresh_token_hash=refresh_hash, csrf_token_hash="d" * 64,
        is_revoked=False, date_created=_now(),
        expires_at=_now() + timedelta(days=1),
    ))
    with pytest.raises(IntegrityError):
        db.flush()


def test_session_principal_is_not_foreign_keyed(db):
    """`user_session.user_id` is polymorphic: users or users_admins.

    The session table carries both principals and `role` says which table the id
    belongs to, so a foreign key to `users` is wrong: it rejected every admin
    session on MySQL (`scope=admin` login answered 503). Foreign keys are forced
    on here, which is the point — SQLite ignores them otherwise and would hide
    the regression.
    """
    assert db.execute(text("PRAGMA foreign_keys")).scalar() == 1
    user, admin, _, _ = _seed(db)

    user_ids = {row[0] for row in db.query(models_user.User.id).all()}
    if admin.id in user_ids:
        # A second admin is enough: users_admins ids are their own sequence.
        admin = models_user.UserAdmin(
            user=f"admin-{uuid.uuid4().hex}",
            hashed_password="not-a-real-hash",
            date_created=_now(),
        )
        db.add(admin)
        db.flush()
    assert admin.id not in user_ids

    db.add(models_security.UserSession(
        id=str(uuid.uuid4()), user_id=admin.id, role=roles.ROLE_ADMIN,
        token_family=str(uuid.uuid4()), refresh_token_hash=uuid.uuid4().hex,
        csrf_token_hash="a" * 64, is_revoked=False, date_created=_now(),
        expires_at=_now() + timedelta(days=1),
    ))
    db.flush()

    # The investor principal keeps working through the same table.
    db.add(models_security.UserSession(
        id=str(uuid.uuid4()), user_id=user.id, role=roles.ROLE_USER,
        token_family=str(uuid.uuid4()), refresh_token_hash=uuid.uuid4().hex,
        csrf_token_hash="b" * 64, is_revoked=False, date_created=_now(),
        expires_at=_now() + timedelta(days=1),
    ))
    db.flush()


def test_distribution_period_is_distributed_once(db):
    _, _, invest, _ = _seed(db)
    db.add(models_security.ProfitDistribution(
        invest_id=invest.id, period_id="2026-Q1", total_amount=100,
        status="pending", date_created=_now(), date_modified=_now(),
    ))
    db.flush()

    db.add(models_security.ProfitDistribution(
        invest_id=invest.id, period_id="2026-Q1", total_amount=100,
        status="pending", date_created=_now(), date_modified=_now(),
    ))
    with pytest.raises(IntegrityError):
        db.flush()


def test_distribution_is_period_scoped(db):
    _, _, invest, _ = _seed(db)
    db.add(models_security.ProfitDistribution(
        invest_id=invest.id, period_id="2026-Q1", total_amount=100,
        status="pending", date_created=_now(), date_modified=_now(),
    ))
    db.add(models_security.ProfitDistribution(
        invest_id=invest.id, period_id="2026-Q2", total_amount=100,
        status="pending", date_created=_now(), date_modified=_now(),
    ))
    db.flush()


# ---------------------------------------------------------------------------
# Access scope and wallet bindings
# ---------------------------------------------------------------------------


def test_project_scope_is_unique_per_admin_and_invest(db):
    _, admin, invest, _ = _seed(db)
    db.add(models_security.AdminInvestScope(
        admin_id=admin.id, invest_id=invest.id, date_created=_now(),
    ))
    db.flush()

    db.add(models_security.AdminInvestScope(
        admin_id=admin.id, invest_id=invest.id, date_created=_now(),
    ))
    with pytest.raises(IntegrityError):
        db.flush()


def test_child_requires_an_existing_parent(db):
    """A child row cannot be attached to an invest that does not exist (9.4)."""
    db.add(models_invest.InvestMedia(
        invest_id=999_999, file="orphan.png", description="orphan", is_video=False,
    ))
    with pytest.raises(IntegrityError):
        db.flush()


def test_phase_is_unique_per_invest(db):
    """`(invest_id, phase)` is the child key: two phases cannot share a name."""
    _, _, invest, _ = _seed(db)
    for _ in range(2):
        db.add(models_invest.InvestMintPhases(
            invest_id=invest.id,
            phase="private-round",
            date_start=_now(),
            date_end=_now() + timedelta(days=1),
        ))
    with pytest.raises(IntegrityError):
        db.flush()


def test_wallet_address_belongs_to_one_account(db):
    user, _, _, _ = _seed(db)
    other_user = models_user.User(
        email=f"user-{uuid.uuid4().hex}@example.com",
        hashed_password="x", is_active=True, is_promoter=False,
        date_created=_now(), date_modified=_now(),
    )
    db.add(other_user)
    db.flush()

    wallet = f"GWALLET{uuid.uuid4().hex[:8]}"
    db.add(models_security.WalletBinding(
        user_id=user.id, wallet_address=wallet, network="testnet",
        bound_at=_now(), date_created=_now(),
    ))
    db.flush()

    db.add(models_security.WalletBinding(
        user_id=other_user.id, wallet_address=wallet, network="testnet",
        bound_at=_now(), date_created=_now(),
    ))
    with pytest.raises(IntegrityError):
        db.flush()


def test_account_has_one_active_wallet(db):
    user, _, _, _ = _seed(db)
    db.add(models_security.WalletBinding(
        user_id=user.id, wallet_address=f"GWALLET{uuid.uuid4().hex[:8]}",
        network="testnet", bound_at=_now(), date_created=_now(),
    ))
    db.flush()

    db.add(models_security.WalletBinding(
        user_id=user.id, wallet_address=f"GWALLET{uuid.uuid4().hex[:8]}",
        network="testnet", bound_at=_now(), date_created=_now(),
    ))
    with pytest.raises(IntegrityError):
        db.flush()


# ---------------------------------------------------------------------------
# Migrations build the schema from scratch
# ---------------------------------------------------------------------------

SECURITY_TABLES = {
    "invest_order",
    "mint_quote",
    "payment_receipt",
    "custodial_position",
    "idempotency_key",
    "user_session",
    "admin_invest_scope",
    "wallet_binding",
    "wallet_binding_history",
    "profit_distribution",
}


def test_migrations_build_the_schema_from_scratch(tmp_path, monkeypatch):
    database_url = f"sqlite:///{tmp_path / 'fresh.db'}?check_same_thread=false"
    monkeypatch.setattr(
        app_config.settings, "SQLALCHEMY_DATABASE_URL", database_url
    )

    alembic_config = AlembicConfig(str(PROJECT_ROOT / "alembic.ini"))
    alembic_config.set_main_option(
        "script_location", str(PROJECT_ROOT / "alembic")
    )

    command.upgrade(alembic_config, "head")
    fresh_engine = create_engine(database_url)
    try:
        tables = set(inspect(fresh_engine).get_table_names())
        assert {"users", "users_admins", "invest", "alembic_version"}.issubset(tables)
        assert SECURITY_TABLES.issubset(tables)

        user_columns = {c["name"] for c in inspect(fresh_engine).get_columns("users")}
        assert "token_version" in user_columns

        admin_columns = {
            c["name"] for c in inspect(fresh_engine).get_columns("users_admins")
        }
        assert "role" in admin_columns

        invest_columns = {c["name"] for c in inspect(fresh_engine).get_columns("invest")}
        assert {"signer_public_key_hex", "wasm_hash", "deploy_claimed_at",
                "deployed_at", "deploy_failed_reason",
                "deploy_idempotency_key"}.issubset(invest_columns)

        # The session principal is polymorphic (users or users_admins): a FK to
        # `users` would reject every admin session, so the migration drops it.
        session_fks = inspect(fresh_engine).get_foreign_keys("user_session")
        assert not any("user_id" in fk["constrained_columns"] for fk in session_fks)

        # A full round trip proves the downgrade is as complete as the upgrade.
        command.downgrade(alembic_config, "base")
        remaining = set(inspect(fresh_engine).get_table_names())
        assert "alembic_version" in remaining
        assert not ({"users", "invest"} | SECURITY_TABLES) & remaining

        command.upgrade(alembic_config, "head")
        assert SECURITY_TABLES.issubset(set(inspect(fresh_engine).get_table_names()))
    finally:
        fresh_engine.dispose()
