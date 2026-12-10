import logging
from typing import Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import func, or_, asc
from starlette import status
from datetime import datetime

from api.v1 import roles, const
from api.v1.base.base import _can_access_roles, Object

from api.v1.base.base_invest import _get_total_num_tokens_sold_this_round, _get_num_tokens_in_date
from api.v1.base.base_invest_mint_phases import _get_actual_phase_or_next, _get_actual_phase
from api.v1.base.base_login import (
    UserCurrentLogin,
    _get_user_login,
    require_invest_scope,
)
from api.v1.base.base_portfolio import _get_users_invest_refund
from api.v1.base.base_user import _get_user_by_id

from api.v1.deps import _get_db
from api.v1.database import SessionLocal
from api.v1.models import models_user, models_invest, models_security
from api.v1.services.confirmations import (
    normalize_tx_hash,
    prepare_receipt,
    process_confirmation,
    reconcile_by_hash,
)
from api.v1.services.fiat_issuance import approve_and_issue
from api.v1.services.custodial_delivery import deliver_position, get_position
from api.v1.services.idempotency import run_idempotent
from api.v1.services.access import require_invest_access
from api.v1.services.money import display_minor, display_string_minor
from api.v1.services.orders import (
    CREATED,
    CRYPTO_KIND,
    FAILED,
    FIAT_KIND,
    attach_proof,
    create_order,
    get_order,
    reject_order,
)
from api.v1.services import audit, document_storage
from blockchain.nft_utils import MIN_RELAYER_XLM
from blockchain.stellar.network import current_network_name
from blockchain.stellar.stellar_utils import get_spendable_xlm_balance
from config import EARASTELLAR_PROMOTER
from stellar_sdk.exceptions import NotFoundError
from vault.vault_client import SecretBackendError, SecretNotFoundError, get_vault_client

router = APIRouter()


#########################################################################################################
#   FUNCIONES TIPO GET
#########################################################################################################
@router.get("/promoter_contribution/list/{invest_id}")
def read_invest_promoter_contribution_list(
        *,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_ADMIN])),
        invest_scope: Any = Depends(require_invest_scope()),

        invest_id: int
):
    """
    Se recupera la lista de contribuciones del promotor a la inversion
    """
    # comprobamos que exista el invest_id
    invest_project = db.query(models_invest.Invest).filter(models_invest.Invest.id == invest_id).first()
    if not invest_project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="server.Invest not found")

    q = db.query(models_user.UsersInvest.invest_id, models_user.UsersInvest.num_tokens, models_user.UsersInvest.price_token, models_user.UsersInvest.currency, models_user.UsersInvest.date_created, models_user.UsersInvest.phase)
    q = q.filter(models_user.UsersInvest.invest_id == invest_id)
    q = q.filter(models_user.UsersInvest.user_id == EARASTELLAR_PROMOTER)
    list_contributions = q.all()

    list_contributions_out = []
    for item in list_contributions:
        aux = Object()
        aux.invest_id = item.invest_id
        aux.num_tokens = item.num_tokens
        aux.price_token = display_minor(item.price_token, item.currency)
        aux.phase = item.phase
        aux.date_created = item.date_created
        list_contributions_out.append(aux)

    # se recupera la fase actual de minteo de un proyecto
    data_phase = _get_actual_phase_or_next(db=db, invest_id=invest_id, is_obligatory=True)
    # se recuperan los tokens comprados por los usuarios para ver el maximo de token que quedan
    sold_tokens_phase = _get_num_tokens_in_date(db=db,  phase=data_phase.phase, invest_id=invest_id)['num_tokens']

    # Custodial mints credit the invest treasury, not the promoter's wallet, so
    # the console has to show where the tokens actually are. The address is
    # derived from the relayer key in Vault; a missing key means no mint can
    # happen, hence treasury_wallet stays null instead of raising here.
    treasury_wallet = None
    treasury_spendable_xlm = None
    treasury_is_funded = None
    if invest_project.contract_address:
        try:
            treasury_wallet = get_vault_client().get_invest_relayer_address(invest_id)
        except (SecretNotFoundError, SecretBackendError):
            treasury_wallet = None

        # Surface the balance up front: an unfunded treasury makes every mint
        # fail, and finding out at submission time wastes an operator click and
        # a signed message. This is informational only — the mint re-checks it.
        if treasury_wallet:
            try:
                treasury_spendable_xlm = float(get_spendable_xlm_balance(treasury_wallet))
                treasury_is_funded = treasury_spendable_xlm >= float(MIN_RELAYER_XLM)
            except NotFoundError:
                # The account was never funded, which is the clearest case of
                # "cannot pay a fee": report it as unfunded, not as unknown.
                treasury_spendable_xlm = 0.0
                treasury_is_funded = False
            except Exception as exc:
                # Horizon down is not a mint-blocking condition here; just leave
                # the fields null and let the console omit the warning.
                logging.warning("Could not read treasury balance for %s: %s", treasury_wallet, exc)

    return {
        'is_completed': invest_project.is_completed,
        'list_contributions': list_contributions_out,
        'actual_phase': data_phase.phase,
        'actual_date_start_round': data_phase.date_start_round,
        'actual_date_end_round': data_phase.date_end_round,
        'actual_price_token': data_phase.price_token,
        'actual_num_tokens': data_phase.num_tokens,
        'num_tokens_min_to_buy': data_phase.num_tokens_min_to_buy,
        'actual_remaining_tokens': (data_phase.num_tokens - sold_tokens_phase),
        'treasury_wallet': treasury_wallet,
        'treasury_spendable_xlm': treasury_spendable_xlm,
        'treasury_is_funded': treasury_is_funded,
    }


