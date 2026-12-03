"""Money boundary helpers.

Storage and arithmetic use integer minor units. `Decimal` exists only here, at
the edges: external inputs are parsed and quantized once, and responses are
converted back once. Nothing downstream sees a float.

Scales:
    EUR / USD / GBP  2 decimals (cents)
    XLM              7 decimals (stroops)

`display_minor` preserves the existing JSON contract: fiat values are returned
as decimal numbers and XLM values as the integer stroop amount the legacy
screens already receive.
"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Union

from fastapi import HTTPException
from starlette import status

CURRENCY_SCALES = {"EUR": 2, "USD": 2, "GBP": 2, "XLM": 7}
DEFAULT_FIAT_CURRENCY = "EUR"

NumberInput = Union[int, str, Decimal]


class MoneyError(ValueError):
    """A value cannot be represented as integer minor units."""


def normalize_currency(value, default: str = DEFAULT_FIAT_CURRENCY) -> str:
    currency = str(value or default).strip().upper()
    if currency not in CURRENCY_SCALES:
        raise MoneyError("unsupported currency")
    return currency


def scale_for(currency: str) -> int:
    try:
        return CURRENCY_SCALES[normalize_currency(currency)]
    except MoneyError:
        raise
    except KeyError as exc:  # pragma: no cover - normalize already checks
        raise MoneyError("unsupported currency") from exc


def _as_decimal(value: NumberInput) -> Decimal:
    if isinstance(value, bool):
        raise MoneyError("boolean is not a monetary amount")
    if isinstance(value, float):
        # Floats are rejected on purpose: binary fractions have no exact minor
        # unit and silently introduce rounding drift.
        raise MoneyError("float is not accepted; use Decimal or a string")
    if isinstance(value, Decimal):
        decimal = value
    elif isinstance(value, int):
        decimal = Decimal(value)
    elif isinstance(value, str):
        try:
            decimal = Decimal(value.strip())
        except (InvalidOperation, ValueError) as exc:
            raise MoneyError("not a number") from exc
    else:
        raise MoneyError("unsupported monetary input")
    if not decimal.is_finite():
        raise MoneyError("amount must be finite")
    return decimal


def to_minor(
    value: NumberInput,
    currency: str = DEFAULT_FIAT_CURRENCY,
    *,
    allow_zero: bool = False,
) -> int:
    """Convert an external amount to integer minor units, half-up.

    Rejects floats, non-finite values, negatives and (by default) zero.
    """
    decimal = _as_decimal(value)
    minor = decimal.scaleb(scale_for(currency)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    amount = int(minor)
    if amount < 0:
        raise MoneyError("amount cannot be negative")
    if amount == 0 and not allow_zero:
        raise MoneyError("amount must be positive")
    return amount


def to_minor_http(
    value: NumberInput,
    currency: str = DEFAULT_FIAT_CURRENCY,
    *,
    allow_zero: bool = False,
) -> int:
    """`to_minor` for request boundaries: invalid input is a 422, never a 500."""
    try:
        return to_minor(value, currency, allow_zero=allow_zero)
    except MoneyError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="server.Invalid monetary amount",
        ) from exc


def from_minor(amount: int, currency: str = DEFAULT_FIAT_CURRENCY) -> Decimal:
    if not isinstance(amount, int) or isinstance(amount, bool):
        raise MoneyError("minor units must be an integer")
    return Decimal(amount).scaleb(-scale_for(currency))


def display_minor(amount, currency: str = DEFAULT_FIAT_CURRENCY):
    """Boundary conversion for API responses.

    Fiat is returned as a decimal number; XLM keeps the integer stroop amount
    the existing investor screens receive, so the JSON contract does not change.
    """
    if amount is None:
        return None
    minor = int(amount)
    normalized = normalize_currency(currency)
    if normalized == "XLM":
        return minor
    return from_minor(minor, normalized)


def multiply_minor(unit_minor: int, quantity: int) -> int:
    """Exact integer product for price-per-unit times quantity."""
    if not isinstance(unit_minor, int) or not isinstance(quantity, int):
        raise MoneyError("minor arithmetic requires integers")
    result = unit_minor * quantity
    if result < 0:
        raise MoneyError("money cannot be negative")
    return result
