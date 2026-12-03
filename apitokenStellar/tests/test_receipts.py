"""Canonical receipt verification and confirmation (OpenSpec 4.4 - 4.7).

On-chain reads are stubbed with real transaction envelopes built by the SDK, so
the parser, the field-by-field verifier, the claim/lease logic and the credit
are exercised without a network.
"""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from stellar_sdk import Account, Keypair, StrKey, TransactionBuilder, scval
from stellar_sdk.soroban_rpc import GetTransactionStatus

from api.v1 import roles
from api.v1.base.base_login import _create_access_token
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_security, models_user
from api.v1.services import confirmations, orders
from api.v1.services.confirmations import (
    ReceiptMismatch,
    claim_receipt,
    prepare_receipt,
    process_confirmation,
    reconcile_by_hash,
    verify_invocation,
)
from api.v1.services.quotes import consume_quote, create_quote
from blockchain.stellar.mint_evidence import (
    FUNCTION_USER_MINT,
    FUNCTION_USER_MINT_WITH_TOKEN,
    EvidenceError,
    parse_invocation,
)
from blockchain.stellar.stellar_utils import (
    TransactionLookupError,
    resolve_payment_token_address,
)

CONTRACT = "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"
TESTNET = "Test SDF Network ; September 2015"
TX_HASH = "a" * 64


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _auth(user_id, role, email=None):
    claims = {"id": str(user_id), "role": role}
    if role == roles.ROLE_USER:
        claims.update({"email": email or "buyer@example.com", "name": "Buyer",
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
        email=f"receipt-{suffix}@example.com",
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
        slug=f"receipt-{suffix}",
        is_draft=False,
        is_completed=False,
        is_paused=False,
        category_id=2,
        name="Receipt Test",
        title="Receipt Test",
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
    cleanup.query(models_user.UsersInvest).filter(
        models_user.UsersInvest.invest_id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_security.PaymentReceipt).filter(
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
def order_context(seeded, monkeypatch):
    monkeypatch.setattr(
        "api.v1.services.pricing.get_api_crypto_fiat_price", lambda *a, **k: 1.0
    )
    monkeypatch.setattr(
        orders,
        "get_vault_client",
        lambda: SimpleNamespace(
            get_invest_relayer_address=lambda _id: seeded["relayer"]
        ),
    )

    db = SessionLocal()
    order, residual = orders.create_order(
        db,
        user_id=seeded["user_id"],
        invest_id=seeded["invest_id"],
        num_tokens=10,
        kind=orders.CRYPTO_KIND,
    )
    quote = create_quote(
        db, order=order, wallet_address=seeded["wallet"], rounding_residual=residual
    )
    consume_quote(db, quote.quote_id)
    order.status = orders.SUBMITTED
    db.commit()
    db.refresh(order)
    context = {
        "order_id": order.id,
        "quote_id": quote.quote_id,
        "amount": int(order.amount),
        "total_payment": int(order.total_payment),
        "wallet": seeded["wallet"],
        "treasury": seeded["relayer"],
        "payment_token": resolve_payment_token_address("native"),
    }
    db.close()
    yield {**seeded, **context}


def _envelope(
    *,
    caller,
    amount,
    total_payment,
    quote_id,
    contract=CONTRACT,
    function=FUNCTION_USER_MINT_WITH_TOKEN,
    payment_token=None,
    treasury=None,
    network=TESTNET,
):
    params = []
    if function == FUNCTION_USER_MINT_WITH_TOKEN:
        params = [
            scval.to_address(caller),
            scval.to_int128(amount),
            scval.to_address(payment_token),
            scval.to_address(treasury),
            scval.to_int128(total_payment),
            scval.to_bytes(bytes.fromhex(quote_id)),
            scval.to_uint64(7),
            scval.to_uint64(2000000000),
            scval.to_bytes(bytes(64)),
        ]
    else:
        params = [
            scval.to_address(caller),
            scval.to_int128(amount),
            scval.to_int128(total_payment),
            scval.to_bytes(bytes.fromhex(quote_id)),
            scval.to_uint64(7),
            scval.to_uint64(2000000000),
            scval.to_bytes(bytes(64)),
        ]
    builder = TransactionBuilder(
        source_account=Account(caller, 1),
        network_passphrase=network,
        base_fee=100,
    )
    builder.append_invoke_contract_function_op(
        contract_id=contract, function_name=function, parameters=params
    )
    return builder.set_timeout(30).build().to_xdr()


def _fake_tx(status, envelope_xdr):
    return SimpleNamespace(status=status, envelope_xdr=envelope_xdr)


def _crypto_evidence(ctx, **overrides):
    values = dict(
        caller=ctx["wallet"],
        amount=ctx["amount"],
        total_payment=ctx["total_payment"],
        quote_id=ctx["quote_id"],
        payment_token=ctx["payment_token"],
        treasury=ctx["treasury"],
    )
    values.update(overrides)
    return _envelope(**values)


# ---------------------------------------------------------------------------
# 4.4 - parser and canonical verifier
# ---------------------------------------------------------------------------


def test_parser_extracts_the_mint_invocation(order_context):
    ctx = order_context
    evidence = parse_invocation(_crypto_evidence(ctx), "testnet")

    assert evidence.function == FUNCTION_USER_MINT_WITH_TOKEN
    assert evidence.contract == CONTRACT
    assert evidence.caller == ctx["wallet"]
    assert evidence.amount == 10
    assert evidence.total_payment == 1000
    assert evidence.quote_id == ctx["quote_id"]
    assert evidence.payment_token == ctx["payment_token"]
    assert evidence.treasury == ctx["treasury"]
    assert evidence.nonce == 7


def test_parser_extracts_the_custodial_invocation(order_context):
    ctx = order_context
    evidence = parse_invocation(
        _envelope(
            caller=ctx["treasury"],
            amount=ctx["amount"],
            total_payment=ctx["total_payment"],
            quote_id=ctx["quote_id"],
            function=FUNCTION_USER_MINT,
        ),
        "testnet",
    )

    assert evidence.function == FUNCTION_USER_MINT
    assert evidence.caller == ctx["treasury"]
    assert evidence.payment_token is None
    assert evidence.treasury is None


def test_parser_rejects_non_mint_functions(order_context):
    ctx = order_context
    envelope = _envelope(
        caller=ctx["wallet"],
        amount=10,
        total_payment=1000,
        quote_id=ctx["quote_id"],
        function="transfer",
    )
    with pytest.raises(EvidenceError):
        parse_invocation(envelope, "testnet")


def _order_stub(ctx, **overrides):
    values = {
        "kind": orders.CRYPTO_KIND,
        "network": "testnet",
        "contract_address": CONTRACT,
        "wallet_address": ctx["wallet"],
        "treasury_address": ctx["treasury"],
        "payment_token": "native",
        "amount": 10,
        "total_payment": 1000,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_verifier_accepts_a_matching_invocation(order_context):
    ctx = order_context
    evidence = parse_invocation(_crypto_evidence(ctx), "testnet")

    verify_invocation(
        _order_stub(ctx),
        evidence,
        network="testnet",
        quote_ids={ctx["quote_id"]},
    )


@pytest.mark.parametrize(
    "field,overrides",
    [
        ("contract", {"contract": StrKey.encode_contract(bytes([0x77]) * 32)}),
        ("function", None),
        ("caller", {"caller": "GAZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTHCM6"}),
        ("amount", {"amount": 11}),
        ("total_payment", {"total_payment": 1001}),
        ("payment_token", {"payment_token": CONTRACT}),
        ("treasury", {"treasury": "GAZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTHCM6"}),
    ],
)
def test_verifier_rejects_each_mismatched_field(order_context, field, overrides):
    ctx = order_context
    if field == "function":
        envelope = _envelope(
            caller=ctx["wallet"],
            amount=ctx["amount"],
            total_payment=ctx["total_payment"],
            quote_id=ctx["quote_id"],
            function=FUNCTION_USER_MINT,
        )
    else:
        envelope = _crypto_evidence(ctx, **overrides)
    evidence = parse_invocation(envelope, "testnet")

    with pytest.raises(ReceiptMismatch) as exc:
        verify_invocation(
            _order_stub(ctx),
            evidence,
            network="testnet",
            quote_ids={ctx["quote_id"]},
        )
    assert exc.value.field == field


def test_verifier_rejects_wrong_network(order_context):
    ctx = order_context
    evidence = parse_invocation(_crypto_evidence(ctx), "testnet")

    with pytest.raises(ReceiptMismatch) as exc:
        verify_invocation(
            _order_stub(ctx), evidence, network="mainnet", quote_ids={ctx["quote_id"]}
        )
    assert exc.value.field == "network"


def test_verifier_rejects_a_foreign_quote(order_context):
    ctx = order_context
    evidence = parse_invocation(_crypto_evidence(ctx), "testnet")

    with pytest.raises(ReceiptMismatch) as exc:
        verify_invocation(
            _order_stub(ctx), evidence, network="testnet", quote_ids={"ff" * 16}
        )
    assert exc.value.field == "quote_id"


# ---------------------------------------------------------------------------
# 4.5 / 4.6 / 4.7 - confirmation, uniqueness and credit
# ---------------------------------------------------------------------------


def test_malformed_hash_is_rejected_synchronously(client, order_context):
    response = client.post(
        f"/v1/private/marketplace/buy_tokens/{order_context['order_id']}/confirm",
        json={"tx_hash": "not-a-hash"},
        headers=order_context["user_headers"],
    )

    assert response.status_code == 422
    session = SessionLocal()
    assert (
        session.query(models_security.PaymentReceipt)
        .filter(
            models_security.PaymentReceipt.order_id == order_context["order_id"]
        )
        .count()
        == 0
    )
    session.close()


def test_successful_confirmation_credits_once(client, order_context, monkeypatch):
    ctx = order_context
    calls = {"fetch": 0, "timeout": None}

    def fake_fetch(_hash, **kwargs):
        calls["fetch"] += 1
        calls["timeout"] = kwargs.get("timeout_seconds")
        return _fake_tx(GetTransactionStatus.SUCCESS, _crypto_evidence(ctx))

    monkeypatch.setattr(confirmations, "fetch_transaction_response", fake_fetch)

    response = client.post(
        f"/v1/private/marketplace/buy_tokens/{ctx['order_id']}/confirm",
        json={"tx_hash": TX_HASH},
        headers=ctx["user_headers"],
    )

    assert response.status_code == 202
    assert response.json()["receipt_status"] in ("pending", "processing", "paid")
    assert calls["timeout"] == confirmations.CONFIRM_TIMEOUT_SECONDS

    session = SessionLocal()
    order = session.get(models_security.InvestOrder, ctx["order_id"])
    receipt = (
        session.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == ctx["order_id"])
        .one()
    )
    credits = (
        session.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.tx == TX_HASH)
        .all()
    )
    assert order.status == "confirmed"
    assert receipt.status == "paid"
    assert len(credits) == 1
    assert credits[0].num_tokens == 10
    assert credits[0].user_id == ctx["user_id"]
    assert credits[0].buy_subtype == 3  # crypto
    session.close()

    second = client.post(
        f"/v1/private/marketplace/buy_tokens/{ctx['order_id']}/confirm",
        json={"tx_hash": TX_HASH},
        headers=ctx["user_headers"],
    )
    assert second.status_code == 202
    assert calls["fetch"] == 1

    session = SessionLocal()
    assert (
        session.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.tx == TX_HASH)
        .count()
        == 1
    )
    session.close()


def test_success_without_a_consumed_quote_stays_uncredited(client, order_context, monkeypatch):
    ctx = order_context
    session = SessionLocal()
    quote = (
        session.query(models_security.MintQuote)
        .filter(models_security.MintQuote.order_id == ctx["order_id"])
        .one()
    )
    quote.consumed_at = None
    session.commit()
    session.close()

    monkeypatch.setattr(
        confirmations,
        "fetch_transaction_response",
        lambda _hash, **kw: _fake_tx(GetTransactionStatus.SUCCESS, _crypto_evidence(ctx)),
    )

    client.post(
        f"/v1/private/marketplace/buy_tokens/{ctx['order_id']}/confirm",
        json={"tx_hash": TX_HASH},
        headers=ctx["user_headers"],
    )

    session = SessionLocal()
    order = session.get(models_security.InvestOrder, ctx["order_id"])
    receipt = (
        session.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == ctx["order_id"])
        .one()
    )
    assert order.status == "submitted"
    assert receipt.status == "failed"
    assert receipt.failure_reason == "receipt mismatch: quote_id"
    assert (
        session.query(models_user.UsersInvest)
        .filter(models_user.UsersInvest.tx == TX_HASH)
        .count()
        == 0
    )
    session.close()


