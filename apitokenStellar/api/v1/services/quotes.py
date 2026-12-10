"""Persisted, expiring, single-use mint quotes.

A signature is only worth what the quote behind it commits to. The quote is the
server's own record of "this wallet may mint this many tokens for this exact
integer total, until this instant, once". It is created from a stored order and
the selected network — never from caller-supplied prices, token addresses or
treasury addresses — so a client cannot substitute any of those values and get
them signed.

Money is integer minor units end to end. `total_payment == amount * unit_price`
is validated here, again by a database CHECK, and the quote carries a 16-byte
`quote_id` that the signed preimage binds.
"""

import os
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional, Tuple

from sqlalchemy.orm import Session

from api.v1.models.models_security import MintQuote
from blockchain.stellar.mint_preimage import PreimageError, quote_id_bytes
from blockchain.stellar.network import (
    current_network_name,
    is_account_address,
    is_contract_address,
)
from blockchain.stellar.stellar_utils import resolve_payment_token_address

# Limits are policy, not arithmetic: a quote above either bound is refused
# before anything is persisted or signed. `MAX_QUOTE_TOTAL_PAYMENT` is the i128
# bound the contract can receive.
MAX_QUOTE_AMOUNT = 10**15
MAX_QUOTE_TOTAL_PAYMENT = 2**127 - 1

# A self-service (crypto) quote is authorised twice in the wallet — `approve` on
# the payment token, then `user_mint_with_token` on the invest contract — and the
# first signature has to be confirmed on chain before the second one is
# simulated. The window therefore covers two wallet prompts plus at least one
# ledger close, which 5 minutes did not: the mint simulation then hit
# `check_quote_not_expired` and surfaced only as an opaque contract panic. 15
# minutes bounds how long a quoted price stays executable; callers that need
# another window pass `ttl_seconds` (still capped by `MAX_QUOTE_TTL_SECONDS`).
DEFAULT_QUOTE_TTL_SECONDS = 900
MAX_QUOTE_TTL_SECONDS = 3600

ROUNDING_QUANTUM = Decimal("1")
# The residual is stored as an integer number of millionths of a minor unit, so
# a half-up adjustment on a decimal price still fits BIGINT exactly.
RESIDUAL_SCALE = Decimal(10**6)


class QuoteError(Exception):
    """Base class for quote refusals. `code` is stable for API clients."""

    code = "quote_error"


class InvalidAmount(QuoteError):
    code = "invalid_amount"


class UnknownQuote(QuoteError):
    code = "unknown_quote"


class QuoteExpired(QuoteError):
    code = "quote_expired"


class QuoteConsumed(QuoteError):
    code = "quote_consumed"


class QuoteMismatch(QuoteError):
    code = "quote_mismatch"


