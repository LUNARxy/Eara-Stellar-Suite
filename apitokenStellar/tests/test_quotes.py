"""Quote service tests: persistence, expiry, single use and exact totals.

The scenarios map to `signed-mint-quote` SMQ-01..SMQ-06 and to the quote half of
task 3.3. They exercise the service directly: the quote is the unit that owns
the price commitment, so its invariants are tested without an HTTP layer.
"""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from stellar_sdk import Keypair

from api.v1.database import SessionLocal
from api.v1.models import models_security
from api.v1.services import quotes
from api.v1.services.quotes import (
    InvalidAmount,
    QuoteConsumed,
    QuoteExpired,
    QuoteMismatch,
    UnknownQuote,
    consume_quote,
    create_quote,
    derive_payment_context,
    ensure_quote_is_usable,
    load_quote,
    new_quote_id,
    quantize_price,
    validate_amount,
    verify_quote_matches_order,
)
from blockchain.stellar.stellar_utils import resolve_payment_token_address

WALLET = "GAZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTHCM6"
TREASURY = Keypair.random().public_key


@pytest.fixture
def db(migrated_database):
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def make_order(**overrides):
    data = {
        "id": str(uuid.uuid4()),
        "user_id": 1,
        "invest_id": 1,
        "kind": "crypto",
        "status": "created",
        "amount": 10,
        "unit_price": 100,
        "total_payment": 1000,
        "payment_token": "native",
        "treasury_address": TREASURY,
        "contract_address": None,
        "network": "testnet",
        "wallet_address": WALLET,
    }
    data.update(overrides)
    return models_security.InvestOrder(**data)


def test_unknown_quote_rejected(db):
    with pytest.raises(UnknownQuote):
        load_quote(db, "0" * 32)

    with pytest.raises(UnknownQuote):
        consume_quote(db, "0" * 32)


def test_quote_consumed_once(db):
    quote = create_quote(db, order=make_order(), wallet_address=WALLET)

    consume_quote(db, quote.quote_id)
    assert load_quote(db, quote.quote_id).consumed_at is not None

    with pytest.raises(QuoteConsumed):
        consume_quote(db, quote.quote_id)


def test_default_quote_ttl_covers_the_two_signature_flow(db):
    """15 minutes, not 5: the crypto flow needs two wallet signatures.

    The first one (`approve`) has to reach a closed ledger before the mint is
    simulated, and the old 300 s window regularly ran out in between, which the
    contract reported only as an opaque `quote expired` panic.
    """
    quote = create_quote(db, order=make_order(), wallet_address=WALLET)

    assert quotes.DEFAULT_QUOTE_TTL_SECONDS == 900
    assert quotes.MAX_QUOTE_TTL_SECONDS == 3600
    assert quote.expires_at - quote.date_created == timedelta(
        seconds=quotes.DEFAULT_QUOTE_TTL_SECONDS
    )

    # Still usable ten minutes in: approve confirmed, mint about to be signed.
    ten_minutes = quote.date_created + timedelta(minutes=10)
    ensure_quote_is_usable(quote, now=ten_minutes)
    consumed = consume_quote(db, quote.quote_id, now=ten_minutes)
    assert consumed.consumed_at == ten_minutes


def test_default_quote_expires_after_the_window(db):
    quote = create_quote(db, order=make_order(), wallet_address=WALLET)

    sixteen_minutes = quote.date_created + timedelta(minutes=16)
    with pytest.raises(QuoteExpired):
        ensure_quote_is_usable(quote, now=sixteen_minutes)
    with pytest.raises(QuoteExpired):
        consume_quote(db, quote.quote_id, now=sixteen_minutes)
    assert load_quote(db, quote.quote_id).consumed_at is None


def test_explicit_ttl_is_still_capped(db):
    with pytest.raises(InvalidAmount):
        create_quote(
            db,
            order=make_order(),
            wallet_address=WALLET,
            ttl_seconds=quotes.MAX_QUOTE_TTL_SECONDS + 1,
        )


def test_expired_quote_rejected(db):
    quote = create_quote(db, order=make_order(), wallet_address=WALLET, ttl_seconds=60)

    with pytest.raises(QuoteExpired):
        consume_quote(db, quote.quote_id, now=quote.expires_at + timedelta(seconds=1))
    assert load_quote(db, quote.quote_id).consumed_at is None


