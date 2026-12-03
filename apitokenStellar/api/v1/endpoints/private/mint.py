"""Signed-mint quote and signing endpoints.

`POST /quote` issues a persisted quote for an existing order; `POST /sign`
turns that quote into a v2 mint authorization. Neither endpoint accepts a price,
a payment token, a treasury or a contract address from the client: those come
from the stored order and the network selector.
"""

import calendar
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette import status

from api.v1 import roles
from api.v1.base.base import _can_access_roles
from api.v1.base.base_login import (
    UserCurrentLogin,
    _get_user_login,
    _require_sensitive_eligibility,
)
from api.v1.deps import _get_db
from api.v1.models import models_invest, models_security, models_user
from api.v1.services.quotes import (
    InvalidAmount,
    QuoteConsumed,
    QuoteError,
    QuoteExpired,
    QuoteMismatch,
    UnknownQuote,
    create_quote,
    load_quote,
)
from api.v1.services.signed_mint import sign_quote

router = APIRouter()

_QUOTE_STATUS = {
    InvalidAmount: status.HTTP_400_BAD_REQUEST,
    UnknownQuote: status.HTTP_404_NOT_FOUND,
    QuoteExpired: status.HTTP_409_CONFLICT,
    QuoteConsumed: status.HTTP_409_CONFLICT,
    QuoteMismatch: status.HTTP_409_CONFLICT,
}


class QuoteRequest(BaseModel):
    order_id: str


class SignRequest(BaseModel):
    quote_id: str


def _quote_http_error(exc: QuoteError) -> HTTPException:
    return HTTPException(
        status_code=_QUOTE_STATUS.get(type(exc), status.HTTP_400_BAD_REQUEST),
        detail=f"server.Quote rejected: {exc.code}",
    )


def _current_user_row(db: Session, current_user: UserCurrentLogin) -> models_user.User:
    user = (
        db.query(models_user.User)
        .filter(models_user.User.id == int(current_user.id))
        .first()
    )
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="server.User not found"
        )
    return user


def _wallet_of(user: models_user.User) -> str:
    wallet = str(user.wallet_address or "").strip()
    if not wallet:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.User has no bound wallet",
        )
    return wallet


@router.post("/quote")
def create_mint_quote(
    payload: QuoteRequest,
    *,
    db: Session = Depends(_get_db),
    current_user: UserCurrentLogin = Depends(_get_user_login),
    access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_USER])),
    eligibility: UserCurrentLogin = Depends(_require_sensitive_eligibility),
):
    """Issue a persisted, expiring, single-use quote for an existing order."""
    order = (
        db.query(models_security.InvestOrder)
        .filter(models_security.InvestOrder.id == str(payload.order_id).strip())
        .first()
    )
    if not order or int(order.user_id) != int(current_user.id):
        # A foreign order is indistinguishable from a missing one.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="server.Order not found"
        )

    user = _current_user_row(db, current_user)
    wallet = _wallet_of(user)

    try:
        quote = create_quote(db, order=order, wallet_address=wallet)
    except QuoteError as exc:
        raise _quote_http_error(exc) from exc

    db.commit()

    return {
        "quote_id": quote.quote_id,
        "network": quote.network,
        "contract": order.contract_address,
        "payment_token": quote.payment_token,
        "treasury": quote.treasury_address,
        "wallet": quote.wallet_address,
        "amount": int(quote.amount),
        "unit_price": int(quote.unit_price),
        "total_payment": int(quote.total_payment),
        "rounding_residual": int(quote.rounding_residual),
        "expires_at": calendar.timegm(quote.expires_at.utctimetuple()),
    }


@router.post("/sign")
def sign_mint_quote(
    payload: SignRequest,
    *,
    db: Session = Depends(_get_db),
    current_user: UserCurrentLogin = Depends(_get_user_login),
    access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_USER])),
    eligibility: UserCurrentLogin = Depends(_require_sensitive_eligibility),
):
    """Sign one quote and consume it. No signature escapes on any failure."""
    try:
        quote = load_quote(db, payload.quote_id)
    except QuoteError as exc:
        raise _quote_http_error(exc) from exc

    if int(quote.user_id) != int(current_user.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="server.Quote not found"
        )

    user = _current_user_row(db, current_user)
    wallet = _wallet_of(user)

    invest = (
        db.query(models_invest.Invest)
        .filter(models_invest.Invest.id == int(quote.invest_id))
        .first()
    )
    order = (
        db.query(models_security.InvestOrder)
        .filter(models_security.InvestOrder.id == str(quote.order_id))
        .first()
    )
    if not invest or not order:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Quote points at a missing order or investment",
        )

    return sign_quote(
        db,
        quote=quote,
        order=order,
        invest=invest,
        user=user,
        wallet_address=wallet,
    )