def _utcnow() -> datetime:
    """Naive UTC, matching how SQLAlchemy stores DATETIME on SQLite/MySQL."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def new_quote_id() -> str:
    """A time-ordered UUIDv7 as 32 hex characters (the preimage's 16 bytes)."""
    raw = bytearray(os.urandom(16))
    millis = int(time.time() * 1000) & ((1 << 48) - 1)
    raw[0:6] = millis.to_bytes(6, "big")
    raw[6] = (raw[6] & 0x0F) | 0x70  # version 7
    raw[8] = (raw[8] & 0x3F) | 0x80  # RFC 4122 variant
    return bytes(raw).hex()


def _as_decimal(value) -> Decimal:
    if isinstance(value, bool):
        raise InvalidAmount("amount is not a number")
    if isinstance(value, Decimal):
        decimal = value
    elif isinstance(value, int):
        decimal = Decimal(value)
    else:
        try:
            decimal = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise InvalidAmount("amount is not a number") from exc
    if not decimal.is_finite():
        raise InvalidAmount("amount must be finite")
    return decimal


def validate_amount(value) -> int:
    """Return `value` as a positive integer within the configured maximum.

    Rejects booleans, non-finite decimals/floats, fractional values, zero,
    negatives and anything above `MAX_QUOTE_AMOUNT`.
    """
    decimal = _as_decimal(value)
    if decimal != decimal.to_integral_value():
        raise InvalidAmount("amount must be a whole number of minor units")
    amount = int(decimal)
    if amount <= 0:
        raise InvalidAmount("amount must be positive")
    if amount > MAX_QUOTE_AMOUNT:
        raise InvalidAmount("amount exceeds the configured maximum")
    return amount


def quantize_price(value) -> Tuple[int, int]:
    """Convert an external decimal price to integer minor units, half up.

    Returns `(minor_units, residual)`, where `residual` is expressed in
    millionths of a minor unit so it can be stored as an integer. This is the
    *only* rounding boundary in the money path: the residual is recorded on the
    quote for audit and nothing downstream rounds again. Half-up is deliberate
    and reproducible.
    """
    decimal = _as_decimal(value)
    quantized = decimal.quantize(ROUNDING_QUANTUM, rounding=ROUND_HALF_UP)
    if quantized <= 0:
        raise InvalidAmount("unit price must be positive")
    if quantized > MAX_QUOTE_TOTAL_PAYMENT:
        raise InvalidAmount("unit price exceeds the representable maximum")
    residual = ((decimal - quantized) * RESIDUAL_SCALE).quantize(
        ROUNDING_QUANTUM, rounding=ROUND_HALF_UP
    )
    return int(quantized), int(residual)


def derive_payment_context(order, network_name: Optional[str] = None) -> Tuple[str, str]:
    """Payment token and treasury for an order on the selected network.

    Both values come from the stored order, resolved against the network
    selector: the payment token is mapped to its Stellar Asset Contract address
    for the selected chain (the native marker `native` has no address of its
    own), and the treasury is the order's treasury address, validated as a
    Stellar address. Configuration is never consulted for either value.
    """
    selected = network_name or current_network_name()

    order_network = str(getattr(order, "network", "") or "").strip()
    if order_network != selected:
        raise QuoteMismatch("order belongs to a different Stellar network")

    payment_token = resolve_payment_token_address(order.payment_token)
    if not payment_token or not is_contract_address(payment_token):
        raise QuoteMismatch("payment token is not a contract address on this network")

    treasury = str(order.treasury_address or "").strip()
    if not (is_account_address(treasury) or is_contract_address(treasury)):
        raise QuoteMismatch("treasury address is invalid")

    return payment_token, treasury


def verify_quote_matches_order(
    order, quote: MintQuote, network_name: Optional[str] = None
) -> Tuple[str, str]:
    """Re-derive the order's context and require the quote to match it.

    Called immediately before signing. If anything the quote committed to has
    changed in the order — amount, unit price, total, network, payment token or
    treasury — the quote is stale and no signature is produced.
    """
    if order is None or str(order.id) != str(quote.order_id):
        raise QuoteMismatch("quote does not belong to this order")
    if int(order.user_id) != int(quote.user_id):
        raise QuoteMismatch("quote does not belong to this user")
    if int(order.invest_id) != int(quote.invest_id):
        raise QuoteMismatch("quote does not belong to this investment")

    selected = network_name or current_network_name()
    if str(order.network) != selected or str(quote.network) != selected:
        raise QuoteMismatch("quote belongs to a different Stellar network")

    if (
        int(order.amount) != int(quote.amount)
        or int(order.unit_price) != int(quote.unit_price)
        or int(order.total_payment) != int(quote.total_payment)
    ):
        raise QuoteMismatch("quote totals no longer match the order")

    payment_token, treasury = derive_payment_context(order, selected)
    if payment_token != quote.payment_token:
        raise QuoteMismatch("payment token no longer matches the order")
    if treasury != quote.treasury_address:
        raise QuoteMismatch("treasury no longer matches the order")

    return payment_token, treasury


def create_quote(
    db: Session,
    *,
    order,
    wallet_address: str,
    rounding_residual: int = 0,
    ttl_seconds: Optional[int] = None,
    now: Optional[datetime] = None,
) -> MintQuote:
    """Persist a quote for `order`, bound to it and to the selected network."""
    created_at = now or _utcnow()

    amount = validate_amount(order.amount)
    unit_price = validate_amount(order.unit_price)
    total_payment = amount * unit_price
    if total_payment <= 0:
        raise InvalidAmount("total payment must be positive")
    if total_payment > MAX_QUOTE_TOTAL_PAYMENT:
        raise InvalidAmount("total payment exceeds the representable maximum")
    if int(order.total_payment) != total_payment:
        raise QuoteMismatch("order total does not equal amount times unit price")

    if not isinstance(rounding_residual, int) or isinstance(rounding_residual, bool):
        raise InvalidAmount("rounding residual must be an integer")

    wallet = str(wallet_address or "").strip()
    if not is_account_address(wallet):
        raise QuoteMismatch("wallet address is invalid")
    if order.wallet_address and str(order.wallet_address) != wallet:
        raise QuoteMismatch("wallet does not match the order")

    payment_token, treasury = derive_payment_context(order)

    ttl = DEFAULT_QUOTE_TTL_SECONDS if ttl_seconds is None else int(ttl_seconds)
    if ttl <= 0 or ttl > MAX_QUOTE_TTL_SECONDS:
        raise InvalidAmount("quote lifetime is out of range")

    quote = MintQuote(
        quote_id=new_quote_id(),
        user_id=int(order.user_id),
        invest_id=int(order.invest_id),
        order_id=str(order.id),
        wallet_address=wallet,
        amount=amount,
        unit_price=unit_price,
        total_payment=total_payment,
        rounding_residual=rounding_residual,
        payment_token=payment_token,
        treasury_address=treasury,
        network=str(order.network),
        expires_at=created_at + timedelta(seconds=ttl),
        date_created=created_at,
    )
    db.add(quote)
    db.flush()
    return quote


def load_quote(db: Session, quote_id: str) -> MintQuote:
    quote = (
        db.query(MintQuote)
        .filter(MintQuote.quote_id == str(quote_id or "").strip())
        .first()
    )
    if quote is None:
        raise UnknownQuote("quote was not issued by this server")
    return quote


def consume_quote(
    db: Session, quote_id: str, *, now: Optional[datetime] = None
) -> MintQuote:
    """Claim a quote exactly once with a conditional update.

    The `WHERE consumed_at IS NULL AND expires_at > now` predicate makes the
    claim atomic under concurrency: two callers racing for the same quote see
    one row updated and one row rejected.
    """
    consumed_at = now or _utcnow()
    quote = load_quote(db, quote_id)

    if quote.consumed_at is not None:
        raise QuoteConsumed("quote has already been used")
    if quote.expires_at <= consumed_at:
        raise QuoteExpired("quote has expired")

    updated = (
        db.query(MintQuote)
        .filter(
            MintQuote.id == quote.id,
            MintQuote.consumed_at.is_(None),
            MintQuote.expires_at > consumed_at,
        )
        .update({"consumed_at": consumed_at}, synchronize_session=False)
    )
    if updated != 1:
        db.refresh(quote)
        if quote.consumed_at is not None:
            raise QuoteConsumed("quote has already been used")
        raise QuoteExpired("quote has expired")

    db.refresh(quote)
    return quote


def ensure_quote_is_usable(quote: MintQuote, *, now: Optional[datetime] = None) -> None:
    """Cheap pre-check so a dead quote fails before any RPC call is made."""
    current = now or _utcnow()
    if quote.consumed_at is not None:
        raise QuoteConsumed("quote has already been used")
    if quote.expires_at <= current:
        raise QuoteExpired("quote has expired")
    try:
        quote_id_bytes(quote.quote_id)
    except PreimageError as exc:
        raise QuoteMismatch("quote id is malformed") from exc