@router.get("/investors/{invest_id}")
def read_users_investors_projects(
        *,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_ADMIN])),
        invest_scope: Any = Depends(require_invest_scope()),

        invest_id: int,
        refund_type: int = -1  # cuando es -1 es el listado de inversores, cuando es 40 es devoluciones y 42 amortizaciones
):
    # devuelve el listado de inversores con sus tokens y su valor

    # comprobamos que exista el invest_id
    invest_project = db.query(models_invest.Invest).filter(models_invest.Invest.id == invest_id).first()
    if not invest_project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="server.Invest not found")

    # se recuperan todos los usuarios que han invertido en el proyecto
    q = db.query(models_user.UsersInvest.id, models_user.UsersInvest.user_id, models_user.UsersInvest.num_tokens, models_user.UsersInvest.price_token, models_user.UsersInvest.currency,
                 models_user.User.email, models_user.UsersInvest.type, models_user.UsersInvest.parent_id, models_user.UsersInvest.phase)
    q = q.filter(models_user.UsersInvest.invest_id == invest_id)
    q = q.filter(models_user.UsersInvest.user_id == models_user.User.id)
    q = q.filter(or_(models_user.UsersInvest.type == const.USERS_INVEST_TYPE_BUY,
                     models_user.UsersInvest.type == const.USERS_INVEST_TYPE_SOLD,
                     models_user.UsersInvest.type == const.USERS_INVEST_TYPE_REFUND,
                     models_user.UsersInvest.type == const.USERS_INVEST_TYPE_REFUND_PARTIAL,
                     models_user.UsersInvest.type == const.USERS_INVEST_TYPE_CLOSE_PROJECT_REFUND))
    list_user_invest = q.order_by(asc(models_user.UsersInvest.date_created), asc(models_user.UsersInvest.id), asc(models_user.UsersInvest.id)).all()

    list_invest_out = []
    for user_invest in list_user_invest:
        aux = Object()
        aux.user_id = user_invest.user_id
        aux.email = user_invest.email
        aux.user_invest_id = user_invest.id
        aux.value = user_invest.num_tokens * user_invest.price_token
        aux.value_display = display_string_minor(aux.value, user_invest.currency)
        aux.price_token = user_invest.price_token
        aux.price_token_display = display_string_minor(
            user_invest.price_token, user_invest.currency
        )
        aux.currency = user_invest.currency
        aux.num_tokens = user_invest.num_tokens
        aux.phase = user_invest.phase

        if user_invest.type == const.USERS_INVEST_TYPE_BUY:
            list_invest_out.append(aux)
        else:
            if refund_type == -1:
                if user_invest.type == const.USERS_INVEST_TYPE_REFUND:
                    # se restan del listado las devoluciones ya hechas
                    for user_invest_out in list_invest_out:
                        if user_invest_out.user_invest_id == user_invest.parent_id:
                            user_invest_out.num_tokens -= user_invest.num_tokens
                            user_invest_out.value = user_invest_out.num_tokens * user_invest_out.price_token
            else:
                # se restan del listado las devoluciones ya hechas y las ventas
                for user_invest_out in list_invest_out:
                    if user_invest_out.user_invest_id == user_invest.parent_id:
                        user_invest_out.num_tokens -= user_invest.num_tokens
                        user_invest_out.value = user_invest_out.num_tokens * user_invest_out.price_token

    # no devolvemos las que tengan 0 tokens
    list_invest_out = [i for i in list_invest_out if i.num_tokens != 0]

    for user_invest_out in list_invest_out:
        user_invest_out.value = display_minor(
            user_invest_out.value, user_invest_out.currency
        )
        user_invest_out.price_token = display_minor(
            user_invest_out.price_token, user_invest_out.currency
        )

    aux = Object()
    aux.list_users_tokens = list_invest_out

    if refund_type == -1:
        data_phase = _get_actual_phase(db=db, invest_id=invest_id)
        sold_tokens_phase = _get_total_num_tokens_sold_this_round(db=db, invest_id=invest_id, phase=data_phase.phase)
        remaining_tokens = data_phase.num_tokens - sold_tokens_phase
        aux.actual_price_token = data_phase.price_token
        aux.actual_num_tokens = data_phase.num_tokens
        aux.num_tokens_min_to_buy = data_phase.num_tokens_min_to_buy
        aux.actual_remaining_tokens = remaining_tokens
        if data_phase.phase:
            aux.phase = data_phase.phase
        else:
            aux.phase = 'all'
        aux.is_completed = invest_project.is_completed

    return aux


