"""Money boundary validation tests (OpenSpec 5.1)."""

from decimal import Decimal

import pytest

from api.v1.services.money import (
    MoneyError,
    display_minor,
    display_money,
    display_string_minor,
    from_minor,
    multiply_minor,
    to_minor,
)


@pytest.mark.parametrize(
    "value",
    [
        6.5,  # float on purpose
        float("nan"),
        float("inf"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-1"),
        -1,
        "0",
        0,
        "abc",
        None,
        True,
    ],
)
def test_to_minor_rejects_invalid_inputs(value):
    with pytest.raises(MoneyError):
        to_minor(value, "EUR")


def test_to_minor_quantizes_half_up_once():
    assert to_minor("6.5", "EUR") == 650
    assert to_minor(Decimal("6.505"), "EUR") == 651
    assert to_minor("1", "XLM") == 10_000_000
    assert to_minor("0", "EUR", allow_zero=True) == 0


def test_boundary_conversions_round_trip():
    assert from_minor(650, "EUR") == Decimal("6.50")
    assert display_minor(650, "EUR") == Decimal("6.50")
    assert display_minor(10_000_000, "XLM") == 10_000_000
    assert multiply_minor(650, 3) == 1950


def test_multiply_requires_integers():
    with pytest.raises(MoneyError):
        multiply_minor(Decimal("1"), 2)
    with pytest.raises(MoneyError):
        multiply_minor(-1, 2)


def test_display_string_minor_keeps_the_scale_exact():
    """XLM is 7 decimals, fiat is 2; the string is never a float."""
    assert display_string_minor(90_597_764, "XLM") == "9.0597764"
    assert display_string_minor(9_059_776_400, "XLM") == "905.9776400"
    assert display_string_minor(91_160_196, "XLM") == "9.1160196"
    assert display_string_minor(9_116_019_600, "XLM") == "911.6019600"
    assert display_string_minor(650, "EUR") == "6.50"
    assert display_string_minor(1, "EUR") == "0.01"
    assert display_string_minor(0, "XLM") == "0.0000000"
    assert display_string_minor(None, "XLM") is None


def test_display_money_pairs_the_amount_with_its_currency():
    display, currency = display_money(90_597_764, "xlm")
    assert display == "9.0597764"
    assert currency == "XLM"

    display, currency = display_money(650, None)
    assert display == "6.50"
    assert currency == "EUR"