def test_mismatched_amount_is_rejected_without_credit(order_context, monkeypatch):
    ctx = order_context
    wrong = _crypto_evidence(ctx, amount=ctx["amount"] + 1)
    monkeypatch.setattr(
        confirmations,
        "fetch_transaction_response",
        lambda _hash, **kw: _fake_tx(GetTransactionStatus.SUCCESS, wrong),
    )

    db = SessionLocal()
    result = process_confirmation(db, order_id=ctx["order_id"], tx_hash=TX_HASH)
    db.close()

    assert result["status"] == "submitted"
    assert result["receipt_status"] == "failed"
    assert result["failure_reason"] == "receipt mismatch: amount"


def test_on_chain_failure_marks_the_order_failed(order_context, monkeypatch):
    ctx = order_context
    monkeypatch.setattr(
        confirmations,
        "fetch_transaction_response",
        lambda _hash, **kw: _fake_tx(GetTransactionStatus.FAILED, _crypto_evidence(ctx)),
    )

    db = SessionLocal()
    result = process_confirmation(db, order_id=ctx["order_id"], tx_hash=TX_HASH)
    db.close()

    assert result["status"] == "failed"
    assert result["receipt_status"] == "failed"
    assert result["credited"] is False


def test_unrelated_failed_transaction_does_not_fail_the_order(order_context, monkeypatch):
    ctx = order_context
    wrong = _crypto_evidence(ctx, amount=ctx["amount"] + 5)
    monkeypatch.setattr(
        confirmations,
        "fetch_transaction_response",
        lambda _hash, **kw: _fake_tx(GetTransactionStatus.FAILED, wrong),
    )

    db = SessionLocal()
    result = process_confirmation(db, order_id=ctx["order_id"], tx_hash=TX_HASH)
    db.close()

    assert result["status"] == "submitted"
    assert result["receipt_status"] == "failed"


