"""Money boundary validation tests (OpenSpec 5.1)."""

from decimal import Decimal

import pytest

from api.v1.services.money import (
    MoneyError,
    display_minor,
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