@router.get("/investors_refund/{invest_id}")
def read_investors_refund_list(
        *,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_ADMIN])),
        invest_scope: Any = Depends(require_invest_scope()),

        invest_id: int,
        refund_type: int = const.USERS_INVEST_TYPE_REFUND,
):
    list_refunds = _get_users_invest_refund(db=db,  invest_id=invest_id, refund_type=refund_type)
    list_out = []
    for item in list_refunds:
        aux = Object()
        aux.email = _get_user_by_id(db=db, user_id=item.user_id).email
        aux.user_id = item.user_id
        aux.num_tokens = item.num_tokens
        aux.price_token = item.price_token
        aux.price_token_display = item.price_token_display
        aux.value = item.value
        aux.value_display = item.value_display
        aux.currency = item.currency
        aux.phase = item.phase
        list_out.append(aux)

    return list_out


#########################################################################################################
#   FUNCIONES TIPO POST
#########################################################################################################
@router.post("/promoter_contribution/{invest_id}/{num_tokens}")
def create_invest_promoter_contribution(
        *,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_ADMIN])),
        invest_scope: Any = Depends(require_invest_scope()),

        invest_id: int,
        num_tokens: int,
):
    """Deprecated: direct-mint contribution disabled.

    It issued tokens without a persisted order, a quote or administrator
    verification of a payment proof. A replacement promoter flow that goes
    through the order machine has not been specified yet.
    """
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="server.Direct promoter contributions are disabled; use the order flow",
    )