def test_not_found_stays_pending(order_context, monkeypatch):
    ctx = order_context
    monkeypatch.setattr(
        confirmations,
        "fetch_transaction_response",
        lambda _hash, **kw: _fake_tx(GetTransactionStatus.NOT_FOUND, None),
    )

    db = SessionLocal()
    result = process_confirmation(db, order_id=ctx["order_id"], tx_hash=TX_HASH)
    db.close()

    assert result["status"] == "submitted"
    assert result["receipt_status"] == "pending"


def test_rpc_failure_stays_pending(order_context, monkeypatch):
    ctx = order_context

    def down(_hash, **kw):
        raise TransactionLookupError("down")

    monkeypatch.setattr(confirmations, "fetch_transaction_response", down)

    db = SessionLocal()
    result = process_confirmation(db, order_id=ctx["order_id"], tx_hash=TX_HASH)
    db.close()

    assert result["status"] == "submitted"
    assert result["receipt_status"] == "pending"


def test_processing_lease_blocks_duplicate_work(order_context, monkeypatch):
    ctx = order_context
    calls = {"fetch": 0}

    def fake_fetch(_hash, **kw):
        calls["fetch"] += 1
        return _fake_tx(GetTransactionStatus.NOT_FOUND, None)

    monkeypatch.setattr(confirmations, "fetch_transaction_response", fake_fetch)

    db = SessionLocal()
    order = db.get(models_security.InvestOrder, ctx["order_id"])
    receipt = prepare_receipt(db, order, TX_HASH)
    assert claim_receipt(db, receipt) is True

    # A second worker sees a fresh `processing` claim and does no work.
    assert claim_receipt(db, receipt) is False
    result = process_confirmation(db, order_id=ctx["order_id"], tx_hash=TX_HASH)
    assert result["receipt_status"] == "processing"
    assert calls["fetch"] == 0

    # Once the lease is stale, the interrupted attempt resumes.
    receipt.date_modified = _now() - timedelta(
        seconds=confirmations.PROCESSING_LEASE_SECONDS + 1
    )
    db.commit()
    result = process_confirmation(db, order_id=ctx["order_id"], tx_hash=TX_HASH)
    assert calls["fetch"] == 1
    assert result["receipt_status"] == "pending"
    db.close()


