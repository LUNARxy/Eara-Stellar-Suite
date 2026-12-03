"""Integer unit-price computation for a mint phase.

The price is the one value that must be identical when the order is created and
when the mint is signed. It is computed once, stored on the order as integer
minor units, and reused by the quote; nothing recomputes it later.

The external feed speaks decimals, so this is the one explicit conversion
boundary: `Decimal` in, quantized integer out with the residual recorded on the
quote. A feed failure is fatal (`503`), never an estimated price: the total is
part of the signed preimage the contract verifies.
"""

import logging
from decimal import Decimal
from typing import Tuple

from fastapi import HTTPException
from sqlalchemy.orm import Session
from starlette import status

from api.v1.models import models_invest
from api.v1.services.quotes import InvalidAmount, quantize_price
from api.v1.services.money import MoneyError, scale_for
from blockchain.nft_utils import get_api_crypto_fiat_price

PRICE_TOKEN_SYMBOL = "XLM"


def payment_token_row(db: Session, invest_id: int) -> models_invest.InvestMintERC20Tokens:
    """The investment's payment-token configuration row (native XLM)."""
    row = (
        db.query(models_invest.InvestMintERC20Tokens)
        .filter(models_invest.InvestMintERC20Tokens.invest_id == invest_id)
        .filter(models_invest.InvestMintERC20Tokens.token_symbol == PRICE_TOKEN_SYMBOL)
        .first()
    )
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.InvestMintERC20Tokens not found",
        )
    return row


def compute_unit_price(
    phase, tokens_row: models_invest.InvestMintERC20Tokens
) -> Tuple[int, int]:
    """Unit price in payment-token minor units, plus the rounding residual.

    `phase.price_fiat` is fiat per token base unit and the feed returns payment
    token per fiat, so their product is payment token per token base unit.
    """
    if phase.price_fiat is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Phase has no price configured",
        )

    try:
        token_per_fiat = get_api_crypto_fiat_price(
            phase.symbol_fiat, tokens_row.token_symbol
        )
    except RuntimeError as exc:
        logging.error(
            "Price feed unavailable for %s->%s (phase %s): %s",
            phase.symbol_fiat,
            tokens_row.token_symbol,
            phase.phase,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Price feed unavailable",
        ) from exc

    try:
        fiat_scale = scale_for(phase.symbol_fiat or "EUR")
    except MoneyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Unsupported fiat currency",
        ) from exc

    raw = (
        (Decimal(int(phase.price_fiat)) / (Decimal(10) ** fiat_scale))
        * Decimal(str(token_per_fiat))
        * (Decimal(10) ** int(tokens_row.token_decimals))
    )
    fee_percent = Decimal(str(phase.fee_percent or 0))
    if fee_percent > 0:
        raw = raw * (Decimal(1) + fee_percent / Decimal(100))

    try:
        return quantize_price(raw)
    except InvalidAmount as exc:
        logging.error("Computed unit price is invalid for phase %s: %s", phase.phase, exc)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Unit price is invalid",
        ) from exc
