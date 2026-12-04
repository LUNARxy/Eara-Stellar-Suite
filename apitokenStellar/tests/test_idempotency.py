"""Idempotency tests for financial commands (OpenSpec 5.3)."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError
from stellar_sdk.soroban_rpc import GetTransactionStatus

from api.v1 import roles
from api.v1.base.base_login import _create_access_token
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_security, models_user
from api.v1.services import confirmations, idempotency
from api.v1.services.idempotency import run_idempotent
from api.v1.endpoints.private import wallet as wallet_endpoint

CONTRACT = "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"
TX_HASH = "c" * 64


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _auth(user_id, role, email=None):
    claims = {"id": str(user_id), "role": role}
    if role == roles.ROLE_USER:
        claims.update({"email": email or "idem@example.com", "name": "Investor",
                       "kyc_valid": 1, "language": "es"})
    else:
        claims.update({"username": "admin"})
    return {"Authorization": f"Bearer {_create_access_token(claims, timedelta(minutes=10))}"}


@pytest.fixture
def seeded(migrated_database):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    wallet = "GAZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTHCM6"
    user = models_user.User(
        email=f"idem-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        wallet_address=wallet,
        date_created=_now(),
        date_modified=_now(),
    )
    admin = models_user.UserAdmin(
        user=f"admin-{suffix}", hashed_password="not-a-real-hash", date_created=_now()
    )
    invest = models_invest.Invest(
        slug=f"idem-{suffix}",
        is_draft=False,
        is_completed=False,
        is_paused=False,
        category_id=2,
        name="Idempotency Test",
        title="Idempotency Test",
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
    deposit = models_user.UsersInvest(
        user_id=user.id,
        num_tokens=100,
        price_token=1,
        value=100,
        type=30,  # USERS_INVEST_TYPE_DEPOSIT
        date_created=_now(),
    )
    session.add(deposit)
    session.flush()
    session.add(
        models_security.WalletBalance(user_id=user.id, balance=10000)
    )
    session.commit()

    ids = {
        "user_id": user.id,
        "admin_id": admin.id,
        "invest_id": invest.id,
        "wallet": wallet,
        "email": user.email,
        "deposit_id": deposit.id,
        "user_headers": _auth(user.id, roles.ROLE_USER, user.email),
        "admin_headers": _auth(admin.id, roles.ROLE_ADMIN),
    }
    session.close()
    yield ids

    cleanup = SessionLocal()
    cleanup.query(models_security.WalletBalance).filter(
        models_security.WalletBalance.user_id == ids["user_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_security.IdempotencyKey).filter(
        models_security.IdempotencyKey.user_id == ids["user_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_security.PaymentReceipt).filter(
        models_security.PaymentReceipt.network == "testnet"
    ).filter(
        models_security.PaymentReceipt.order_id.in_(
            [
                row[0]
                for row in cleanup.query(models_security.InvestOrder.id)
                .filter(models_security.InvestOrder.invest_id == ids["invest_id"])
                .all()
            ]
        )
    ).delete(synchronize_session=False)
    cleanup.query(models_security.MintQuote).filter(
        models_security.MintQuote.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_security.InvestOrder).filter(
        models_security.InvestOrder.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.UsersInvest).filter(
        models_user.UsersInvest.user_id == ids["user_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_invest.InvestPhaseQuota).filter(
        models_invest.InvestPhaseQuota.invest_id == ids["invest_id"]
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


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


def test_repeated_command_returns_original_and_runs_once(seeded):
    db = SessionLocal()
    calls = {"count": 0}

    def command():
        calls["count"] += 1
        return 200, {"movement": 1}

    first = run_idempotent(
        db, key="test-repeat", command="test", payload={"a": 1}, fn=command
    )
    second = run_idempotent(
        db, key="test-repeat", command="test", payload={"a": 1}, fn=command
    )

    assert first == (200, {"movement": 1}, True)
    assert second == (200, {"movement": 1}, False)
    assert calls["count"] == 1
    db.close()


def test_same_key_with_different_payload_is_rejected(seeded):
    db = SessionLocal()
    run_idempotent(
        db, key="test-mismatch", command="test", payload={"a": 1}, fn=lambda: (200, {})
    )
    with pytest.raises(Exception) as exc:
        run_idempotent(
            db,
            key="test-mismatch",
            command="test",
            payload={"a": 2},
            fn=lambda: (200, {}),
        )
    assert getattr(exc.value, "status_code", None) == 409
    db.close()


def test_in_progress_key_is_rejected(seeded):
    db = SessionLocal()
    db.add(
        models_security.IdempotencyKey(
            idempotency_key="test-in-progress",
            user_id=seeded["user_id"],
            command="test",
            request_hash=idempotency.request_hash({"a": 1}),
        )
    )
    db.commit()
    with pytest.raises(Exception) as exc:
        run_idempotent(
            db,
            key="test-in-progress",
            command="test",
            payload={"a": 1},
            fn=lambda: (200, {}),
        )
    assert getattr(exc.value, "status_code", None) == 409
    db.close()


def test_failed_command_releases_the_key(seeded):
    db = SessionLocal()

    def failing():
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        run_idempotent(
            db, key="test-release", command="test", payload={"a": 1}, fn=failing
        )

    result = run_idempotent(
        db, key="test-release", command="test", payload={"a": 1}, fn=lambda: (200, {"ok": True})
    )
    assert result == (200, {"ok": True}, True)
    db.close()


def test_unique_constraint_is_enforced(seeded):
    session_a = SessionLocal()
    session_b = SessionLocal()
    row = dict(
        idempotency_key="test-unique",
        user_id=seeded["user_id"],
        command="test",
        request_hash="0" * 64,
    )
    session_a.add(models_security.IdempotencyKey(**row))
    session_a.commit()

    session_b.add(models_security.IdempotencyKey(**row))
    with pytest.raises(IntegrityError):
        session_b.commit()
    session_b.rollback()

    session_a.close()
    session_b.close()


def test_purge_expired_keeps_live_keys(seeded):
    """H-3: expired claims are removed; a live one and a running one stay."""
    session = SessionLocal()
    try:
        now = _now()
        session.add_all(
            [
                models_security.IdempotencyKey(
                    idempotency_key="test-purge-expired",
                    command="test",
                    request_hash="0" * 64,
                    expires_at=now - timedelta(hours=1),
                ),
                models_security.IdempotencyKey(
                    idempotency_key="test-purge-live",
                    command="test",
                    request_hash="0" * 64,
                    expires_at=now + timedelta(hours=1),
                ),
            ]
        )
        session.commit()

        removed = idempotency.purge_expired(session, now=now)
        session.commit()

        assert removed == 1
        remaining = {
            row.idempotency_key
            for row in session.query(models_security.IdempotencyKey)
            .filter(models_security.IdempotencyKey.idempotency_key.like("test-purge-%"))
            .all()
        }
        assert remaining == {"test-purge-live"}
    finally:
        session.query(models_security.IdempotencyKey).filter(
            models_security.IdempotencyKey.idempotency_key.like("test-purge-%")
        ).delete(synchronize_session=False)
        session.commit()
        session.close()


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


def test_wallet_refund_is_idempotent(client, seeded, monkeypatch):
    async def no_email(*_args, **_kwargs):
        return None

    monkeypatch.setattr(wallet_endpoint.emails, "send_email_profit_claim", no_email)
    headers = {**seeded["user_headers"], "Idempotency-Key": "wallet-refund-test"}

    first = client.post("/v1/private/wallet/wallet_refund/50", headers=headers)
    second = client.post("/v1/private/wallet/wallet_refund/50", headers=headers)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["user_invest_id"] == second.json()["user_invest_id"]

    db = SessionLocal()
    balance = (
        db.query(models_security.WalletBalance)
        .filter(models_security.WalletBalance.user_id == seeded["user_id"])
        .one()
        .balance
    )
    assert balance == 5000
    claims = (
        db.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.user_id == seeded["user_id"])
        .filter(models_user.UsersInvest.type == 31)
        .all()
    )
    assert len(claims) == 1
    db.close()

    reuse = client.post(
        "/v1/private/wallet/wallet_refund/40", headers=headers
    )
    assert reuse.status_code == 409

    for bad in ("0", "-5", "nan", "inf", "abc"):
        response = client.post(
            f"/v1/private/wallet/wallet_refund/{bad}", headers=seeded["user_headers"]
        )
        assert response.status_code == 422, (bad, response.text)


def test_invest_refund_is_idempotent(client, seeded):
    db = SessionLocal()
    buy = models_user.UsersInvest(
        user_id=seeded["user_id"],
        invest_id=seeded["invest_id"],
        num_tokens=10,
        price_token=5,
        value=50,
        type=2,
        phase="round-1",
        date_created=_now(),
    )
    db.add(buy)
    db.commit()
    buy_id = buy.id
    db.close()

    headers = {**seeded["admin_headers"], "Idempotency-Key": "invest-refund-test"}
    url = (
        f"/v1/private/marketplace/user_contribution_refund/"
        f"{seeded['invest_id']}/{seeded['user_id']}/{buy_id}"
    )
    first = client.post(url, params={"num_tokens": 10}, headers=headers)
    second = client.post(url, params={"num_tokens": 10}, headers=headers)

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["user_invest_id"] == second.json()["user_invest_id"]

    db = SessionLocal()
    refunds = (
        db.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.parent_id == buy_id)
        .filter(models_user.UsersInvest.type == 40)
        .all()
    )
    assert len(refunds) == 1
    db.close()


def test_crypto_confirmation_is_idempotent(client, seeded, monkeypatch):
    db = SessionLocal()
    order = models_security.InvestOrder(
        id=str(uuid.uuid4()),
        user_id=seeded["user_id"],
        invest_id=seeded["invest_id"],
        kind="crypto",
        status="submitted",
        amount=10,
        unit_price=100,
        total_payment=1000,
        payment_token="native",
        treasury_address=seeded["wallet"],
        contract_address=CONTRACT,
        network="testnet",
        wallet_address=seeded["wallet"],
        phase="round-1",
        date_created=_now(),
        date_modified=_now(),
    )
    quote = models_security.MintQuote(
        quote_id=uuid.uuid4().hex,
        user_id=seeded["user_id"],
        invest_id=seeded["invest_id"],
        order_id=order.id,
        wallet_address=seeded["wallet"],
        amount=10,
        unit_price=100,
        total_payment=1000,
        rounding_residual=0,
        payment_token="native",
        treasury_address=seeded["wallet"],
        network="testnet",
        expires_at=_now() + timedelta(minutes=5),
        consumed_at=_now(),
        date_created=_now(),
    )
    db.add_all([order, quote])
    db.commit()
    order_id = order.id
    db.close()

    calls = {"fetch": 0}

    def not_found(_hash, **_kwargs):
        calls["fetch"] += 1
        return SimpleNamespace(
            status=GetTransactionStatus.NOT_FOUND, envelope_xdr=None
        )

    monkeypatch.setattr(confirmations, "fetch_transaction_response", not_found)

    first = client.post(
        f"/v1/private/marketplace/buy_tokens/{order_id}/confirm",
        json={"tx_hash": TX_HASH},
        headers=seeded["user_headers"],
    )
    second = client.post(
        f"/v1/private/marketplace/buy_tokens/{order_id}/confirm",
        json={"tx_hash": TX_HASH},
        headers=seeded["user_headers"],
    )

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json() == second.json()
    assert calls["fetch"] == 1

    db = SessionLocal()
    assert (
        db.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == order_id)
        .count()
        == 1
    )
    assert (
        db.query(models_security.IdempotencyKey)
        .filter(
            models_security.IdempotencyKey.idempotency_key
            == f"crypto-confirm:{order_id}:{TX_HASH}"
        )
        .count()
        == 1
    )
    db.close()