@router.post("/user_contribution/{invest_id}/{user_id}/{num_tokens}/{user_invest_parent_id}/{signature_documents_id}")
async def create_invest_user_contribution(
        *,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_ADMIN])),
        invest_scope: Any = Depends(require_invest_scope()),

        invest_id: int,
        user_id: int,
        num_tokens: int,
        user_invest_parent_id: int,
        signature_documents_id: str = None
):
    """Deprecated: direct-mint contribution disabled.

    This route minted on behalf of a user without an `invest_order`, a persisted
    quote or a proof verified against that order. Administrator verification now
    happens through `POST /buy_tokens/{order_id}/approve`.
    """
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="server.Direct contributions are disabled; approve a fiat order instead",
    )


@router.post("/user_contribution_refund/{invest_id}/{user_id}/{user_invest_id}")
async def create_invest_user_contribution_refund(
        *,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_ADMIN])),
        invest_scope: Any = Depends(require_invest_scope()),

        invest_id: int,
        user_id: int,
        user_invest_id: int,
        refund_type: int = const.USERS_INVEST_TYPE_REFUND,
        num_tokens: int,
        idempotency_key: str = Header(None, alias="Idempotency-Key"),
):
    # se devuelve la compra de un usuario

    def command():
        # comprobamos que exista el invest_id
        invest_project = db.query(models_invest.Invest).filter(models_invest.Invest.id == invest_id).first()
        if not invest_project:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="server.Invest not found")

        # si el proyecto ya se ha cerrado error
        if invest_project.is_completed:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="server.El proyecto ya se ha cerrado")

        # se recupera la inversion que se va a devolver
        q = db.query(models_user.UsersInvest)
        q = q.filter(models_user.UsersInvest.user_id == user_id)
        q = q.filter(models_user.UsersInvest.invest_id == invest_id)
        q = q.filter(models_user.UsersInvest.id == user_invest_id)
        q = q.filter(models_user.UsersInvest.type == const.USERS_INVEST_TYPE_BUY)
        invest_to_refund = q.first()
        if not invest_to_refund:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="server.No se ha encontrado la inversión")

        # comprobamos que no exista ya una devolución sobre esa inversión y que sume ya el total de tokens
        q = db.query(func.sum(models_user.UsersInvest.num_tokens).label("num_tokens"))
        q = q.filter(models_user.UsersInvest.user_id == user_id)
        q = q.filter(models_user.UsersInvest.invest_id == invest_id)
        q = q.filter(models_user.UsersInvest.parent_id == user_invest_id)
        q = q.filter(or_(models_user.UsersInvest.type == const.USERS_INVEST_TYPE_REFUND,
                         models_user.UsersInvest.type == const.USERS_INVEST_TYPE_REFUND_PARTIAL,
                         models_user.UsersInvest.type == const.USERS_INVEST_TYPE_CLOSE_PROJECT_REFUND))
        num_tokens_already_refund = q.first().num_tokens
        if not num_tokens_already_refund:
            num_tokens_already_refund = 0
        if num_tokens_already_refund + num_tokens > invest_to_refund.num_tokens:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="server.La inversión ya se ha devuelto con anterioridad")

        if refund_type != const.USERS_INVEST_TYPE_REFUND and refund_type != const.USERS_INVEST_TYPE_REFUND_PARTIAL:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="server.El tipo de devolución no es correcto")

        item = models_user.UsersInvest(
            user_id=user_id,
            invest_id=invest_id,
            num_tokens=num_tokens,
            currency=invest_to_refund.currency,
            price_token=invest_to_refund.price_token,
            value=invest_to_refund.price_token * num_tokens,
            fees=0,
            date_created=datetime.now(),
            type=refund_type,
            parent_id=invest_to_refund.id,
            phase=invest_to_refund.phase,
        )
        db.add(item)
        db.commit()
        db.refresh(item)
        return 200, {"ok": True, "user_invest_id": item.id}

    key = idempotency_key or (
        "invest-refund:"
        f"{user_id}:{invest_id}:{user_invest_id}:{num_tokens}:{refund_type}"
    )
    status_code, body, _executed = run_idempotent(
        db,
        key=key,
        command="invest_refund",
        payload={
            "user_id": int(user_id),
            "invest_id": int(invest_id),
            "user_invest_id": int(user_invest_id),
            "num_tokens": int(num_tokens),
            "refund_type": int(refund_type),
        },
        fn=command,
    )
    return JSONResponse(status_code=status_code, content=body)


