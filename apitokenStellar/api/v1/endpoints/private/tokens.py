from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from starlette import status

from api.v1 import roles
from api.v1.base.base import _can_access_roles
from api.v1.base.base_invest import (
    _get_invest_by_id_obligatory,
    _get_invest_by_slug_obligatory,
)
from api.v1.base.base_login import (
    UserCurrentLogin,
    _get_user_login,
    require_invest_scope,
)
from api.v1.base.base_user import _get_user_by_id

from api.v1.deps import _get_db
from api.v1.models import models_invest
from api.v1.services.orders import CRYPTO_KIND, create_order
from api.v1.services.quotes import create_quote
from api.v1.services.access import require_invest_access
from api.v1.services.signed_mint import sign_quote

router = APIRouter()


@router.get("/contract_address/{invest_id}")
def get_contract_address(
    *,
    db: Session = Depends(_get_db),
    current_user: UserCurrentLogin = Depends(_get_user_login),
    access: Any = Depends(
        _can_access_roles(roles_can_access=[roles.ROLE_ADMIN, roles.ROLE_USER])
    ),
    invest_scope: Any = Depends(require_invest_scope()),
    invest_id: int,
):
    invest = _get_invest_by_id_obligatory(
        db=db,
        invest_id=invest_id,
    )
    if not invest.contract_address:
        # el invest existe pero todavía no tiene contrato LunarXY desplegado.
        # Se responde 404 con un detalle distinto para no devolver una dirección
        # global o de otro invest en su lugar.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.Invest contract not deployed",
        )
    return {"contract_address": invest.contract_address}


@router.get("/mint_signature_token_stellar/{invest_id}")
def mint_signature_token_stellar(
    *,
    db: Session = Depends(_get_db),
    current_user: UserCurrentLogin = Depends(_get_user_login),
    access: Any = Depends(
        _can_access_roles(roles_can_access=[roles.ROLE_ADMIN, roles.ROLE_USER])
    ),
    invest_scope: Any = Depends(require_invest_scope()),
    invest_id: str = "",
    address: str,
    amount: int,
):
    """Issue a v2 self-service mint authorization for the caller's own wallet.

    Creates a crypto order and a persisted, single-use quote, then signs the
    237-byte tag-2 preimage with the investor's wallet as `caller`. The contract
    credits the caller, so the minted tokens belong to the paying wallet. No
    custodial position is created: custody exists only for the fiat flow.

    The client submits the transaction itself with the returned arguments:
    `user_mint_with_token(caller, amount, payment_token, treasury,
    total_payment, quote_id, nonce, expires_at, signature)`.
    """
    db_user = _get_user_by_id(db=db, user_id=current_user.id)
    if not db_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="server.User not found"
        )

    if db_user.wallet_address != address:
        raise HTTPException(
            status_code=status.HTTP_406_NOT_ACCEPTABLE,
            detail="server.The address is not valid",
        )

    order, residual = create_order(
        db,
        user_id=int(current_user.id),
        invest_id=int(invest_id),
        num_tokens=amount,
        kind=CRYPTO_KIND,
    )

    invest = (
        db.query(models_invest.Invest)
        .filter(models_invest.Invest.id == int(order.invest_id))
        .first()
    )

    quote = create_quote(
        db, order=order, wallet_address=address, rounding_residual=residual
    )
    # The signature is the authorization; the order moves to `submitted` in the
    # same commit that consumes the quote.
    order.status = "submitted"

    signed = sign_quote(
        db,
        quote=quote,
        order=order,
        invest=invest,
        user=db_user,
        wallet_address=address,
    )

    return {
        "order_id": order.id,
        "quote_id": signed["quote_id"],
        "amount": signed["amount"],
        "payment_amount": signed["total_payment"],
        "total_payment": signed["total_payment"],
        "nonce": signed["nonce"],
        "expires_at": signed["expires_at"],
        "uid": int(current_user.id),
        "signature": signed["signature"],
        "signer_public_key": signed["signer_public_key"],
        "payment_token": signed["payment_token"],
        "treasury": signed["treasury"],
        "contract": signed["contract"],
        "caller": signed["caller"],
        "network": signed["network"],
        "network_id": signed["network_id"],
        "function": signed["function"],
    }


@router.get("/phase_tokens_data/{invest_slug}")
def phase_tokens_data(
    *,
    request: Request,
    db: Session = Depends(_get_db),
    current_user: UserCurrentLogin = Depends(_get_user_login),
    access: Any = Depends(
        _can_access_roles(roles_can_access=[roles.ROLE_ADMIN, roles.ROLE_USER])
    ),
    invest_slug: str = "",
):
    invest = _get_invest_by_slug_obligatory(
        db=db,
        slug=invest_slug,
    )
    # The route names the invest by slug, so the scope check resolves it here
    # instead of in the dependency (which reads an `invest_id` path parameter).
    require_invest_access(db, current_user, invest.id, request)
    q = db.query(models_invest.InvestMintERC20Tokens).filter(
        models_invest.InvestMintERC20Tokens.invest_id == invest.id
    )
    tokens_data = q.all()
    if not tokens_data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.InvestMintPhases not found",
        )

    return tokens_data


@router.get("/check_transaction/{invest_id}/{tx_hash}/{signature_documents_id}")
async def check_transaction(
    *,
    db: Session = Depends(_get_db),
    current_user: UserCurrentLogin = Depends(_get_user_login),
    access: Any = Depends(
        _can_access_roles(roles_can_access=[roles.ROLE_ADMIN, roles.ROLE_USER])
    ),
    invest_id: int,
    tx_hash: str,
    signature_documents_id: int = 0,
):
    """Deprecated: unverified event-amount credit.

    It credited whatever `amount` the event carried, without checking the
    transaction against the order. Confirmation now happens through
    `POST /v1/private/marketplace/buy_tokens/{order_id}/confirm`, which verifies
    the invocation and enforces hash and order uniqueness.
    """
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail=(
            "server.Unverified transaction credit is disabled; "
            "confirm the order with its transaction hash"
        ),
    )
