"""One-ledger-movement regression tests per financial path (OpenSpec 5.6).

Each test drives a path twice (or through its retry) and asserts that exactly
one economic movement exists. Other paths are covered by their own suites:
crypto confirmation in `test_receipts.py`, wallet refunds/investment refunds in
`test_idempotency.py`, and distributions in `test_distributions.py`.
"""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from stellar_sdk import Keypair

from api.v1 import const, roles
from api.v1.base.base_login import _create_access_token
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_security, models_user
from api.v1.services import compliance, fiat_issuance, signed_mint

CONTRACT = "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _admin_headers(admin_id):
    token = _create_access_token(
        {"id": str(admin_id), "role": roles.ROLE_ADMIN, "username": "admin"},
        timedelta(minutes=10),
    )
    return {"Authorization": f"Bearer {token}"}


def _make_invest(session, suffix):
    invest = models_invest.Invest(
        slug=f"path-{suffix}",
        is_draft=False,
        is_completed=False,
        is_paused=False,
        category_id=2,
        name="Path Test",
        title="Path Test",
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
    session.add(invest)
    session.flush()
    return invest


def test_fiat_issuance_writes_one_position(migrated_database, monkeypatch):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    wallet = Keypair.random().public_key
    user = models_user.User(
        email=f"path-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        wallet_address=wallet,
    )
    admin = models_user.UserAdmin(
        user=f"admin-{suffix}", hashed_password="not-a-real-hash", date_created=_now()
    )
    session.add_all([user, admin])
    session.flush()
    invest = _make_invest(session, suffix)
    order = models_security.InvestOrder(
        id=str(uuid.uuid4()),
        user_id=user.id,
        invest_id=invest.id,
        kind="fiat",
        status="pending_payment",
        amount=10,
        unit_price=100,
        total_payment=1000,
        payment_token="native",
        treasury_address=Keypair.random().public_key,
        contract_address=CONTRACT,
        network="testnet",
        wallet_address=wallet,
        phase="round-1",
        proof_file="upload_files/proofs/proof.png",
        date_created=_now(),
        date_modified=_now(),
    )
    session.add(order)
    session.commit()
    ids = (user.id, admin.id, invest.id, order.id)
    session.close()

    signer = Keypair.random()
    relayer = Keypair.random()
    calls = {"invoke": 0}

    class _Vault:
        def get_invest_relayer(self, _id):
            return relayer.secret

        def get_invest_signer(self, _id):
            return signer.secret

    vault = _Vault()
    monkeypatch.setattr(fiat_issuance, "get_vault_client", lambda: vault)
    monkeypatch.setattr(signed_mint, "get_vault_client", lambda: vault)
    monkeypatch.setattr(fiat_issuance, "read_nonce_with_retries", lambda *a, **k: 7)
    monkeypatch.setattr(
        compliance, "check_compliance_with_country", lambda *a, **k: True
    )
    monkeypatch.setattr(fiat_issuance, "_require_relayer_funds", lambda *a, **k: None)

    def invoke(**_kwargs):
        calls["invoke"] += 1
        return {"status": True, "tx": "d" * 64}

    monkeypatch.setattr(fiat_issuance, "invoke_and_wait", invoke)

    first = SessionLocal()
    result = fiat_issuance.approve_and_issue(
        first, order_id=ids[3], admin_id=ids[1]
    )
    second = fiat_issuance.approve_and_issue(first, order_id=ids[3], admin_id=ids[1])
    first.close()

    assert result["status"] == "confirmed"
    assert second["status"] == "confirmed"
    assert calls["invoke"] == 1

    check = SessionLocal()
    assert (
        check.query(models_security.CustodialPosition)
        .filter(models_security.CustodialPosition.order_id == ids[3])
        .count()
        == 1
    )
    assert (
        check.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == ids[3])
        .count()
        == 1
    )
    cleanup = check
    cleanup.query(models_security.CustodialPosition).filter(
        models_security.CustodialPosition.order_id == ids[3]
    ).delete(synchronize_session=False)
    cleanup.query(models_security.PaymentReceipt).filter(
        models_security.PaymentReceipt.order_id == ids[3]
    ).delete(synchronize_session=False)
    cleanup.query(models_security.MintQuote).filter(
        models_security.MintQuote.order_id == ids[3]
    ).delete(synchronize_session=False)
    cleanup.query(models_security.IdempotencyKey).filter(
        models_security.IdempotencyKey.idempotency_key == f"fiat-issue:{ids[3]}"
    ).delete(synchronize_session=False)
    cleanup.query(models_security.InvestOrder).filter(
        models_security.InvestOrder.id == ids[3]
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


def test_wallet_validation_writes_one_received(migrated_database, client):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    user = models_user.User(
        email=f"val-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
    )
    admin = models_user.UserAdmin(
        user=f"admin-{suffix}", hashed_password="not-a-real-hash", date_created=_now()
    )
    session.add_all([user, admin])
    session.flush()
    session.add(
        models_security.WalletBalance(user_id=user.id, balance=10000)
    )
    claim = models_user.UsersInvest(
        user_id=user.id,
        num_tokens=0,
        currency="EUR",
        price_token=0,
        value=5000,
        type=const.USERS_INVEST_TYPE_DEPOSIT_CLAIM,
        date_created=_now(),
    )
    session.add(claim)
    session.flush()
    session.add(
        models_user.UserBankAccount(
            user_id=user.id,
            bic="BIC",
            iban="ES0000000000000000000000",
            bank_name="Bank",
            bank_street="Street",
            bank_cp="00000",
            bank_city="City",
            bank_short_code="ES",
            bank_account_type=1,
            status=1,
        )
    )
    session.commit()
    ids = (user.id, admin.id, claim.id)
    session.close()

    headers = {
        **_admin_headers(ids[1]),
        "Idempotency-Key": "wallet-validate-path",
    }
    url = f"/v1/private/wallet/wallet_validate_claim/{ids[2]}/{ids[0]}"
    first = client.post(url, headers=headers)
    second = client.post(url, headers=headers)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text

    check = SessionLocal()
    assert (
        check.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.user_id == ids[0])
        .filter(
            models_user.UsersInvest.type
            == const.USERS_INVEST_TYPE_DEPOSIT_RECEIVED
        )
        .count()
        == 1
    )
    cleanup = check
    cleanup.query(models_security.IdempotencyKey).filter(
        models_security.IdempotencyKey.idempotency_key == "wallet-validate-path"
    ).delete(synchronize_session=False)
    cleanup.query(models_security.WalletBalance).filter(
        models_security.WalletBalance.user_id == ids[0]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.UsersInvest).filter(
        models_user.UsersInvest.user_id == ids[0]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.UserBankAccount).filter(
        models_user.UserBankAccount.user_id == ids[0]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.User).filter(models_user.User.id == ids[0]).delete(
        synchronize_session=False
    )
    cleanup.query(models_user.UserAdmin).filter(
        models_user.UserAdmin.id == ids[1]
    ).delete(synchronize_session=False)
    cleanup.commit()
    cleanup.close()