def test_two_workers_cannot_both_claim_the_receipt(order_context):
    ctx = order_context
    session_a = SessionLocal()
    order_a = session_a.get(models_security.InvestOrder, ctx["order_id"])
    prepare_receipt(session_a, order_a, TX_HASH)
    receipt_a = (
        session_a.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == ctx["order_id"])
        .one()
    )
    assert claim_receipt(session_a, receipt_a) is True
    session_a.close()

    session_b = SessionLocal()
    receipt_b = (
        session_b.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == ctx["order_id"])
        .one()
    )
    assert claim_receipt(session_b, receipt_b) is False
    session_b.close()


def test_repeated_polls_do_not_duplicate_work(client, order_context, monkeypatch):
    ctx = order_context
    calls = {"fetch": 0}

    def fake_fetch(_hash, **kwargs):
        calls["fetch"] += 1
        return _fake_tx(GetTransactionStatus.NOT_FOUND, None)

    monkeypatch.setattr(confirmations, "fetch_transaction_response", fake_fetch)

    client.post(
        f"/v1/private/marketplace/buy_tokens/{ctx['order_id']}/confirm",
        json={"tx_hash": TX_HASH},
        headers=ctx["user_headers"],
    )
    assert calls["fetch"] == 1

    for _ in range(3):
        poll = client.get(
            f"/v1/private/marketplace/buy_tokens/{ctx['order_id']}",
            headers=ctx["user_headers"],
        )
        assert poll.status_code == 200
        assert poll.json()["status"] == "submitted"
        assert poll.json()["receipt_status"] == "pending"

    assert calls["fetch"] == 1
    check = SessionLocal()
    assert (
        check.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == ctx["order_id"])
        .count()
        == 1
    )
    check.close()


