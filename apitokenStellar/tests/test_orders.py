"""Purchase flow tests for OpenSpec 4.1, 4.2 and 4.3.

Fiat: `pending_payment -> approved -> confirmed`, proof required, issued by a
tag-1 `user_mint` with the investment relayer as caller. Crypto: tag-2
self-service signature with the investor wallet as caller and no custodial
position. On-chain calls, Vault and the price feed are stubbed; the state
machine, the signature bytes and the database records are real.
"""

import io
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image
from stellar_sdk import Keypair

from api.v1 import roles
from api.v1.base.base_login import _create_access_token
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_security, models_user
from api.v1.services import compliance, fiat_issuance, orders, signed_mint
from api.v1.services.quotes import create_quote
from blockchain.stellar.mint_preimage import (
    FUNCTION_USER_MINT,
    FUNCTION_USER_MINT_WITH_TOKEN,
    MINT_PREIMAGE_V2_CUSTODIAL_LEN,
    MINT_PREIMAGE_V2_PAYMENT_LEN,
    build_mint_preimage_v2,
    mint_preimage_v2_hash,
    raw_account_id,
    raw_contract_id,
)

CONTRACT = "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _auth(user_id, role, email=None):
    claims = {"id": str(user_id), "role": role}
    if role == roles.ROLE_USER:
        claims.update({"email": email or "investor@example.com", "name": "Investor",
                       "kyc_valid": 1, "language": "es"})
    else:
        claims.update({"username": "admin"})
    token = _create_access_token(claims, timedelta(minutes=10))
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def seeded(migrated_database):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    wallet = Keypair.random().public_key

    user = models_user.User(
        email=f"order-{suffix}@example.com",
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
        slug=f"order-{suffix}",
        is_draft=False,
        is_completed=False,
        is_paused=False,
        category_id=2,
        name="Order Test",
        title="Order Test",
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
        "email": user.email,
    }
    session.close()

    yield ids

    cleanup = SessionLocal()
    cleanup.query(models_security.IdempotencyKey).filter(
        models_security.IdempotencyKey.user_id.in_([ids["user_id"], ids["admin_id"]])
    ).delete(synchronize_session=False)
    cleanup.query(models_security.CustodialPosition).filter(
        models_security.CustodialPosition.invest_id == ids["invest_id"]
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
    cleanup.query(models_security.MintQuote).filter(
        models_security.MintQuote.invest_id == ids["invest_id"]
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


@pytest.fixture
def stubs(seeded, monkeypatch):
    signer = Keypair.random()
    relayer = Keypair.random()
    calls = {"invoke": []}

    class _Vault:
        def get_invest_relayer_address(self, _invest_id):
            return relayer.public_key

        def get_invest_relayer(self, _invest_id):
            return relayer.secret

        def get_invest_signer(self, _invest_id):
            return signer.secret

    vault = _Vault()
    monkeypatch.setattr(orders, "get_vault_client", lambda: vault)
    monkeypatch.setattr(fiat_issuance, "get_vault_client", lambda: vault)
    monkeypatch.setattr(signed_mint, "get_vault_client", lambda: vault)

    monkeypatch.setattr(
        "api.v1.services.pricing.get_api_crypto_fiat_price", lambda *a, **k: 1.0
    )
    monkeypatch.setattr(signed_mint, "get_user_nonce_strict", lambda *a, **k: 7)
    monkeypatch.setattr(fiat_issuance, "read_nonce_with_retries", lambda *a, **k: 7)
    monkeypatch.setattr(
        compliance, "check_compliance_with_country", lambda *a, **k: True
    )
    monkeypatch.setattr(fiat_issuance, "_require_relayer_funds", lambda *a, **k: None)
    # The crypto path checks the same treasury; keep the unit tests off the
    # network. The check itself is covered in tests/test_signing.py.
    monkeypatch.setattr(signed_mint, "_require_relayer_funds", lambda *a, **k: None)

    class _Transit:
        def __init__(self):
            self.keys = {}

        def generate_data_key(self):
            key = os.urandom(32)
            wrapped = f"vault:v1:{uuid.uuid4().hex}"
            self.keys[wrapped] = key
            return key, wrapped

        def decrypt_data_key(self, wrapped):
            return self.keys[wrapped]

    transit = _Transit()
    monkeypatch.setattr(
        "api.v1.services.document_storage.get_transit_client", lambda: transit
    )

    def fake_invoke(**kwargs):
        calls["invoke"].append(kwargs)
        return {"status": True, "tx": "a" * 64, "message": "ok", "amount": 0}

    monkeypatch.setattr(fiat_issuance, "invoke_and_wait", fake_invoke)

    return {
        "signer": signer,
        "relayer": relayer,
        "calls": calls,
        "user_headers": _auth(seeded["user_id"], roles.ROLE_USER, seeded["email"]),
        "admin_headers": _auth(seeded["admin_id"], roles.ROLE_ADMIN),
    }


def _create_fiat_order(client, seeded, stubs, amount=10):
    response = client.post(
        "/v1/private/marketplace/buy_tokens",
        data={"invest_id": seeded["invest_id"], "num_tokens": amount, "type_buy": 1},
        headers=stubs["user_headers"],
    )
    assert response.status_code == 200, response.text
    return response.json()


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (10, 10), (10, 20, 30)).save(buffer, "PNG")
    return buffer.getvalue()


def _upload_proof(client, order_id, stubs):
    return client.post(
        f"/v1/private/marketplace/buy_tokens/{order_id}/proof",
        files={"file": ("proof.png", _png(), "image/png")},
        headers=stubs["user_headers"],
    )


def _order_row(order_id):
    session = SessionLocal()
    order = session.get(models_security.InvestOrder, order_id)
    session.close()
    return order


# ---------------------------------------------------------------------------
# 4.1 - fiat state machine
# ---------------------------------------------------------------------------


def test_fiat_order_starts_pending_and_mints_nothing(client, seeded, stubs):
    data = _create_fiat_order(client, seeded, stubs)

    assert data["status"] == "pending_payment"
    assert data["total_payment"] == data["amount"] * data["unit_price"]
    assert stubs["calls"]["invoke"] == []

    session = SessionLocal()
    assert (
        session.query(models_security.CustodialPosition)
        .filter(models_security.CustodialPosition.invest_id == seeded["invest_id"])
        .count()
        == 0
    )
    assert (
        session.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == data["order_id"])
        .count()
        == 0
    )
    assert (
        session.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.invest_id == seeded["invest_id"])
        .count()
        == 0
    )
    session.close()


