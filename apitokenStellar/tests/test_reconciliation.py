"""Custodial reconciliation tests (OpenSpec 4.8).

Covers the verdict, the fail-closed paths, the audit chain, the persistence
(and therefore backup) of the report and the gate that blocks new positions.
On-chain balance reads are stubbed; the database state is real.
"""

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from api.v1 import roles
from api.v1.base.base_login import _create_access_token
from api.v1.database import Base, SessionLocal
from api.v1.models import models_invest, models_security, models_user
from api.v1.services import compliance, custody_reconciliation, fiat_issuance, orders, signed_mint
from api.v1.services.custody_reconciliation import (
    STATUS_INCONSISTENT,
    STATUS_OK,
    STATUS_OVER_ALLOCATED,
    STATUS_UNAVAILABLE,
    assert_invest_can_hold,
    latest_report,
    reconcile_all,
    reconcile_invest,
)
from blockchain.stellar.stellar_utils import BalanceUnavailableError
from stellar_sdk import Keypair

CONTRACT = "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _auth(user_id, role, email=None):
    claims = {"id": str(user_id), "role": role}
    if role == roles.ROLE_USER:
        claims.update({"email": email or "recon@example.com", "name": "Investor",
                       "kyc_valid": 1, "language": "es"})
    else:
        claims.update({"username": "admin"})
    return {"Authorization": f"Bearer {_create_access_token(claims, timedelta(minutes=10))}"}


