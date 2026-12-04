"""Custodial delivery from the investment treasury (OpenSpec PL-07, D-01).

The treasury and compliance calls are stubbed at the service boundary; the
ledger, wallet binding, audit row and status machine are real database state.
"""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from stellar_sdk import Keypair

from api.v1 import roles
from api.v1.base.base_login import _create_access_token
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_security, models_user
from api.v1.services import compliance, custodial_delivery
from api.v1.services.custodial_delivery import deliver_position

CONTRACT = "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"
POSITION_AMOUNT = 100
DELIVER_URL = "/v1/private/marketplace/custodial_positions/{position_id}/deliver"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _auth(user_id, role, username=None):
    claims = {"id": str(user_id), "role": role, "username": username or "admin"}
    return {"Authorization": f"Bearer {_create_access_token(claims, timedelta(minutes=10))}"}


@pytest.fixture
def seeded(migrated_database):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    wallet = Keypair.random().public_key

    user = models_user.User(
        email=f"deliver-{suffix}@example.com",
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
        slug=f"deliver-{suffix}",
        is_draft=False,
        is_completed=False,
        is_paused=False,
        category_id=2,
        name="Delivery Test",
        title="Delivery Test",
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
        "admin_headers": _auth(admin.id, roles.ROLE_ADMIN),
    }
    session.close()
    yield ids

    cleanup = SessionLocal()
    cleanup.query(models_security.CustodialDelivery).filter(
        models_security.CustodialDelivery.position_id == ids["position_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_security.IdempotencyKey).filter(
        models_security.IdempotencyKey.idempotency_key.like(
            f"custodial-delivery:{ids['position_id']}:%"
        )
    ).delete(synchronize_session=False)
    cleanup.query(models_security.IdempotencyKey).filter(
        models_security.IdempotencyKey.idempotency_key.like("deliver-test-%")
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
    cleanup.query(models_security.WalletBindingHistory).filter(
        models_security.WalletBindingHistory.user_id == ids["user_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_security.WalletBinding).filter(
        models_security.WalletBinding.user_id == ids["user_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_security.AdminInvestScope).filter(
        models_security.AdminInvestScope.admin_id == ids["admin_id"]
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


@pytest.fixture
def stubs(seeded, monkeypatch):
    relayer = Keypair.random()
    calls = {"invoke": []}
    vault = SimpleNamespace(
        get_invest_relayer=lambda _id: relayer.secret,
        get_invest_relayer_address=lambda _id: relayer.public_key,
    )
    monkeypatch.setattr(custodial_delivery, "get_vault_client", lambda: vault)
    monkeypatch.setattr(custodial_delivery, "_require_relayer_funds", lambda *a, **k: None)
    monkeypatch.setattr(
        compliance, "check_compliance_with_country", lambda *a, **k: True
    )

    def invoke(**kwargs):
        calls["invoke"].append(kwargs)
        return {"status": True, "tx": uuid.uuid4().hex + uuid.uuid4().hex}

    monkeypatch.setattr(custodial_delivery, "invoke_and_wait", invoke)
    return {**seeded, "calls": calls, "relayer": relayer, "invoke": invoke}


def _deliver(client, seeded, amount, headers=None, key="auto"):
    """POST a delivery. `key` defaults to a fresh key: the header is required."""
    request_headers = dict(headers or seeded["admin_headers"])
    if key == "auto":
        key = f"deliver-test-{uuid.uuid4().hex}"
    if key:
        request_headers["Idempotency-Key"] = key
    return client.post(
        DELIVER_URL.format(position_id=seeded["position_id"]),
        json={"amount": amount},
        headers=request_headers,
    )


def _position(position_id):
    session = SessionLocal()
    try:
        return session.get(models_security.CustodialPosition, position_id)
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Full and partial delivery
# ---------------------------------------------------------------------------


def test_full_delivery_moves_the_ledger_and_records_the_transaction(client, stubs):
    response = _deliver(client, stubs, POSITION_AMOUNT)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available_amount"] == 0
    assert body["delivered_amount"] == POSITION_AMOUNT
    assert body["status"] == "delivered"
    assert body["treasury"] == stubs["relayer"].public_key
    assert body["wallet"] == stubs["wallet"]
    assert body["tx_hash"]

    assert len(stubs["calls"]["invoke"]) == 1
    call = stubs["calls"]["invoke"][0]
    assert call["function_name"] == "transfer"
    assert call["contract_id"] == CONTRACT
    assert call["secret_key"] == stubs["relayer"].secret

    session = SessionLocal()
    try:
        delivery = (
            session.query(models_security.CustodialDelivery)
            .filter(
                models_security.CustodialDelivery.position_id
                == stubs["position_id"]
            )
            .one()
        )
        assert delivery.amount == POSITION_AMOUNT
        assert delivery.tx_hash == body["tx_hash"]
        assert delivery.wallet_address == stubs["wallet"]
        assert delivery.treasury_address == stubs["relayer"].public_key
    finally:
        session.close()


def test_partial_delivery_keeps_the_position_held(client, stubs):
    response = _deliver(client, stubs, 40)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available_amount"] == 60
    assert body["delivered_amount"] == 40
    assert body["status"] == "held"


def test_delivery_uses_the_current_wallet_after_rebinding(client, stubs):
    new_wallet = Keypair.random().public_key
    session = SessionLocal()
    try:
        binding = (
            session.query(models_security.WalletBinding)
            .filter(models_security.WalletBinding.user_id == stubs["user_id"])
            .one()
        )
        binding.wallet_address = new_wallet
        user = session.get(models_user.User, stubs["user_id"])
        user.wallet_address = new_wallet
        session.commit()
    finally:
        session.close()

    response = _deliver(client, stubs, 10)

    assert response.status_code == 200, response.text
    assert response.json()["wallet"] == new_wallet


def test_rebind_between_claim_and_signing_aborts_without_signing(
    client, stubs, monkeypatch
):
    """M-3: the binding is re-read under a lock right before the transfer."""
    original_claim = custodial_delivery._claim_delivering
    new_wallet = Keypair.random().public_key

    def claim_then_rebind(db, position_id, amount):
        original_claim(db, position_id, amount)
        session = SessionLocal()
        try:
            binding = (
                session.query(models_security.WalletBinding)
                .filter(models_security.WalletBinding.user_id == stubs["user_id"])
                .one()
            )
            binding.wallet_address = new_wallet
            session.get(models_user.User, stubs["user_id"]).wallet_address = new_wallet
            session.commit()
        finally:
            session.close()

    monkeypatch.setattr(custodial_delivery, "_claim_delivering", claim_then_rebind)

    response = _deliver(client, stubs, 10)

    assert response.status_code == 409, response.text
    assert "changed during delivery" in response.text
    assert stubs["calls"]["invoke"] == []
    position = _position(stubs["position_id"])
    assert position.status == "held"
    assert position.available_amount == POSITION_AMOUNT
    assert position.delivered_amount == 0


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


def test_repeated_submit_with_the_same_key_delivers_once(client, stubs):
    first = _deliver(client, stubs, 30, key="deliver-test-key")
    second = _deliver(client, stubs, 30, key="deliver-test-key")

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert second.json()["tx_hash"] == first.json()["tx_hash"]
    assert len(stubs["calls"]["invoke"]) == 1

    position = _position(stubs["position_id"])
    assert position.available_amount == 70
    assert position.delivered_amount == 30


def test_two_partial_deliveries_of_the_same_amount_each_run_with_their_own_key(
    client, stubs
):
    """H-3: `position_id + amount` is not a request identity.

    Two legitimate partial deliveries of 25 must both transfer. The removed
    derived default made the second one replay the first response, and a request
    without a key is now a `400` instead (see the test below).
    """
    first = _deliver(client, stubs, 25, key="deliver-test-partial-1")
    second = _deliver(client, stubs, 25, key="deliver-test-partial-2")

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["tx_hash"] != second.json()["tx_hash"]
    assert len(stubs["calls"]["invoke"]) == 2

    position = _position(stubs["position_id"])
    assert position.available_amount == POSITION_AMOUNT - 50
    assert position.delivered_amount == 50


def test_missing_idempotency_key_is_rejected(client, stubs):
    response = _deliver(client, stubs, 10, key=None)

    assert response.status_code == 400
    assert "Idempotency-Key" in response.text
    assert stubs["calls"]["invoke"] == []
    position = _position(stubs["position_id"])
    assert position.status == "held"
    assert position.available_amount == POSITION_AMOUNT


def test_same_key_with_a_different_amount_is_refused(client, stubs):
    assert _deliver(client, stubs, 10, key="deliver-test-fixed").status_code == 200
    response = _deliver(client, stubs, 20, key="deliver-test-fixed")

    assert response.status_code == 409
    assert len(stubs["calls"]["invoke"]) == 1


def test_a_reused_transaction_hash_is_not_debited_twice(
    client, stubs, monkeypatch
):
    fixed = "d" * 64
    monkeypatch.setattr(
        custodial_delivery,
        "invoke_and_wait",
        lambda **kwargs: {"status": True, "tx": fixed},
    )

    first = _deliver(client, stubs, 30)
    assert first.status_code == 200, first.text

    second = _deliver(client, stubs, 10)
    assert second.status_code == 409
    assert "already recorded" in second.text

    position = _position(stubs["position_id"])
    # The second debit rolled back with the duplicate audit row; the position
    # stays claimed because the transaction it refused to record may have moved
    # tokens on-chain.
    assert position.available_amount == 70
    assert position.delivered_amount == 30
    assert position.status == "delivering"


class _FakeMysqlError:
    """Minimal stand-in for pymysql's error object: `args[0]` is the errno.

    pymysql 1.4 does not expose an `errno` attribute, so the helper must read
    the first positional argument.
    """

    def __init__(self, errno, text):
        self.args = (errno, text)

    def __str__(self):
        return f"({self.args[0]}, {self.args[1]!r})"


def _integrity(errno, text="some failing statement with parameters"):
    return IntegrityError(
        "UPDATE custodial_position SET amount = %s", {"amount": 1}, _FakeMysqlError(errno, text)
    )


def test_only_a_duplicate_key_is_treated_as_a_replay():
    """L-1: a foreign-key or check failure is not "already recorded"."""
    assert custodial_delivery.is_duplicate_delivery(_integrity(1062, "Duplicate entry"))
    assert not custodial_delivery.is_duplicate_delivery(_integrity(1452))
    assert not custodial_delivery.is_duplicate_delivery(_integrity(3819))
    assert custodial_delivery._integrity_error_code(_integrity(1452)) == "mysql:1452"


def test_sqlite_unique_violation_is_a_replay_and_nothing_else_is():
    unique = IntegrityError(
        "INSERT INTO custodial_delivery", {},
        __import__("sqlite3").IntegrityError("UNIQUE constraint failed: custodial_delivery.tx_hash"),
    )
    fk = IntegrityError(
        "INSERT INTO custodial_delivery", {},
        __import__("sqlite3").IntegrityError("FOREIGN KEY constraint failed"),
    )
    assert custodial_delivery.is_duplicate_delivery(unique)
    assert not custodial_delivery.is_duplicate_delivery(fk)


def test_one_transaction_hash_cannot_be_recorded_twice(stubs):
    session = SessionLocal()
    try:
        for _ in range(2):
            session.add(
                models_security.CustodialDelivery(
                    position_id=stubs["position_id"],
                    order_id=stubs["order_id"],
                    invest_id=stubs["invest_id"],
                    user_id=stubs["user_id"],
                    admin_id=stubs["admin_id"],
                    amount=1,
                    treasury_address="GTREASURY",
                    wallet_address=stubs["wallet"],
                    network="testnet",
                    tx_hash="c" * 64,
                    date_created=_now(),
                )
            )
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                break
        else:  # pragma: no cover - the loop always breaks
            pytest.fail("a duplicate transaction hash was accepted")
        assert (
            session.query(models_security.CustodialDelivery)
            .filter(models_security.CustodialDelivery.tx_hash == "c" * 64)
            .count()
            == 1
        )
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Amount validation and state checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("amount", [0, -1])
def test_non_positive_amount_is_rejected(client, stubs, amount):
    response = _deliver(client, stubs, amount)

    assert response.status_code == 422
    assert stubs["calls"]["invoke"] == []


def test_amount_above_available_is_rejected(client, stubs):
    response = _deliver(client, stubs, POSITION_AMOUNT + 1)

    assert response.status_code == 409
    assert stubs["calls"]["invoke"] == []
    position = _position(stubs["position_id"])
    assert position.available_amount == POSITION_AMOUNT
    assert position.delivered_amount == 0


def test_empty_position_is_rejected(client, stubs):
    session = SessionLocal()
    try:
        position = session.get(models_security.CustodialPosition, stubs["position_id"])
        position.available_amount = 0
        position.delivered_amount = POSITION_AMOUNT
        position.status = "delivered"
        session.commit()
    finally:
        session.close()

    response = _deliver(client, stubs, 1)

    assert response.status_code == 409
    assert stubs["calls"]["invoke"] == []


def test_unconfirmed_order_is_rejected(client, stubs):
    session = SessionLocal()
    try:
        order = session.get(models_security.InvestOrder, stubs["order_id"])
        order.status = "approved"
        session.commit()
    finally:
        session.close()

    response = _deliver(client, stubs, 10)

    assert response.status_code == 409
    assert "not confirmed" in response.text
    assert stubs["calls"]["invoke"] == []


def test_unpaid_receipt_is_rejected(client, stubs):
    session = SessionLocal()
    try:
        receipt = (
            session.query(models_security.PaymentReceipt)
            .filter(models_security.PaymentReceipt.order_id == stubs["order_id"])
            .one()
        )
        receipt.status = "failed"
        session.commit()
    finally:
        session.close()

    response = _deliver(client, stubs, 10)

    assert response.status_code == 409
    assert "not paid" in response.text
    assert stubs["calls"]["invoke"] == []


def test_position_that_disagrees_with_its_order_is_rejected(client, stubs):
    session = SessionLocal()
    try:
        order = session.get(models_security.InvestOrder, stubs["order_id"])
        order.amount = POSITION_AMOUNT + 1
        order.total_payment = POSITION_AMOUNT + 1
        session.commit()
    finally:
        session.close()

    response = _deliver(client, stubs, 10)

    assert response.status_code == 409
    assert "does not match its order" in response.text
    assert stubs["calls"]["invoke"] == []


# ---------------------------------------------------------------------------
# Wallet binding
# ---------------------------------------------------------------------------


def test_investor_without_a_binding_is_rejected(client, stubs):
    session = SessionLocal()
    try:
        session.query(models_security.WalletBinding).filter(
            models_security.WalletBinding.user_id == stubs["user_id"]
        ).delete(synchronize_session=False)
        session.commit()
    finally:
        session.close()

    response = _deliver(client, stubs, 10)

    assert response.status_code == 409
    assert "wallet binding" in response.text
    assert stubs["calls"]["invoke"] == []


def test_binding_that_disagrees_with_the_account_is_rejected(client, stubs):
    session = SessionLocal()
    try:
        user = session.get(models_user.User, stubs["user_id"])
        user.wallet_address = Keypair.random().public_key
        session.commit()
    finally:
        session.close()

    response = _deliver(client, stubs, 10)

    assert response.status_code == 409
    assert "does not match the current wallet" in response.text
    assert stubs["calls"]["invoke"] == []


def test_unfunded_treasury_is_rejected_before_signing(client, stubs, monkeypatch):
    def unfunded(_address):
        raise HTTPException(
            status_code=409,
            detail="server.Invest relayer account is not funded on the network",
        )

    monkeypatch.setattr(custodial_delivery, "_require_relayer_funds", unfunded)

    response = _deliver(client, stubs, 10)

    assert response.status_code == 409
    assert stubs["calls"]["invoke"] == []
    position = _position(stubs["position_id"])
    assert position.status == "held"
    assert position.available_amount == POSITION_AMOUNT


# ---------------------------------------------------------------------------
# Compliance and on-chain failures
# ---------------------------------------------------------------------------


def test_non_compliant_recipient_is_refused_before_signing(client, stubs, monkeypatch):
    monkeypatch.setattr(
        compliance, "check_compliance_with_country", lambda *a, **k: False
    )

    response = _deliver(client, stubs, 10)

    assert response.status_code == 403
    assert stubs["calls"]["invoke"] == []
    position = _position(stubs["position_id"])
    assert position.status == "held"
    assert position.available_amount == POSITION_AMOUNT


def _set_order_country(order_id, country):
    session = SessionLocal()
    try:
        order = session.get(models_security.InvestOrder, order_id)
        order.country = country
        session.commit()
    finally:
        session.close()


def test_recipient_approved_for_another_country_is_refused(client, stubs, monkeypatch):
    """M-2: the order's country is the expected record country."""
    _set_order_country(stubs["order_id"], "ES")
    monkeypatch.setattr(
        compliance, "get_compliance_record", lambda *a, **k: {"country_code": "AR"}
    )

    response = _deliver(client, stubs, 10)

    assert response.status_code == 403
    assert stubs["calls"]["invoke"] == []
    position = _position(stubs["position_id"])
    assert position.status == "held"
    assert position.available_amount == POSITION_AMOUNT


def test_recipient_approved_for_the_order_country_is_delivered(
    client, stubs, monkeypatch
):
    _set_order_country(stubs["order_id"], "es")
    monkeypatch.setattr(
        compliance, "get_compliance_record", lambda *a, **k: {"country_code": "ES"}
    )

    response = _deliver(client, stubs, 10)

    assert response.status_code == 200, response.text
    assert len(stubs["calls"]["invoke"]) == 1


def test_compliance_outage_fails_closed(client, stubs, monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("registry unreachable")

    monkeypatch.setattr(compliance, "check_compliance_with_country", broken)

    response = _deliver(client, stubs, 10)

    assert response.status_code == 503
    assert stubs["calls"]["invoke"] == []
    position = _position(stubs["position_id"])
    assert position.status == "held"
    assert position.available_amount == POSITION_AMOUNT


def test_on_chain_failure_does_not_debit_the_ledger(client, stubs, monkeypatch):
    monkeypatch.setattr(
        custodial_delivery,
        "invoke_and_wait",
        lambda **kwargs: {"status": False, "message": "transfer failed"},
    )

    response = _deliver(client, stubs, 10)

    assert response.status_code == 502
    position = _position(stubs["position_id"])
    assert position.status == "held"
    assert position.available_amount == POSITION_AMOUNT
    assert position.delivered_amount == 0

    session = SessionLocal()
    try:
        assert (
            session.query(models_security.CustodialDelivery)
            .filter(
                models_security.CustodialDelivery.position_id
                == stubs["position_id"]
            )
            .count()
            == 0
        )
    finally:
        session.close()


def test_unknown_submission_outcome_keeps_the_lock_and_does_not_debit(
    client, stubs, monkeypatch
):
    def broken(**_kwargs):
        raise RuntimeError("rpc timeout")

    monkeypatch.setattr(custodial_delivery, "invoke_and_wait", broken)

    response = _deliver(client, stubs, 10)

    assert response.status_code == 503
    position = _position(stubs["position_id"])
    # Fail closed: a retry could transfer twice, so the position stays claimed.
    assert position.status == "delivering"
    assert position.available_amount == POSITION_AMOUNT
    assert position.delivered_amount == 0


# ---------------------------------------------------------------------------
# Concurrency and scope
# ---------------------------------------------------------------------------


def test_claim_is_single_flight(stubs):
    first = SessionLocal()
    second = SessionLocal()
    try:
        custodial_delivery._claim_delivering(
            first, stubs["position_id"], 10
        )
        with pytest.raises(HTTPException) as exc:
            custodial_delivery._claim_delivering(
                second, stubs["position_id"], 10
            )
        assert exc.value.status_code == 409
        assert _position(stubs["position_id"]).status == "delivering"
    finally:
        first.close()
        second.close()


def test_second_delivery_while_one_is_in_flight_is_rejected(client, stubs):
    session = SessionLocal()
    try:
        custodial_delivery._claim_delivering(session, stubs["position_id"], 10)
    finally:
        session.close()

    response = _deliver(client, stubs, 10)

    assert response.status_code == 409
    assert "already in progress" in response.text
    assert stubs["calls"]["invoke"] == []


def test_project_admin_outside_the_invest_scope_is_refused(client, stubs):
    session = SessionLocal()
    try:
        scoped = models_user.UserAdmin(
            user=f"scoped-{uuid.uuid4().hex}",
            hashed_password="not-a-real-hash",
            role=roles.ROLE_PROJECT_ADMIN,
            date_created=_now(),
        )
        session.add(scoped)
        session.commit()
        scoped_id, scoped_user = scoped.id, scoped.user
    finally:
        session.close()

    headers = _auth(scoped_id, roles.ROLE_ADMIN, username=scoped_user)
    try:
        denied = _deliver(client, stubs, 10, headers=headers)
        assert denied.status_code == 404, denied.text
        assert stubs["calls"]["invoke"] == []

        session = SessionLocal()
        try:
            session.add(
                models_security.AdminInvestScope(
                    admin_id=scoped_id,
                    invest_id=stubs["invest_id"],
                    date_created=_now(),
                )
            )
            session.commit()
        finally:
            session.close()

        allowed = _deliver(client, stubs, 10, headers=headers)
        assert allowed.status_code == 200, allowed.text
    finally:
        session = SessionLocal()
        try:
            session.query(models_security.AdminInvestScope).filter(
                models_security.AdminInvestScope.admin_id == scoped_id
            ).delete(synchronize_session=False)
            session.query(models_user.UserAdmin).filter(
                models_user.UserAdmin.id == scoped_id
            ).delete(synchronize_session=False)
            session.commit()
        finally:
            session.close()


def test_service_rejects_a_non_positive_amount_directly(stubs):
    session = SessionLocal()
    try:
        with pytest.raises(HTTPException) as exc:
            deliver_position(
                session,
                position_id=stubs["position_id"],
                amount=0,
                admin_id=stubs["admin_id"],
                idempotency_key="deliver-test-service-amount",
            )
        assert exc.value.status_code == 422
    finally:
        session.close()


def test_service_requires_an_idempotency_key(stubs):
    session = SessionLocal()
    try:
        with pytest.raises(HTTPException) as exc:
            deliver_position(
                session,
                position_id=stubs["position_id"],
                amount=1,
                admin_id=stubs["admin_id"],
            )
        assert exc.value.status_code == 400
        assert "Idempotency-Key" in exc.value.detail
    finally:
        session.close()