@router.post("/buy_tokens")
async def buy_tokens(
        *,
        request: Request,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_ADMIN, roles.ROLE_USER])),

        invest_id: int = Form(..., ge=1),
        num_tokens: int = Form(..., ge=1),
        type_buy: int = Form(...),  # 0-> wallet virtual 1->transferencia 2->tarjeta
        signature_documents_id: int = Form(0, ge=0)
):
    """Create a fiat purchase order in `pending_payment`.

    This route used to mint immediately. It now records the order and returns
    it; tokens are issued only after the investor uploads a payment proof and
    an administrator approves the order. `type_buy` is kept as the payment
    method recorded on the order for the administrator's verification.
    """
    # Investors only buy for themselves; an administrator account reaching this
    # route is limited to the invests granted to it.
    if current_user.role == roles.ROLE_ADMIN:
        require_invest_access(db, current_user, invest_id, request)

    order, _residual = create_order(
        db,
        user_id=int(current_user.id),
        invest_id=invest_id,
        num_tokens=num_tokens,
        kind=FIAT_KIND,
    )
    db.commit()
    db.refresh(order)

    return {
        "order_id": order.id,
        "status": order.status,
        "amount": int(order.amount),
        "unit_price": int(order.unit_price),
        "total_payment": int(order.total_payment),
        "payment_token": order.payment_token,
        "treasury": order.treasury_address,
        "network": order.network,
        "phase": order.phase,
        "payment_method": int(type_buy),
    }


@router.get("/buy_tokens/{order_id}")
def read_order(
        *,
        request: Request,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_ADMIN, roles.ROLE_USER])),

        order_id: str,
):
    """Read one order. Owners and administrators only; foreign orders are 404.

    An administrator is additionally limited to the invests granted to them, so
    the order is resolved to its parent invest before anything is returned.
    """
    order = get_order(db, order_id)
    if current_user.role != roles.ROLE_ADMIN:
        if int(order.user_id) != int(current_user.id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="server.Order not found")
    else:
        require_invest_access(db, current_user, order.invest_id, request)

    receipt = (
        db.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.order_id == str(order.id))
        .first()
    )

    return {
        "order_id": order.id,
        "kind": order.kind,
        "status": order.status,
        "amount": int(order.amount),
        "unit_price": int(order.unit_price),
        "total_payment": int(order.total_payment),
        "payment_token": order.payment_token,
        "treasury": order.treasury_address,
        "network": order.network,
        "wallet": order.wallet_address,
        "phase": order.phase,
        "proof_uploaded": bool(order.proof_file),
        "verified_at": order.verified_at,
        "receipt_status": receipt.status if receipt else None,
        "tx_hash": receipt.tx_hash if receipt else None,
        "credited": bool(receipt and receipt.status == "paid"),
    }


class ConfirmRequest(BaseModel):
    tx_hash: str


class ReconcileRequest(BaseModel):
    tx_hash: str


def _run_confirmation(order_id: str, tx_hash: str) -> None:
    """Background confirmation with its own session and a bounded attempt."""
    db = SessionLocal()
    try:
        process_confirmation(db, order_id=order_id, tx_hash=tx_hash)
    except Exception:
        logging.exception("Background confirmation failed for order %s", order_id)
    finally:
        db.close()