def test_transaction_hash_is_unique_across_orders(client, order_context, monkeypatch):
    ctx = order_context
    monkeypatch.setattr(
        confirmations,
        "fetch_transaction_response",
        lambda _hash, **kw: _fake_tx(GetTransactionStatus.SUCCESS, _crypto_evidence(ctx)),
    )
    client.post(
        f"/v1/private/marketplace/buy_tokens/{ctx['order_id']}/confirm",
        json={"tx_hash": TX_HASH},
        headers=ctx["user_headers"],
    )

    db = SessionLocal()
    second, _ = orders.create_order(
        db,
        user_id=ctx["user_id"],
        invest_id=ctx["invest_id"],
        num_tokens=5,
        kind=orders.CRYPTO_KIND,
    )
    quote = create_quote(db, order=second, wallet_address=ctx["wallet"])
    consume_quote(db, quote.quote_id)
    second.status = orders.SUBMITTED
    db.commit()
    second_id = second.id
    db.close()

    response = client.post(
        f"/v1/private/marketplace/buy_tokens/{second_id}/confirm",
        json={"tx_hash": TX_HASH},
        headers=ctx["user_headers"],
    )

    assert response.status_code == 409
    check = SessionLocal()
    assert (
        check.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == second_id)
        .count()
        == 0
    )
    check.close()


def test_reconcile_by_hash_resumes_pending(order_context, monkeypatch):
    ctx = order_context
    monkeypatch.setattr(
        confirmations,
        "fetch_transaction_response",
        lambda _hash, **kw: _fake_tx(GetTransactionStatus.NOT_FOUND, None),
    )
    db = SessionLocal()
    assert process_confirmation(db, order_id=ctx["order_id"], tx_hash=TX_HASH)[
        "receipt_status"
    ] == "pending"

    monkeypatch.setattr(
        confirmations,
        "fetch_transaction_response",
        lambda _hash, **kw: _fake_tx(GetTransactionStatus.SUCCESS, _crypto_evidence(ctx)),
    )
    result = reconcile_by_hash(db, TX_HASH)
    db.close()

    assert result["status"] == "confirmed"
    assert result["credited"] is True


def test_reconcile_unknown_hash_has_no_receipt(order_context):
    db = SessionLocal()
    assert reconcile_by_hash(db, "b" * 64) is None
    db.close()


def test_fiat_order_cannot_be_confirmed_from_a_hash(client, seeded):
    db = SessionLocal()
    db_user = db.get(models_user.User, seeded["user_id"])
    order = models_security.InvestOrder(
        id=str(uuid.uuid4()),
        user_id=db_user.id,
        invest_id=seeded["invest_id"],
        kind="fiat",
        status="pending_payment",
        amount=10,
        unit_price=100,
        total_payment=1000,
        payment_token="native",
        treasury_address=seeded["relayer"],
        contract_address=CONTRACT,
        network="testnet",
        wallet_address=seeded["wallet"],
        date_created=_now(),
        date_modified=_now(),
    )
    db.add(order)
    db.commit()
    order_id = order.id
    db.close()

    response = client.post(
        f"/v1/private/marketplace/buy_tokens/{order_id}/confirm",
        json={"tx_hash": TX_HASH},
        headers=seeded["user_headers"],
    )
    assert response.status_code == 409


def test_unsubmitted_order_cannot_be_confirmed(client, seeded, monkeypatch):
    monkeypatch.setattr(
        "api.v1.services.pricing.get_api_crypto_fiat_price", lambda *a, **k: 1.0
    )
    monkeypatch.setattr(
        orders,
        "get_vault_client",
        lambda: SimpleNamespace(
            get_invest_relayer_address=lambda _id: seeded["relayer"]
        ),
    )
    db = SessionLocal()
    order, _ = orders.create_order(
        db,
        user_id=seeded["user_id"],
        invest_id=seeded["invest_id"],
        num_tokens=10,
        kind=orders.CRYPTO_KIND,
    )
    db.commit()
    order_id = order.id
    db.close()

    response = client.post(
        f"/v1/private/marketplace/buy_tokens/{order_id}/confirm",
        json={"tx_hash": TX_HASH},
        headers=seeded["user_headers"],
    )
    assert response.status_code == 409