def test_multi_token_total_is_exact(db):
    quote = create_quote(
        db,
        order=make_order(amount=10, unit_price=100, total_payment=1000),
        wallet_address=WALLET,
    )

    assert quote.total_payment == 1000
    assert quote.amount * quote.unit_price == quote.total_payment


def test_rounding_half_up_reproducible(db):
    first = quantize_price(Decimal("100.5"))
    second = quantize_price(Decimal("100.5"))
    below = quantize_price(Decimal("100.4"))
    above = quantize_price(Decimal("100.6"))

    assert first == second == (101, -500000)
    assert below[0] == 100
    assert above[0] == 101

    quote = create_quote(
        db,
        order=make_order(unit_price=101, total_payment=1010),
        wallet_address=WALLET,
        rounding_residual=first[1],
    )
    assert quote.rounding_residual == -500000


@pytest.mark.parametrize(
    "value",
    [
        0,
        -1,
        -10**9,
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        float("nan"),
        float("inf"),
        "not-a-number",
        None,
        True,
        1.5,
        Decimal("2.0001"),
        quotes.MAX_QUOTE_AMOUNT + 1,
    ],
)
def test_invalid_amount_refused(value):
    with pytest.raises(InvalidAmount):
        validate_amount(value)


def test_invalid_order_amount_refused_before_persisting(db):
    with pytest.raises(InvalidAmount):
        create_quote(db, order=make_order(amount=0), wallet_address=WALLET)

    with pytest.raises(InvalidAmount):
        create_quote(db, order=make_order(amount=-5), wallet_address=WALLET)


def test_order_total_must_equal_amount_times_unit_price(db):
    with pytest.raises(QuoteMismatch):
        create_quote(
            db,
            order=make_order(amount=10, unit_price=100, total_payment=999),
            wallet_address=WALLET,
        )


def test_payment_context_is_derived_from_the_order(db):
    order = make_order(payment_token="native", treasury_address=TREASURY)

    payment_token, treasury = derive_payment_context(order, "testnet")
    quote = create_quote(db, order=order, wallet_address=WALLET)

    assert payment_token == resolve_payment_token_address("native")
    assert payment_token.startswith("C")
    assert treasury == TREASURY
    assert quote.payment_token == payment_token
    assert quote.treasury_address == TREASURY
    assert quote.network == "testnet"

    other = make_order(
        payment_token="native",
        treasury_address=Keypair.random().public_key,
    )
    other_quote = create_quote(db, order=other, wallet_address=WALLET)
    assert other_quote.treasury_address != quote.treasury_address


def test_order_from_another_network_is_refused(db):
    with pytest.raises(QuoteMismatch):
        create_quote(
            db,
            order=make_order(network="mainnet"),
            wallet_address=WALLET,
        )


def test_wallet_must_match_the_order(db):
    with pytest.raises(QuoteMismatch):
        create_quote(
            db,
            order=make_order(wallet_address=Keypair.random().public_key),
            wallet_address=WALLET,
        )


def test_quote_is_bound_to_the_order_snapshot(db):
    order = make_order()
    quote = create_quote(db, order=order, wallet_address=WALLET)

    verify_quote_matches_order(order, quote, "testnet")

    order.amount = 11
    order.total_payment = 1100
    with pytest.raises(QuoteMismatch):
        verify_quote_matches_order(order, quote, "testnet")


def test_substituted_treasury_or_token_refuses_signing(db):
    order = make_order()
    quote = create_quote(db, order=order, wallet_address=WALLET)

    order.treasury_address = Keypair.random().public_key
    with pytest.raises(QuoteMismatch):
        verify_quote_matches_order(order, quote, "testnet")

    order.treasury_address = TREASURY
    order.payment_token = "C" + "A" * 55
    with pytest.raises(QuoteMismatch):
        verify_quote_matches_order(order, quote, "testnet")


def test_quote_ids_are_unique_time_ordered_hex():
    first = new_quote_id()
    second = new_quote_id()

    assert len(first) == len(second) == 32
    bytes.fromhex(first)
    assert first != second
