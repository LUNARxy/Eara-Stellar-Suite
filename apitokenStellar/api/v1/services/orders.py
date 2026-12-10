"""Fiat and crypto order creation and the fiat state machine.

`pending_payment -> approved -> confirmed`, with `rejected` as the terminal
failure branch. Creation snapshots everything the later signature needs —
amount, integer unit price, exact total, payment token, treasury, network,
wallet and phase — so approval does not re-read a moving price.

The transition to `approved` is a conditional UPDATE requiring a stored proof
file: an order cannot skip administrator verification, and two approvals cannot
both win.
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional, Tuple

from fastapi import HTTPException, UploadFile
from sqlalchemy import func
from sqlalchemy.orm import Session
from starlette import status

from api.v1.base.base_files import _prepare_upload
from api.v1.models import models_invest, models_security, models_user
from api.v1 import const
from api.v1.services.pricing import compute_unit_price, payment_token_row
from api.v1.services.quotes import InvalidAmount, validate_amount
from blockchain.nft_utils import get_active_phase
from api.v1.services import audit, document_storage, quota
from blockchain.stellar.network import UnknownNetworkError, current_network_name
from vault.vault_client import SecretBackendError, SecretNotFoundError, get_vault_client

FIAT_KIND = "fiat"
CRYPTO_KIND = "crypto"

PENDING_PAYMENT = "pending_payment"
APPROVED = "approved"
CONFIRMED = "confirmed"
REJECTED = "rejected"
FAILED = "failed"
CREATED = "created"
SUBMITTED = "submitted"

NON_TERMINAL_STATUSES = (CREATED, PENDING_PAYMENT, SUBMITTED, APPROVED)

MAX_PROOF_BYTES = 10 * 1024 * 1024

def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _active_user(db: Session, user_id: int) -> models_user.User:
    user = (
        db.query(models_user.User)
        .filter(models_user.User.id == int(user_id))
        .filter(models_user.User.is_active)
        .first()
    )
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="server.User not found"
        )
    return user


def bound_wallet(user: models_user.User) -> str:
    wallet = str(user.wallet_address or "").strip()
    if not wallet:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.User has no bound wallet",
        )
    return wallet


def _user_country(db: Session, user_id: int) -> Optional[str]:
    country = (
        db.query(models_user.UserDataPhysicalPerson.country)
        .filter(models_user.UserDataPhysicalPerson.user_id == int(user_id))
        .scalar()
    )
    return str(country) if country else None


def _relayer_address(invest_id: int) -> str:
    """Treasury address for this invest, provisioning the key if it is missing.

    Read first: a provisioned relayer is the normal case and must never be
    touched, because the account holds the investment's balance. An invest
    deployed before the key was provisioned at deploy time (or created straight
    in the database) has no treasury yet, and refusing to quote would leave it
    permanently unsellable, so the missing key is created here once. The write
    is compare-and-swap, so a concurrent purchase adopts the same key instead of
    creating a second treasury.
    """
    client = get_vault_client()
    try:
        return client.get_invest_relayer_address(invest_id)
    except SecretNotFoundError:
        pass
    except SecretBackendError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Vault is unreachable",
        ) from exc

    from stellar_sdk import Keypair

    try:
        client.ensure_invest_relayer(invest_id, lambda: Keypair.random().secret)
        return client.get_invest_relayer_address(invest_id)
    except SecretNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Invest relayer key not provisioned in Vault",
        ) from exc
    except SecretBackendError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Vault is unreachable",
        ) from exc


def _validate_ticket(num_tokens, phase, available: int) -> int:
    try:
        amount = validate_amount(num_tokens)
    except InvalidAmount as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="server.Invalid token amount",
        ) from exc

    if available <= 0 or amount > available:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="server.superado maximo numero de tokens",
        )

    minimum = int(phase.num_tokens_min_to_buy or 0)
    if amount < minimum and amount != available:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="server.numero tokens comprado menor que ticket minimo",
        )
    return amount


def _load_invest(db: Session, invest_id: int) -> models_invest.Invest:
    invest = (
        db.query(models_invest.Invest)
        .filter(models_invest.Invest.id == int(invest_id))
        .first()
    )
    if not invest:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="server.Invest not found"
        )
    if invest.is_paused:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.el proyecto esta en pausa",
        )
    if invest.is_completed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.El proyecto ya se ha cerrado",
        )
    if not invest.contract_address:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Invest contract not deployed",
        )
    return invest


def create_order(
    db: Session,
    *,
    user_id: int,
    invest_id: int,
    num_tokens,
    kind: str,
) -> Tuple[models_security.InvestOrder, int]:
    """Create a `pending_payment` (fiat) or `created` (crypto) order.

    Returns the order and the price-ingestion residual, which belongs on the
    quote created next to it.
    """
    if kind not in (FIAT_KIND, CRYPTO_KIND):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="server.Invalid order kind"
        )

    user = _active_user(db, user_id)
    wallet = bound_wallet(user)
    invest = _load_invest(db, invest_id)
    phase = get_active_phase(invest.id, db)
    quota_row = quota.ensure_quota(db, invest.id, phase.phase, phase.max_tokens)
    amount = _validate_ticket(num_tokens, phase, int(quota_row.available))

    tokens_row = payment_token_row(db, invest.id)
    if not str(tokens_row.token_address or "").strip():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Invest payment token is not configured",
        )
    unit_price, residual = compute_unit_price(phase, tokens_row)

    try:
        network = current_network_name()
    except UnknownNetworkError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Stellar network is not configured",
        ) from exc

    total_payment = amount * unit_price
    if total_payment > 2**63 - 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order total is out of range",
        )

    treasury = _relayer_address(invest.id)

    order = models_security.InvestOrder(
        id=str(uuid.uuid4()),
        user_id=user.id,
        invest_id=invest.id,
        kind=kind,
        status=PENDING_PAYMENT if kind == FIAT_KIND else CREATED,
        amount=amount,
        unit_price=unit_price,
        total_payment=total_payment,
        payment_token=str(tokens_row.token_address or ""),
        treasury_address=treasury,
        contract_address=str(invest.contract_address),
        network=network,
        phase=phase.phase,
        country=_user_country(db, user.id),
        wallet_address=wallet,
        date_created=_utcnow(),
        date_modified=_utcnow(),
    )

    # Reservation and order share one transaction. If the INSERT/commit fails,
    # the caller's rollback restores `available`.
    quota.reserve(db, invest.id, phase.phase, amount)

    db.add(order)
    db.flush()
    return order, residual


def attach_proof(
    db: Session,
    *,
    order: models_security.InvestOrder,
    upload: UploadFile,
    user_id: int,
) -> models_security.InvestOrder:
    """Store the fiat payment proof on a `pending_payment` order.

    The validated plaintext is encrypted into the document volume and shredded.
    The row keeps the storage key, never a path under `private/upload_files`.
    Vault being unavailable aborts the upload: storing the proof in the clear is
    not an option.
    """
    if int(order.user_id) != int(user_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="server.Order not found"
        )
    if order.kind != FIAT_KIND:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Payment proof is only valid for a fiat order",
        )
    if order.status != PENDING_PAYMENT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order is not awaiting payment",
        )
    if upload is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="server.A proof file is required",
        )
    if upload.size is not None and upload.size > MAX_PROOF_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="server.Proof file is too large",
        )

    root = document_storage.ensure_layout()
    work_name = f"proof-{uuid.uuid4().hex[:16]}"
    try:
        plaintext_path, mime = _prepare_upload(
            uploaded_file=upload,
            work_dir=root / ".tmp",
            valid_file_type="both",
            base_name=work_name,
        )
    except HTTPException:
        _record_proof_audit(
            db, order=order, user_id=user_id, outcome=audit.FAILURE, detail="rejected"
        )
        raise

    try:
        stored = document_storage.store_document(
            kind=document_storage.KIND_PAYMENT_PROOF,
            owner_id=int(user_id),
            binding_id=str(order.id),
            source=plaintext_path,
            mime=mime,
        )
    except document_storage.DocumentStorageUnavailable as exc:
        _record_proof_audit(
            db, order=order, user_id=user_id, outcome=audit.FAILURE, detail="vault_unavailable"
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Payment proof storage is unavailable",
        ) from exc
    except document_storage.DocumentStorageError as exc:
        _record_proof_audit(
            db, order=order, user_id=user_id, outcome=audit.FAILURE, detail="storage_error"
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="server.Payment proof could not be stored",
        ) from exc
    finally:
        document_storage.shred_plaintext(plaintext_path)

    previous = order.proof_file if document_storage.is_encrypted_key(order.proof_file) else None
    order.proof_file = stored.key
    order.proof_storage_kind = "encrypted"
    order.proof_sha256 = stored.sha256
    try:
        db.commit()
    except BaseException:
        db.rollback()
        document_storage.delete_document(stored.key)
        raise

    # The new proof is durable and the row points at it; only now is the
    # previous encrypted blob safe to remove. A legacy plaintext proof is left
    # alone: it is evidence and the migration CLI is what shreds it.
    if previous:
        document_storage.delete_document(previous)

    _record_proof_audit(
        db, order=order, user_id=user_id, outcome=audit.SUCCESS, detail="uploaded"
    )
    db.refresh(order)
    return order


def _record_proof_audit(
    db: Session,
    *,
    order: models_security.InvestOrder,
    user_id: int,
    outcome: str,
    detail: str,
) -> None:
    audit.record(
        db,
        event=audit.PAYMENT_PROOF_ACCESS,
        outcome=outcome,
        user_id=int(user_id),
        resource="payment_proof",
        detail=f"order:{order.id}:{detail}"[:120],
    )


def claim_approved(
    db: Session, *, order_id: str, admin_id: int
) -> models_security.InvestOrder:
    """Atomically move `pending_payment -> approved`, requiring a proof file."""
    order = get_order(db, order_id)
    if order.kind != FIAT_KIND:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Only fiat orders can be approved",
        )
    if order.status in (APPROVED, CONFIRMED):
        return order
    if order.status != PENDING_PAYMENT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order cannot be approved from its current state",
        )

    updated = (
        db.query(models_security.InvestOrder)
        .filter(models_security.InvestOrder.id == str(order_id))
        .filter(models_security.InvestOrder.status == PENDING_PAYMENT)
        .filter(models_security.InvestOrder.proof_file.isnot(None))
        .update(
            {
                "status": APPROVED,
                "verified_by": int(admin_id),
                "verified_at": _utcnow(),
            },
            synchronize_session=False,
        )
    )
    if updated != 1:
        db.rollback()
        current = get_order(db, order_id)
        if current.status in (APPROVED, CONFIRMED):
            return current
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Payment proof has not been verified",
        )

    db.commit()
    db.refresh(order)
    return order


def reject_order(
    db: Session, *, order_id: str, admin_id: int, reason: Optional[str] = None
) -> models_security.InvestOrder:
    order = get_order(db, order_id)
    if order.status == CONFIRMED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Confirmed order cannot be rejected",
        )
    if order.status == REJECTED:
        return order

    updated = (
        db.query(models_security.InvestOrder)
        .filter(models_security.InvestOrder.id == str(order_id))
        .filter(models_security.InvestOrder.status.in_((PENDING_PAYMENT, APPROVED)))
        .update({"status": REJECTED}, synchronize_session=False)
    )
    if updated != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order cannot be rejected from its current state",
        )
    quota.release(db, order.invest_id, order.phase, int(order.amount))
    logging.info("Order %s rejected by admin %s: %s", order_id, admin_id, reason or "")
    db.commit()
    db.refresh(order)
    return order


def get_order(db: Session, order_id: str) -> models_security.InvestOrder:
    order = (
        db.query(models_security.InvestOrder)
        .filter(models_security.InvestOrder.id == str(order_id or "").strip())
        .first()
    )
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="server.Order not found"
        )
    return order