@router.post("/buy_tokens/{order_id}/confirm", status_code=status.HTTP_202_ACCEPTED)
def confirm_order(
        *,
        db: Session = Depends(_get_db),
        background_tasks: BackgroundTasks,
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_USER])),

        order_id: str,
        payload: ConfirmRequest,
):
    """Accept a transaction hash and confirm asynchronously.

    The hash format is validated synchronously; everything else happens in the
    background and the client polls `GET /buy_tokens/{order_id}`.
    """
    order = get_order(db, order_id)
    if int(order.user_id) != int(current_user.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="server.Order not found"
        )
    if order.kind != CRYPTO_KIND:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Only crypto orders are confirmed this way",
        )
    if order.status == FAILED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order has already failed",
        )
    if order.status == CREATED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order has no mint authorization",
        )

    tx_hash = normalize_tx_hash(payload.tx_hash)

    def command():
        receipt = prepare_receipt(db, order, tx_hash)
        background_tasks.add_task(_run_confirmation, order.id, tx_hash)
        return status.HTTP_202_ACCEPTED, {
            "order_id": order.id,
            "status": order.status,
            "receipt_status": receipt.status,
            "tx_hash": tx_hash,
        }

    status_code, body, _executed = run_idempotent(
        db,
        key=f"crypto-confirm:{order.id}:{tx_hash}",
        command="crypto_confirm",
        payload={
            "order_id": order.id,
            "tx_hash": tx_hash,
            "user_id": int(current_user.id),
        },
        fn=command,
    )
    return JSONResponse(status_code=status_code, content=body)


@router.post("/buy_tokens/reconcile")
def reconcile_transaction(
        *,
        request: Request,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_ADMIN])),

        payload: ReconcileRequest,
):
    """Re-run confirmation for a hash the backend already recorded.

    The scope check runs against the invest of the receipt's order *before* any
    confirmation work happens.
    """
    normalized = normalize_tx_hash(payload.tx_hash)
    receipt = (
        db.query(models_security.PaymentReceipt)
        .filter(models_security.PaymentReceipt.network == current_network_name())
        .filter(models_security.PaymentReceipt.tx_hash == normalized)
        .first()
    )
    if not receipt:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.No backend receipt for this transaction hash",
        )
    receipt_order = get_order(db, receipt.order_id)
    require_invest_access(db, current_user, receipt_order.invest_id, request)

    result = reconcile_by_hash(db, normalized)
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.No backend receipt for this transaction hash",
        )
    return result


@router.post("/buy_tokens/{order_id}/proof")
def upload_payment_proof(
        *,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_USER])),

        order_id: str,
        file: UploadFile = File(...),
):
    """Attach the fiat payment proof to a `pending_payment` order."""
    order = get_order(db, order_id)
    order = attach_proof(
        db, order=order, upload=file, user_id=int(current_user.id)
    )
    return {
        "order_id": order.id,
        "status": order.status,
        "proof_uploaded": True,
    }


_PROOF_EXTENSIONS = {
    "application/pdf": "pdf",
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
}


def _audit_proof_read(
        db: Session,
        request: Request,
        *,
        order: models_security.InvestOrder,
        user_id: int,
        outcome: str,
        detail: str,
) -> bool:
    return audit.record(
        db,
        event=audit.PAYMENT_PROOF_ACCESS,
        outcome=outcome,
        request=request,
        user_id=int(user_id),
        resource="payment_proof",
        detail=f"order:{order.id}:{detail}"[:120],
    )