def test_close_project_writes_one_refund(migrated_database, client, monkeypatch):
    from api.v1.endpoints.private import invest as invest_endpoint

    async def no_email(*_args, **_kwargs):
        return None

    monkeypatch.setattr(
        invest_endpoint.emails, "send_email_project_completed", no_email
    )

    session = SessionLocal()
    suffix = uuid.uuid4().hex
    user = models_user.User(
        email=f"close-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        language="es",
    )
    admin = models_user.UserAdmin(
        user=f"admin-{suffix}", hashed_password="not-a-real-hash", date_created=_now()
    )
    session.add_all([user, admin])
    session.flush()
    invest = _make_invest(session, suffix)
    session.add(
        models_user.UsersInvest(
            user_id=user.id,
            invest_id=invest.id,
            num_tokens=100,
            currency="EUR",
            price_token=100,
            value=10000,
            fees=0,
            type=const.USERS_INVEST_TYPE_BUY,
            phase="round-1",
            date_created=_now(),
        )
    )
    session.add(
        models_invest.InvestMintPhases(
            invest_id=invest.id,
            phase="round-1",
            is_private=False,
            create_active=True,
            max_tokens=100,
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
    )
    session.commit()
    ids = (user.id, admin.id, invest.id)
    session.close()

    first = client.post(
        f"/v1/private/invest/close_project/{ids[2]}",
        headers=_admin_headers(ids[1]),
    )
    assert first.status_code == 200, first.text

    # Reopen the flag to exercise the per-investor idempotency guard itself.
    session = SessionLocal()
    session.query(models_invest.Invest).filter(
        models_invest.Invest.id == ids[2]
    ).update({"is_completed": False}, synchronize_session=False)
    session.commit()
    session.close()

    second = client.post(
        f"/v1/private/invest/close_project/{ids[2]}",
        headers=_admin_headers(ids[1]),
    )
    assert second.status_code == 200, second.text

    check = SessionLocal()
    assert (
        check.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.user_id == ids[0])
        .filter(
            models_user.UsersInvest.type
            == const.USERS_INVEST_TYPE_CLOSE_PROJECT_REFUND
        )
        .count()
        == 1
    )
    cleanup = check
    cleanup.query(models_user.UsersInvest).filter(
        models_user.UsersInvest.user_id == ids[0]
    ).delete(synchronize_session=False)
    cleanup.query(models_invest.InvestMintPhases).filter(
        models_invest.InvestMintPhases.invest_id == ids[2]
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