def test_order_cannot_be_approved_without_proof(client, seeded, stubs):
    data = _create_fiat_order(client, seeded, stubs)

    response = client.post(
        f"/v1/private/marketplace/buy_tokens/{data['order_id']}/approve",
        headers=stubs["admin_headers"],
    )

    assert response.status_code == 409
    assert _order_row(data["order_id"]).status == "pending_payment"
    assert stubs["calls"]["invoke"] == []


def test_proof_upload_then_approval_confirms(client, seeded, stubs):
    data = _create_fiat_order(client, seeded, stubs)

    proof = _upload_proof(client, data["order_id"], stubs)
    assert proof.status_code == 200, proof.text
    assert _order_row(data["order_id"]).status == "pending_payment"

    response = client.post(
        f"/v1/private/marketplace/buy_tokens/{data['order_id']}/approve",
        headers=stubs["admin_headers"],
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "confirmed"
    row = _order_row(data["order_id"])
    assert row.verified_by == seeded["admin_id"]
    assert row.verified_at is not None


def test_approved_state_exists_before_confirmation(client, seeded, stubs):
    data = _create_fiat_order(client, seeded, stubs)
    _upload_proof(client, data["order_id"], stubs)

    session = SessionLocal()
    approved = orders.claim_approved(
        session, order_id=data["order_id"], admin_id=seeded["admin_id"]
    )
    session.close()

    assert approved.status == "approved"
    assert stubs["calls"]["invoke"] == []
    session = SessionLocal()
    assert (
        session.query(models_security.CustodialPosition)
        .filter(models_security.CustodialPosition.invest_id == seeded["invest_id"])
        .count()
        == 0
    )
    session.close()


def test_reject_transition_and_no_skipping(client, seeded, stubs):
    data = _create_fiat_order(client, seeded, stubs)

    response = client.post(
        f"/v1/private/marketplace/buy_tokens/{data['order_id']}/reject",
        data={"reason": "no payment"},
        headers=stubs["admin_headers"],
    )
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"

    approve = client.post(
        f"/v1/private/marketplace/buy_tokens/{data['order_id']}/approve",
        headers=stubs["admin_headers"],
    )
    assert approve.status_code == 409
    assert stubs["calls"]["invoke"] == []


def test_foreign_order_is_not_readable(client, seeded, stubs):
    data = _create_fiat_order(client, seeded, stubs)

    # A real second account: a token for an unknown id is now rejected as
    # unauthorized before it reaches the order (task 8.3).
    session = SessionLocal()
    other_user = models_user.User(
        email=f"other-{uuid.uuid4().hex}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
    )
    session.add(other_user)
    session.commit()
    other_id = other_user.id
    session.close()

    other = _auth(other_id, roles.ROLE_USER, "other@example.com")
    response = client.get(
        f"/v1/private/marketplace/buy_tokens/{data['order_id']}", headers=other
    )
    assert response.status_code == 404

    session = SessionLocal()
    session.query(models_user.User).filter(models_user.User.id == other_id).delete()
    session.commit()
    session.close()


# ---------------------------------------------------------------------------
# 4.2 - custodial issuance
# ---------------------------------------------------------------------------


def test_fiat_signature_is_173_byte_tag1_with_relayer_caller(client, seeded, stubs):
    data = _create_fiat_order(client, seeded, stubs)
    _upload_proof(client, data["order_id"], stubs)

    session = SessionLocal()
    approved = orders.claim_approved(
        session, order_id=data["order_id"], admin_id=seeded["admin_id"]
    )
    invest = session.get(models_invest.Invest, seeded["invest_id"])
    investor = session.get(models_user.User, seeded["user_id"])
    quote = create_quote(
        session, order=approved, wallet_address=approved.wallet_address
    )
    signed = signed_mint.sign_custodial_quote(
        session,
        quote=quote,
        order=approved,
        invest=invest,
        investor=investor,
        relayer_address=stubs["relayer"].public_key,
        nonce=7,
    )
    session.close()

    assert signed["function_tag"] == FUNCTION_USER_MINT
    digest = mint_preimage_v2_hash(
        network_id=bytes.fromhex(signed["network_id"]),
        contract_id=raw_contract_id(CONTRACT),
        caller=raw_account_id(stubs["relayer"].public_key),
        function=FUNCTION_USER_MINT,
        amount=signed["amount"],
        total_payment=signed["total_payment"],
        quote_id=signed["quote_id"],
        nonce=signed["nonce"],
        expires_at=signed["expires_at"],
    )
    Keypair.from_public_key(stubs["signer"].public_key).verify(
        digest, bytes.fromhex(signed["signature"])
    )

    raw = build_mint_preimage_v2(
        network_id=bytes.fromhex(signed["network_id"]),
        contract_id=raw_contract_id(CONTRACT),
        caller=raw_account_id(stubs["relayer"].public_key),
        function=FUNCTION_USER_MINT,
        amount=signed["amount"],
        total_payment=signed["total_payment"],
        quote_id=signed["quote_id"],
        nonce=signed["nonce"],
        expires_at=signed["expires_at"],
    )
    assert len(raw) == MINT_PREIMAGE_V2_CUSTODIAL_LEN == 173


def test_fiat_issue_uses_user_mint_and_records_position(client, seeded, stubs):
    data = _create_fiat_order(client, seeded, stubs)
    _upload_proof(client, data["order_id"], stubs)

    response = client.post(
        f"/v1/private/marketplace/buy_tokens/{data['order_id']}/approve",
        headers=stubs["admin_headers"],
    )
    assert response.status_code == 200, response.text

    assert len(stubs["calls"]["invoke"]) == 1
    invocation = stubs["calls"]["invoke"][0]
    assert invocation["function_name"] == "user_mint"
    assert invocation["contract_id"] == CONTRACT
    assert len(invocation["args"]) == 7

    session = SessionLocal()
    position = (
        session.query(models_security.CustodialPosition)
        .filter(models_security.CustodialPosition.order_id == data["order_id"])
        .one()
    )
    receipt = (
        session.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == data["order_id"])
        .one()
    )
    assert position.amount == data["amount"]
    assert position.available_amount == data["amount"]
    assert position.delivered_amount == 0
    assert position.status == "held"
    assert receipt.status == "paid"
    assert receipt.function_name == "user_mint"
    assert receipt.caller_address == stubs["relayer"].public_key
    assert receipt.tx_hash == "a" * 64
    session.close()