@pytest.fixture
def seeded(migrated_database):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    wallet = Keypair.random().public_key
    relayer = Keypair.random().public_key

    user = models_user.User(
        email=f"recon-{suffix}@example.com",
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
        slug=f"recon-{suffix}",
        is_draft=False,
        is_completed=False,
        is_paused=False,
        category_id=2,
        name="Reconciliation Test",
        title="Reconciliation Test",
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
        max_tokens=1000,
        pay_with_eth=False,
        price_eth_wey="0",
        price_fiat=10000,  # EUR cents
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
        "wallet": wallet,
        "relayer": relayer,
        "email": user.email,
        "user_headers": _auth(user.id, roles.ROLE_USER, user.email),
        "admin_headers": _auth(admin.id, roles.ROLE_ADMIN),
    }
    session.close()
    yield ids

    cleanup = SessionLocal()
    cleanup.query(models_security.ReconciliationReport).filter(
        models_security.ReconciliationReport.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.UsersInvest).filter(
        models_user.UsersInvest.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    order_ids = [
        row[0]
        for row in cleanup.query(models_security.InvestOrder.id)
        .filter(models_security.InvestOrder.invest_id == ids["invest_id"])
        .all()
    ]
    if order_ids:
        cleanup.query(models_security.PaymentReceipt).filter(
            models_security.PaymentReceipt.order_id.in_(order_ids)
        ).delete(synchronize_session=False)
        cleanup.query(models_security.CustodialPosition).filter(
            models_security.CustodialPosition.order_id.in_(order_ids)
        ).delete(synchronize_session=False)
        cleanup.query(models_security.MintQuote).filter(
            models_security.MintQuote.order_id.in_(order_ids)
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


def _seed_position(db, seeded, *, available=100, order_status="confirmed", receipt_status="paid"):
    order = models_security.InvestOrder(
        id=str(uuid.uuid4()),
        user_id=seeded["user_id"],
        invest_id=seeded["invest_id"],
        kind="fiat",
        status=order_status,
        amount=available,
        unit_price=1,
        total_payment=available,
        payment_token="native",
        treasury_address=seeded["relayer"],
        contract_address=CONTRACT,
        network="testnet",
        wallet_address=seeded["wallet"],
        phase="round-1",
        date_created=_now(),
        date_modified=_now(),
    )
    db.add(order)
    db.flush()
    db.add(
        models_security.PaymentReceipt(
            order_id=order.id,
            network="testnet",
            tx_hash=uuid.uuid4().hex + uuid.uuid4().hex,
            contract_address=CONTRACT,
            function_name="user_mint",
            caller_address=seeded["relayer"],
            amount=available,
            total_payment=available,
            payment_token="native",
            treasury_address=seeded["relayer"],
            status=receipt_status,
            confirmed_at=_now(),
        )
    )
    db.add(
        models_security.CustodialPosition(
            user_id=seeded["user_id"],
            invest_id=seeded["invest_id"],
            order_id=order.id,
            amount=available,
            available_amount=available,
            delivered_amount=0,
            status="held",
        )
    )
    db.commit()
    order_id = order.id
    return order_id


@pytest.fixture
def custody(seeded, monkeypatch):
    monkeypatch.setattr(
        custody_reconciliation,
        "get_vault_client",
        lambda: SimpleNamespace(
            get_invest_relayer_address=lambda _id: seeded["relayer"]
        ),
    )
    db = SessionLocal()
    order_id = _seed_position(db, seeded)
    db.close()
    return {**seeded, "order_id": order_id}


def _set_balance(monkeypatch, value):
    if isinstance(value, Exception):
        def failing(*_args, **_kwargs):
            raise value

        monkeypatch.setattr(
            custody_reconciliation, "get_token_balance_strict", failing
        )
    else:
        monkeypatch.setattr(
            custody_reconciliation, "get_token_balance_strict", lambda *a, **k: value
        )


# ---------------------------------------------------------------------------
# Verdicts and gate
# ---------------------------------------------------------------------------


def test_reconcile_reports_ok_and_persists(custody, monkeypatch):
    _set_balance(monkeypatch, 100)
    db = SessionLocal()
    report = reconcile_invest(db, custody["invest_id"])
    db.commit()

    assert report.status == STATUS_OK
    assert report.available_total == 100
    assert report.treasury_balance == 100
    assert report.orphaned_positions == 0
    assert json.loads(report.details)["difference"] == 0

    stored = latest_report(db, custody["invest_id"])
    assert stored.id == report.id
    db.close()


def test_over_allocated_fixture_is_reported_and_blocks(custody, monkeypatch):
    _set_balance(monkeypatch, 50)
    db = SessionLocal()
    report = reconcile_invest(db, custody["invest_id"])
    db.commit()

    assert report.status == STATUS_OVER_ALLOCATED
    with pytest.raises(Exception) as exc:
        assert_invest_can_hold(db, custody["invest_id"])
    assert getattr(exc.value, "status_code", None) == 409
    db.close()


def test_balance_read_failure_is_unavailable_and_blocks(custody, monkeypatch):
    _set_balance(monkeypatch, BalanceUnavailableError("rpc down"))
    db = SessionLocal()
    report = reconcile_invest(db, custody["invest_id"])
    db.commit()

    assert report.status == STATUS_UNAVAILABLE
    assert report.treasury_balance is None
    with pytest.raises(Exception) as exc:
        assert_invest_can_hold(db, custody["invest_id"])
    assert getattr(exc.value, "status_code", None) == 409
    db.close()


def test_orphaned_position_is_inconsistent_and_blocks(custody, monkeypatch):
    _set_balance(monkeypatch, 1000)
    db = SessionLocal()
    receipt = (
        db.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == custody["order_id"])
        .one()
    )
    receipt.status = "failed"
    db.commit()

    report = reconcile_invest(db, custody["invest_id"])
    db.commit()

    assert report.status == STATUS_INCONSISTENT
    assert report.orphaned_positions == 1
    with pytest.raises(Exception) as exc:
        assert_invest_can_hold(db, custody["invest_id"])
    assert getattr(exc.value, "status_code", None) == 409
    db.close()


def test_gate_allows_no_report_and_ok_report(seeded):
    db = SessionLocal()
    assert_invest_can_hold(db, seeded["invest_id"])

    db.add(
        models_security.ReconciliationReport(
            invest_id=seeded["invest_id"],
            network="testnet",
            contract_address=CONTRACT,
            treasury_address=seeded["relayer"],
            available_total=0,
            treasury_balance=0,
            orphaned_positions=0,
            status=STATUS_OK,
            checked_at=_now(),
        )
    )
    db.commit()
    assert_invest_can_hold(db, seeded["invest_id"])
    db.close()


def test_job_is_idempotent(custody, monkeypatch):
    _set_balance(monkeypatch, 100)
    db = SessionLocal()
    first = [r.status for r in reconcile_all(db)]
    db.commit()
    positions_before = db.query(models_security.CustodialPosition).count()
    orders_before = db.query(models_security.InvestOrder).count()
    receipts_before = db.query(models_security.PaymentReceipt).count()

    second = [r.status for r in reconcile_all(db)]
    db.commit()

    assert first == second == [STATUS_OK]
    assert db.query(models_security.CustodialPosition).count() == positions_before
    assert db.query(models_security.InvestOrder).count() == orders_before
    assert db.query(models_security.PaymentReceipt).count() == receipts_before
    assert (
        db.query(models_security.ReconciliationReport)
        .filter(models_security.ReconciliationReport.invest_id == custody["invest_id"])
        .count()
        == 2
    )
    db.close()


# ---------------------------------------------------------------------------
# Blocking new custodial positions
# ---------------------------------------------------------------------------


def _fiat_stubs(seeded, monkeypatch):
    signer = Keypair.random()
    relayer = Keypair.random()
    calls = {"invoke": []}

    class _Vault:
        def get_invest_relayer_address(self, _id):
            return seeded["relayer"]

        def get_invest_relayer(self, _id):
            return relayer.secret

        def get_invest_signer(self, _id):
            return signer.secret

    vault = _Vault()
    monkeypatch.setattr(orders, "get_vault_client", lambda: vault)
    monkeypatch.setattr(fiat_issuance, "get_vault_client", lambda: vault)
    monkeypatch.setattr(signed_mint, "get_vault_client", lambda: vault)
    monkeypatch.setattr(custody_reconciliation, "get_vault_client", lambda: vault)
    monkeypatch.setattr(
        "api.v1.services.pricing.get_api_crypto_fiat_price", lambda *a, **k: 1.0
    )
    monkeypatch.setattr(signed_mint, "get_user_nonce_strict", lambda *a, **k: 7)
    monkeypatch.setattr(fiat_issuance, "read_nonce_with_retries", lambda *a, **k: 7)
    monkeypatch.setattr(
        compliance, "check_compliance_with_country", lambda *a, **k: True
    )
    monkeypatch.setattr(fiat_issuance, "_require_relayer_funds", lambda *a, **k: None)
    monkeypatch.setattr(
        orders, "_create_file_in_folder", lambda **kwargs: "proof.png"
    )
    monkeypatch.setattr(
        fiat_issuance,
        "invoke_and_wait",
        lambda **kw: (calls["invoke"].append(kw) or {"status": True, "tx": "b" * 64}),
    )
    return calls


def _pending_fiat_order(db, seeded):
    order, _ = orders.create_order(
        db,
        user_id=seeded["user_id"],
        invest_id=seeded["invest_id"],
        num_tokens=10,
        kind=orders.FIAT_KIND,
    )
    order.proof_file = "upload_files/proofs/proof.png"
    db.commit()
    return order.id


def test_over_allocated_report_blocks_new_positions(
    client, custody, seeded, monkeypatch
):
    _set_balance(monkeypatch, 1)
    calls = _fiat_stubs(custody, monkeypatch)

    db = SessionLocal()
    report = reconcile_invest(db, custody["invest_id"])
    db.commit()
    assert report.status == STATUS_OVER_ALLOCATED
    order_id = _pending_fiat_order(db, custody)
    db.close()

    response = client.post(
        f"/v1/private/marketplace/buy_tokens/{order_id}/approve",
        headers=custody["admin_headers"],
    )

    assert response.status_code == 409
    assert calls["invoke"] == []
    check = SessionLocal()
    assert (
        check.query(models_security.CustodialPosition)
        .filter(models_security.CustodialPosition.order_id == order_id)
        .count()
        == 0
    )
    check.close()


def test_ok_report_allows_new_positions(client, seeded, monkeypatch):
    _set_balance(monkeypatch, 1000)
    calls = _fiat_stubs(seeded, monkeypatch)

    db = SessionLocal()
    report = reconcile_invest(db, seeded["invest_id"])
    db.commit()
    assert report.status == STATUS_OK
    order_id = _pending_fiat_order(db, seeded)
    db.close()

    response = client.post(
        f"/v1/private/marketplace/buy_tokens/{order_id}/approve",
        headers=seeded["admin_headers"],
    )

    assert response.status_code == 200, response.text
    assert len(calls["invoke"]) == 1
    check = SessionLocal()
    assert (
        check.query(models_security.CustodialPosition)
        .filter(models_security.CustodialPosition.order_id == order_id)
        .count()
        == 1
    )
    check.close()


# ---------------------------------------------------------------------------
# Audit trail and backup coverage
# ---------------------------------------------------------------------------


def test_positions_have_the_ledger_audit_chain(custody):
    db = SessionLocal()
    positions = (
        db.query(models_security.CustodialPosition)
        .filter(models_security.CustodialPosition.invest_id == custody["invest_id"])
        .all()
    )
    assert positions
    for position in positions:
        receipt = (
            db.query(models_security.PaymentReceipt)
            .filter(models_security.PaymentReceipt.order_id == position.order_id)
            .one()
        )
        order = db.get(models_security.InvestOrder, position.order_id)
        assert receipt.status == "paid"
        assert order.status == "confirmed"
    db.close()


def test_ledger_tables_are_in_the_backed_up_schema(custody, monkeypatch):
    """Custody, receipts, orders and the report share the application schema.

    There is no backup script in the repository to execute; what can be
    verified is that every custodial table lives in `Base.metadata`, so a
    full-database backup captures them together, and that the report is a
    database row rather than a file.
    """
    expected = {
        "custodial_position",
        "payment_receipt",
        "invest_order",
        "reconciliation_report",
    }
    assert expected.issubset(set(Base.metadata.tables))

    _set_balance(monkeypatch, 100)
    db = SessionLocal()
    report = reconcile_invest(db, custody["invest_id"])
    db.commit()
    assert isinstance(report.id, int)
    assert db.get(models_security.ReconciliationReport, report.id) is not None
    db.close()


# ---------------------------------------------------------------------------
# Runnable command
# ---------------------------------------------------------------------------


def test_cli_reports_ok_and_fails_closed(custody, monkeypatch):
    from process import reconcile_custody as cli

    def report(status):
        return SimpleNamespace(
            invest_id=1,
            status=status,
            available_total=0,
            treasury_balance=0,
            orphaned_positions=0,
            checked_at=_now(),
        )

    monkeypatch.setattr(cli, "reconcile_all", lambda db: [report(STATUS_OK)])
    assert cli.main() == 0

    monkeypatch.setattr(
        cli, "reconcile_all", lambda db: [report(STATUS_OVER_ALLOCATED)]
    )
    assert cli.main() == 2

    def broken(_db):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(cli, "reconcile_all", broken)
    assert cli.main() == 1
