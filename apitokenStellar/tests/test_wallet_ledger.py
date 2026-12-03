"""Materialized wallet ledger tests (OpenSpec 5.2)."""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from api.v1.database import SessionLocal
from api.v1.models import models_security, models_user
from api.v1.services import wallet_ledger


@pytest.fixture
def user_id(migrated_database):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    user = models_user.User(
        email=f"wallet-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
    )
    session.add(user)
    session.commit()
    uid = user.id
    session.close()
    yield uid

    cleanup = SessionLocal()
    cleanup.query(models_security.WalletBalance).filter(
        models_security.WalletBalance.user_id == uid
    ).delete(synchronize_session=False)
    cleanup.query(models_user.User).filter(models_user.User.id == uid).delete(
        synchronize_session=False
    )
    cleanup.commit()
    cleanup.close()


def test_credit_and_debit(user_id):
    session = SessionLocal()
    assert wallet_ledger.credit(session, user_id, 10000) == 10000
    assert wallet_ledger.debit(session, user_id, 4000) == 6000
    session.commit()
    assert wallet_ledger.get_balance(session, user_id) == 6000
    session.close()


def test_insufficient_debit_does_not_change_balance(user_id):
    session = SessionLocal()
    wallet_ledger.credit(session, user_id, 5000)
    session.commit()

    with pytest.raises(HTTPException) as exc:
        wallet_ledger.debit(session, user_id, 5001)
    assert exc.value.status_code == 409
    session.close()

    check = SessionLocal()
    assert wallet_ledger.get_balance(check, user_id) == 5000
    check.close()


def test_concurrent_debits_cannot_overdraw(user_id):
    setup = SessionLocal()
    wallet_ledger.credit(setup, user_id, 10000)
    setup.commit()
    setup.close()

    first = SessionLocal()
    second = SessionLocal()
    wallet_ledger.debit(first, user_id, 8000)
    first.commit()
    first.close()

    with pytest.raises(HTTPException):
        wallet_ledger.debit(second, user_id, 8000)
    second.close()

    check = SessionLocal()
    assert wallet_ledger.get_balance(check, user_id) == 2000
    check.close()


def test_database_rejects_a_negative_balance(user_id):
    setup = SessionLocal()
    wallet_ledger.credit(setup, user_id, 1000)
    setup.commit()

    with pytest.raises(IntegrityError):
        setup.execute(
            text("UPDATE wallet_balance SET balance = -1 WHERE user_id = :uid"),
            {"uid": user_id},
        )
        setup.commit()
    setup.rollback()
    setup.close()

    check = SessionLocal()
    assert wallet_ledger.get_balance(check, user_id) == 1000
    check.close()