def test_double_approval_mints_once(client, seeded, stubs):
    data = _create_fiat_order(client, seeded, stubs)
    _upload_proof(client, data["order_id"], stubs)

    first = client.post(
        f"/v1/private/marketplace/buy_tokens/{data['order_id']}/approve",
        headers=stubs["admin_headers"],
    )
    second = client.post(
        f"/v1/private/marketplace/buy_tokens/{data['order_id']}/approve",
        headers=stubs["admin_headers"],
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(stubs["calls"]["invoke"]) == 1

    session = SessionLocal()
    assert (
        session.query(models_security.CustodialPosition)
        .filter(models_security.CustodialPosition.order_id == data["order_id"])
        .count()
        == 1
    )
    session.close()


def test_no_purchase_path_calls_administrator_mint():
    root = Path(__file__).resolve().parents[1]
    sources = list((root / "api").rglob("*.py")) + list(
        (root / "blockchain").rglob("*.py")
    )
    pattern = re.compile(r"""function_name\s*=\s*["']mint["']""")

    offenders = []
    for path in sources:
        if "__pycache__" in path.parts:
            continue
        text = path.read_text()
        if pattern.search(text):
            offenders.append(str(path.relative_to(root)))

    assert offenders == []
    issuance = (root / "api/v1/services/fiat_issuance.py").read_text()
    assert 'function_name="user_mint"' in issuance


# ---------------------------------------------------------------------------
# 4.3 - crypto self-service
# ---------------------------------------------------------------------------


def test_crypto_signature_is_237_byte_tag2_and_credits_wallet(client, seeded, stubs):
    response = client.get(
        f"/v1/private/tokens/mint_signature_token_stellar/{seeded['invest_id']}",
        params={"address": seeded["wallet"], "amount": 10},
        headers=stubs["user_headers"],
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["function"] == "user_mint_with_token"
    assert body["caller"] == seeded["wallet"]
    assert body["order_id"]

    preimage = mint_preimage_v2_hash(
        network_id=bytes.fromhex(body["network_id"]),
        contract_id=raw_contract_id(body["contract"]),
        caller=raw_account_id(body["caller"]),
        function=FUNCTION_USER_MINT_WITH_TOKEN,
        amount=body["amount"],
        total_payment=body["total_payment"],
        quote_id=body["quote_id"],
        nonce=body["nonce"],
        expires_at=body["expires_at"],
        payment_token=raw_contract_id(body["payment_token"]),
        treasury=raw_account_id(body["treasury"]),
    )
    Keypair.from_public_key(stubs["signer"].public_key).verify(
        preimage, bytes.fromhex(body["signature"])
    )

    raw = build_mint_preimage_v2(
        network_id=bytes.fromhex(body["network_id"]),
        contract_id=raw_contract_id(body["contract"]),
        caller=raw_account_id(body["caller"]),
        function=FUNCTION_USER_MINT_WITH_TOKEN,
        amount=body["amount"],
        total_payment=body["total_payment"],
        quote_id=body["quote_id"],
        nonce=body["nonce"],
        expires_at=body["expires_at"],
        payment_token=raw_contract_id(body["payment_token"]),
        treasury=raw_account_id(body["treasury"]),
    )
    assert len(raw) == MINT_PREIMAGE_V2_PAYMENT_LEN == 237

    session = SessionLocal()
    order = session.get(models_security.InvestOrder, body["order_id"])
    assert order.kind == "crypto"
    assert order.status == "submitted"
    assert order.wallet_address == seeded["wallet"]
    assert (
        session.query(models_security.CustodialPosition)
        .filter(models_security.CustodialPosition.order_id == body["order_id"])
        .count()
        == 0
    )
    session.close()