@router.get("/buy_tokens/{order_id}/proof")
def download_payment_proof(
        *,
        request: Request,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(
            _can_access_roles(roles_can_access=[roles.ROLE_ADMIN, roles.ROLE_USER])
        ),
        order_id: str,
):
    """Serve a stored proof to its owner or to an administrator with scope.

    There is no static route to the document volume; this is the only HTTP read
    path for a payment proof, and every outcome is audited.
    """
    order = get_order(db, order_id)

    if current_user.role == roles.ROLE_ADMIN:
        require_invest_access(db, current_user, order.invest_id, request)
    elif int(order.user_id) != int(current_user.id):
        _audit_proof_read(
            db, request, order=order, user_id=current_user.id,
            outcome=audit.DENIED, detail="out_of_scope",
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="server.Order not found"
        )

    if not order.proof_file:
        _audit_proof_read(
            db, request, order=order, user_id=current_user.id,
            outcome=audit.DENIED, detail="missing_file",
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.Payment proof not found",
        )

    try:
        content, mime, source = document_storage.read_payment_proof(
            order.proof_file, owner_id=order.user_id, order_id=order.id
        )
    except FileNotFoundError:
        _audit_proof_read(
            db, request, order=order, user_id=current_user.id,
            outcome=audit.DENIED, detail="missing_file",
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.Payment proof not found",
        )
    except document_storage.DocumentStorageUnavailable:
        _audit_proof_read(
            db, request, order=order, user_id=current_user.id,
            outcome=audit.FAILURE, detail="vault_unavailable",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Payment proof storage is unavailable",
        )
    except document_storage.DocumentStorageError:
        _audit_proof_read(
            db, request, order=order, user_id=current_user.id,
            outcome=audit.FAILURE, detail="corrupt_document",
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Payment proof is not available",
        )

    # A document is not served without a durable record of who read it.
    if not _audit_proof_read(
        db, request, order=order, user_id=current_user.id,
        outcome=audit.SUCCESS, detail=source,
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Payment proof storage is unavailable",
        )

    extension = _PROOF_EXTENSIONS.get(mime, "bin")
    headers = {
        "Cache-Control": "no-store, max-age=0",
        "Pragma": "no-cache",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Content-Disposition": f'inline; filename="proof-{order.id}.{extension}"',
    }
    return Response(content=content, media_type=mime, headers=headers)


@router.post("/buy_tokens/{order_id}/approve")
def approve_payment(
        *,
        request: Request,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_ADMIN])),

        order_id: str,
):
    """Verify the proof, mint the tokens and confirm the order."""
    order = get_order(db, order_id)
    require_invest_access(db, current_user, order.invest_id, request)
    return approve_and_issue(db, order_id=order_id, admin_id=int(current_user.id))


@router.post("/buy_tokens/{order_id}/reject")
def reject_payment(
        *,
        request: Request,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_ADMIN])),

        order_id: str,
        reason: str = Form(None, max_length=500),
):
    pending = get_order(db, order_id)
    require_invest_access(db, current_user, pending.invest_id, request)
    order = reject_order(
        db, order_id=order_id, admin_id=int(current_user.id), reason=reason
    )
    return {"order_id": order.id, "status": order.status}


class CustodialDeliveryRequest(BaseModel):
    amount: int


@router.post("/custodial_positions/{position_id}/deliver")
def deliver_custodial_position(
        *,
        request: Request,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
        access: Any = Depends(_can_access_roles(roles_can_access=[roles.ROLE_ADMIN])),

        position_id: int,
        payload: CustodialDeliveryRequest,
        idempotency_key: str = Header(None, alias="Idempotency-Key"),
):
    """Deliver custody-held tokens to the investor's current wallet.

    The body carries the amount; a partial delivery moves exactly that amount
    and leaves the rest in `available_amount`. The transfer is signed by the
    investment treasury, the recipient must be compliant on-chain for the
    order's country, and the ledger only moves after the transaction reports
    `SUCCESS`.

    `Idempotency-Key` is required (`400` without it): it identifies this request,
    not the `(position, amount)` pair, so two legitimate partial deliveries of
    the same amount each run once.
    """
    position = get_position(db, position_id)
    require_invest_access(db, current_user, position.invest_id, request)
    return deliver_position(
        db,
        position_id=position_id,
        amount=payload.amount,
        admin_id=int(current_user.id),
        idempotency_key=idempotency_key,
    )
