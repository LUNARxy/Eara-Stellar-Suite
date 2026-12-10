"""Deployment orchestration for per-invest LunarXY contracts.

The state machine is the one in `design.md`:

    not_deployed --claim--> deploying --ok--> deployed
                                   \\--error--> failed --retry--> deploying

Rules this module enforces, in order:

1. **Single flight.** The transition is claimed by a conditional `UPDATE ...
   WHERE deploy_state IN (0, 4) AND contract_address IS NULL`, committed before
   any Vault or network call. Two racing requests therefore cannot both deploy.
2. **Bounded retries.** The claim stores an idempotency key derived from the
   invest and the constructor arguments. A retry must present the same key, so a
   failed attempt cannot be replayed with different admins.
3. **Treasury and signer before deployment.** The per-invest signer is generated
   and written to Vault with compare-and-swap (`cas=0`) before the contract
   exists, and reused on retry. It is never overwritten. Its public key goes into
   the constructor, so the instance verifies signed mints immediately instead of
   waiting for a signer-rotation proposal. The relayer (invest treasury) is
   provisioned the same way, just before the signer: without it the invest would
   be deployed but impossible to buy.
4. **Server-derived constructor.** The compliance registry (config), the signer
   key (Vault) and the payment tokens (network + invest configuration) are
   resolved by the backend. The request never supplies them, and a missing value
   fails closed before any network call. Only the signer is a new write, and it
   happens once, before deployment.
5. **Deterministic contract id.** The salt is derived from the idempotency key,
   so the contract id is known before the transaction is sent. A retry first
   probes that id and adopts an already-created contract instead of deploying a
   second one. Server-derived values are left out of the key on purpose: a
   config change must not move the id a retry is supposed to adopt.
6. **Recorded once.** `contract_address` and `wasm_hash` are only ever filled,
   never overwritten; a divergence is reported, not silently replaced.
7. **No false success.** An external failure leaves `failed` with a reason and
   any evidence already recorded, so `reconcile_deployments` or an operator can
   finish the job. It never reports `deployed` without a contract id.
"""

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session
from starlette import status
from stellar_sdk import Keypair, StrKey

from api.v1 import const
from api.v1.models import models_invest
from api.v1.services.pricing import PRICE_TOKEN_SYMBOL
from blockchain.stellar.network import is_contract_address
from blockchain.stellar.stellar_deploy import (
    ContractProbeError,
    DeploymentResult,
    deploy_lunarxy_contract,
    deploy_source_address,
    derive_contract_id,
    read_contract_wasm_hash,
)
from blockchain.stellar.stellar_utils import (
    NATIVE_ASSET_MARKER,
    resolve_payment_token_address,
)
from config import STELLAR_NETWORKS, settings
from vault.vault_client import SecretBackendError, SecretNotFoundError, get_vault_client

# A `deploying` claim with no contract id older than this is treated as an
# interrupted attempt; it is failed, never redeployed automatically.
CLAIM_TIMEOUT_SECONDS = 15 * 60

_REASON_MAX = 500

# Claim outcomes.
CLAIMED = "claimed"
REPLAY = "replay"
IN_PROGRESS = "in_progress"
ALREADY_DEPLOYED = "already_deployed"
CONFLICT = "conflict"

# Reconciliation outcomes.
STATUS_RECONCILED = "reconciled"
STATUS_DEPLOYED = "deployed"
STATUS_MISMATCH = "mismatch"
STATUS_INTERRUPTED = "interrupted"
STATUS_IN_PROGRESS = "in_progress"
STATUS_UNAVAILABLE = "unavailable"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass(frozen=True)
class ClaimResult:
    claimed: bool
    outcome: str


def deployment_idempotency_key(
    invest_id: int, admins: List[str], threshold: int, name: str, symbol: str
) -> str:
    """Digest of the deployment request; a retry must reproduce it exactly.

    Only the operator's input is included. The registry, the signer key and the
    payment tokens are server-derived and deliberately left out: hashing them
    would change the salt when one of them changes, so a retry could no longer
    recognise (and adopt) a contract the previous attempt already created.
    """
    payload = {
        "invest_id": int(invest_id),
        "admins": sorted(admins),
        "threshold": int(threshold),
        "name": name,
        "symbol": symbol,
    }
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def deployment_salt(idempotency_key: str) -> bytes:
    """32-byte salt that fixes the contract id for this deployment request."""
    return hashlib.sha256(b"eara-deploy:" + idempotency_key.encode("utf-8")).digest()


def _invest(db: Session, invest_id: int) -> Optional[models_invest.Invest]:
    return (
        db.query(models_invest.Invest)
        .filter(models_invest.Invest.id == int(invest_id))
        .first()
    )


def claim_deployment(db: Session, invest_id: int, idempotency_key: str) -> ClaimResult:
    """Atomically claim `not_deployed|failed -> deploying` for this request.

    The `WHERE` clause is the lock. The commit happens before the caller makes
    any external call, so a crash leaves a durable `deploying` row that
    reconciliation can see.
    """
    updated = (
        db.query(models_invest.Invest)
        .filter(models_invest.Invest.id == int(invest_id))
        .filter(models_invest.Invest.contract_address.is_(None))
        .filter(
            models_invest.Invest.deploy_state.in_(
                [const.DEPLOY_STATUS_PENDING, const.DEPLOY_STATUS_FAILED]
            )
        )
        .filter(
            or_(
                models_invest.Invest.deploy_idempotency_key.is_(None),
                models_invest.Invest.deploy_idempotency_key == idempotency_key,
            )
        )
        .update(
            {
                "deploy_state": const.DEPLOY_STATUS_DEPLOYING,
                "deploy_claimed_at": _utcnow(),
                "deploy_failed_reason": None,
                "deploy_idempotency_key": idempotency_key,
            },
            synchronize_session=False,
        )
    )
    if updated == 1:
        db.commit()
        # Discard any instance the caller already holds; the row just changed.
        db.expire_all()
        return ClaimResult(claimed=True, outcome=CLAIMED)

    row = _invest(db, invest_id)
    db.commit()
    db.expire_all()
    if row is None:
        return ClaimResult(claimed=False, outcome=CONFLICT)

    if row.contract_address and row.deploy_state == const.DEPLOY_STATUS_DEPLOYED:
        outcome = (
            REPLAY
            if row.deploy_idempotency_key == idempotency_key
            else ALREADY_DEPLOYED
        )
        return ClaimResult(claimed=False, outcome=outcome)
    if row.contract_address:
        # Evidence of a contract without a completed state: never claim again.
        return ClaimResult(claimed=False, outcome=CONFLICT)
    if row.deploy_state == const.DEPLOY_STATUS_DEPLOYING:
        return ClaimResult(claimed=False, outcome=IN_PROGRESS)
    return ClaimResult(claimed=False, outcome=CONFLICT)


def _touch_claim(db: Session, invest_id: int, **values) -> None:
    db.query(models_invest.Invest).filter(
        models_invest.Invest.id == int(invest_id)
    ).update(values, synchronize_session=False)
    db.commit()
    db.expire_all()


def _fail(db: Session, invest_id: int, reason: str) -> None:
    """Leave the deployment recoverable: `failed`, with the evidence intact."""
    _touch_claim(
        db,
        invest_id,
        deploy_state=const.DEPLOY_STATUS_FAILED,
        deploy_failed_reason=str(reason)[:_REASON_MAX],
    )


def _record_signer(
    db: Session, invest_id: int, public_key: str, public_key_hex: str
) -> None:
    row = _invest(db, invest_id)
    if row is None:
        return
    if row.signer_public_key_hex and row.signer_public_key_hex != public_key_hex:
        # The database and Vault disagree about which key the contract verifies.
        # Recording the new one would hide it; fail instead.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Stored signer does not match the signer in Vault",
        )
    values = {}
    if row.sign_address != public_key:
        values["sign_address"] = public_key
    if row.signer_public_key_hex != public_key_hex:
        values["signer_public_key_hex"] = public_key_hex
    if values:
        _touch_claim(db, invest_id, **values)


def ensure_relayer(invest_id: int) -> Dict[str, object]:
    """Create-or-adopt the invest treasury key before the contract exists.

    The relayer is the account every custodial mint credits and the treasury the
    self-service purchase pays, so an invest without one is deployed but cannot
    be bought. It is not part of the constructor and no contract stores its
    address, which is why creating it here is safe and why there is no column to
    record: the public address is always derived from the key.

    Idempotent: an existing key is adopted, never rotated — it holds the
    investment's balance. Vault failures propagate as 409/503 for the caller to
    turn into a failed (retryable) deployment.
    """
    try:
        secret, created = get_vault_client().ensure_invest_relayer(
            invest_id, lambda: Keypair.random().secret
        )
    except SecretNotFoundError as exc:
        # The write did not land and no value is readable: fail closed rather
        # than deploy an invest whose treasury nobody can resolve.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Relayer key could not be provisioned in Vault",
        ) from exc
    except SecretBackendError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Vault is unreachable",
        ) from exc

    public_key = Keypair.from_secret(secret).public_key
    logging.info(
        "Invest %s relayer %s (%s)",
        invest_id,
        public_key,
        "created" if created else "reused",
    )
    return {"public_key": public_key, "created": created}


def ensure_signer(db: Session, invest_id: int) -> Dict[str, str]:
    """Create-or-adopt the invest signer, then persist its public form."""
    try:
        secret, created = get_vault_client().ensure_invest_signer(
            invest_id, lambda: Keypair.random().secret
        )
    except SecretNotFoundError as exc:
        _fail(db, invest_id, "signer is not provisioned in Vault")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Signer key is not provisioned in Vault",
        ) from exc
    except SecretBackendError as exc:
        _fail(db, invest_id, "Vault is unreachable while storing the signer")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Vault is unreachable",
        ) from exc

    signer = Keypair.from_secret(secret)
    public_key = signer.public_key
    public_key_hex = StrKey.decode_ed25519_public_key(public_key).hex()
    _record_signer(db, invest_id, public_key, public_key_hex)
    logging.info(
        "Invest %s signer %s (%s)", invest_id, public_key,
        "created" if created else "reused",
    )
    return {
        "secret": secret,
        "public_key": public_key,
        "public_key_hex": public_key_hex,
    }


def signer_key_bytes(public_key_hex: str) -> bytes:
    """Raw 32-byte Ed25519 public key the contract compares against."""
    try:
        key = bytes.fromhex(str(public_key_hex or ""))
    except ValueError as exc:
        raise ValueError("signer public key is not hexadecimal") from exc
    if len(key) != 32:
        raise ValueError("signer public key must be 32 bytes long")
    return key


def resolve_compliance_registry() -> str:
    """Compliant-ID registry of the active network, or fail closed.

    The value is configuration, never input: the contract stores it at
    construction and checks eligibility through it, so a registry from another
    network would silently verify the wrong chain's records. `config.py` already
    validates this at startup; this is the per-deployment guard for a settings
    object that was changed or patched after import.
    """
    registry = str(getattr(settings, "COMPLIANT_ID_CONTRACT_ID", "") or "").strip()
    network = str(getattr(settings, "STELLAR_NETWORK", "") or "").strip()

    if not registry:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "server.Compliance registry is not configured; set "
                "COMPLIANT_ID_CONTRACT_ID before deploying"
            ),
        )
    if not is_contract_address(registry):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "server.Compliance registry is not a Soroban contract address "
                "(C...); refusing to deploy an instance that cannot check compliance"
            ),
        )

    expected = (STELLAR_NETWORKS.get(network) or {}).get("compliant_id_contract_id")
    if expected and registry != expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                f"server.Compliance registry does not belong to {network}; "
                "refusing to deploy against another network's registry"
            ),
        )
    for other_name, other_row in STELLAR_NETWORKS.items():
        if other_name == network:
            continue
        if other_row.get("compliant_id_contract_id") == registry:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    f"server.Compliance registry is the {other_name} registry, "
                    f"not {network}"
                ),
            )
    return registry


def resolve_invest_payment_tokens(db: Session, invest_id: int) -> List[str]:
    """SEP-41 contracts the new instance accepts as payment.

    The invest's configured payment token is used when it exists; the native
    XLM SAC is always included because it is the asset every purchase is
    actually paid in (`token_address = 'native'` is only a marker and has no
    address of its own). A stored token that is not a contract address is a
    configuration error, not something to drop silently: deploying without it
    would produce a contract the purchases of that invest could never pay.
    """
    native = str(resolve_payment_token_address(NATIVE_ASSET_MARKER) or "").strip()
    if not is_contract_address(native):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "server.Native payment token is not configured; the XLM Stellar "
                "Asset Contract address could not be derived"
            ),
        )

    tokens = [native]
    row = (
        db.query(models_invest.InvestMintERC20Tokens)
        .filter(
            models_invest.InvestMintERC20Tokens.invest_id == int(invest_id),
            models_invest.InvestMintERC20Tokens.token_symbol == PRICE_TOKEN_SYMBOL,
        )
        .first()
    )
    if row is not None and str(row.token_address or "").strip():
        address = str(resolve_payment_token_address(row.token_address) or "").strip()
        if not is_contract_address(address):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "server.Invest payment token is not a Soroban contract "
                    "address (C...); fix the investment before deploying"
                ),
            )
        if address not in tokens:
            tokens.append(address)
    return tokens


def record_contract(
    db: Session, invest_id: int, contract_id: str, wasm_hash: str
) -> None:
    """Fill `contract_address`/`wasm_hash` idempotently.

    Idempotent means "same value again is fine, a different value is refused":
    overwriting either field would break the `set_signer_key`/governance
    references already published for the first contract.
    """
    row = _invest(db, invest_id)
    if row is None:
        return

    if row.contract_address and row.contract_address != contract_id:
        _fail(
            db,
            invest_id,
            f"contract id mismatch: recorded {row.contract_address}, got {contract_id}",
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Invest already records a different contract address",
        )
    if row.wasm_hash and wasm_hash and row.wasm_hash != wasm_hash:
        _fail(
            db,
            invest_id,
            f"WASM hash mismatch: recorded {row.wasm_hash}, got {wasm_hash}",
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Deployed WASM hash does not match the recorded one",
        )

    values = {}
    if row.contract_address != contract_id:
        values["contract_address"] = contract_id
    if wasm_hash and row.wasm_hash != wasm_hash:
        values["wasm_hash"] = wasm_hash
    if values:
        _touch_claim(db, invest_id, **values)


def _finalize(db: Session, invest_id: int) -> models_invest.Invest:
    row = _invest(db, invest_id)
    values = {
        "deploy_state": const.DEPLOY_STATUS_DEPLOYED,
        "deploy_failed_reason": None,
    }
    if row is not None and row.deployed_at is None:
        values["deployed_at"] = _utcnow()
    _touch_claim(db, invest_id, **values)
    row = _invest(db, invest_id)
    return row


def _response(row: models_invest.Invest) -> Dict[str, object]:
    return {
        "contract_address": row.contract_address,
        "signer_public_key": row.sign_address,
        "signer_public_key_hex": row.signer_public_key_hex,
        "wasm_hash": row.wasm_hash,
        "deploy_state": row.deploy_state,
    }


def run_deployment(
    db: Session,
    invest_id: int,
    *,
    admins: List[str],
    threshold: int,
    name: str,
    symbol: str,
    idempotency_key: Optional[str] = None,
    deploy_fn: Optional[Callable[..., DeploymentResult]] = None,
    probe: Optional[Callable[[str], Optional[str]]] = None,
) -> Dict[str, object]:
    """Claim, sign, deploy and record one invest contract."""
    key = idempotency_key or deployment_idempotency_key(
        invest_id, admins, threshold, name, symbol
    )
    claim = claim_deployment(db, invest_id, key)

    if not claim.claimed:
        if claim.outcome == REPLAY:
            row = _invest(db, invest_id)
            if row is not None:
                return _response(row)
        if claim.outcome == IN_PROGRESS:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="server.Deployment for this invest is already in progress",
            )
        if claim.outcome == ALREADY_DEPLOYED:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="server.Invest already has a deployed contract",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.This invest cannot be deployed in its current state",
        )

    # Everything the constructor needs beyond the operator's input is derived
    # here, never received from the request. Resolving before the signer, the
    # probe and the transaction means a missing registry or payment token fails
    # without creating a key and without touching the network.
    try:
        compliance_registry = resolve_compliance_registry()
        payment_tokens = resolve_invest_payment_tokens(db, invest_id)
    except HTTPException as exc:
        detail = str(getattr(exc, "detail", "") or "")
        _fail(db, invest_id, detail.removeprefix("server."))
        raise
    except Exception as exc:  # noqa: BLE001 - must not leave `deploying`
        logging.exception("Could not resolve the constructor args for invest %s", invest_id)
        _fail(db, invest_id, "could not resolve the contract configuration")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Contract deployment failed",
        ) from exc

    # The treasury comes first: it is the prerequisite for selling the invest at
    # all, it is not part of the constructor, and creating it cannot leave a
    # half-deployed contract behind. It fails the attempt (retryable) rather than
    # producing a contract nobody can buy from.
    try:
        ensure_relayer(invest_id)
    except HTTPException:
        _fail(db, invest_id, "could not provision the invest relayer")
        raise

    try:
        signer = ensure_signer(db, invest_id)
    except HTTPException:
        # A signer that cannot be recorded leaves the attempt recoverable, not
        # `deploying` forever.
        _fail(db, invest_id, "could not record the invest signer")
        raise

    try:
        signer_key = signer_key_bytes(signer["public_key_hex"])
    except ValueError as exc:
        _fail(db, invest_id, "the invest signer is not a valid Ed25519 key")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Invest signer key is invalid",
        ) from exc

    try:
        salt = deployment_salt(key)
        expected_id = derive_contract_id(deploy_source_address(), salt)
    except SecretNotFoundError as exc:
        _fail(db, invest_id, "deploy key is not provisioned in Vault")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Deploy key is not provisioned in Vault",
        ) from exc
    except SecretBackendError as exc:
        _fail(db, invest_id, "Vault is unreachable while reading the deploy key")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Vault is unreachable",
        ) from exc
    except Exception as exc:  # noqa: BLE001 - derivation must not leave `deploying`
        logging.exception("Could not derive the contract id for invest %s", invest_id)
        _fail(db, invest_id, "could not derive the contract id")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Contract deployment failed",
        ) from exc

    # A previous attempt may have created the contract and died before recording
    # it. The id is deterministic, so an existing instance is adopted instead of
    # deploying a second one.
    try:
        adopted_hash = (probe or read_contract_wasm_hash)(expected_id)
    except ContractProbeError as exc:
        _fail(db, invest_id, "could not read the deployment target from the network")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Stellar network is unreachable",
        ) from exc

    if adopted_hash is not None:
        logging.info("Adopting existing contract %s for invest %s", expected_id, invest_id)
        record_contract(db, invest_id, expected_id, adopted_hash)
        row = _finalize(db, invest_id)
        return _response(row)

    try:
        result = (deploy_fn or deploy_lunarxy_contract)(
            admins=admins,
            threshold=threshold,
            name=name,
            symbol=symbol,
            compliance_registry=compliance_registry,
            signer_key=signer_key,
            payment_tokens=payment_tokens,
            salt=salt,
        )
    except ValueError as exc:
        _fail(db, invest_id, f"invalid constructor arguments: {exc}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"server.{exc}"
        ) from exc
    except Exception as exc:  # noqa: BLE001 - any external failure is `failed`
        logging.exception("LunarXY deployment failed for invest %s", invest_id)
        _fail(db, invest_id, f"deployment failed: {exc}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Contract deployment failed",
        ) from exc

    # Record the id before anything else can fail: a crash from here on is
    # reconcilable without redeploying.
    record_contract(db, invest_id, result.contract_id, result.wasm_hash)
    row = _finalize(db, invest_id)
    logging.info("Invest %s deployed at %s", invest_id, result.contract_id)
    if row.sign_address and row.sign_address != signer["public_key"]:
        logging.warning("Invest %s signer changed during deployment", invest_id)
    return _response(row)


def _report(row: models_invest.Invest, status_name: str, reason: Optional[str] = None) -> Dict:
    return {
        "invest_id": row.id,
        "status": status_name,
        "contract_address": row.contract_address,
        "recorded_wasm_hash": row.wasm_hash,
        "reason": reason,
    }


def reconcile_deployments(
    db: Session,
    probe: Optional[Callable[[str], Optional[str]]] = None,
    stale_after_seconds: int = CLAIM_TIMEOUT_SECONDS,
) -> List[Dict]:
    """Compare recorded deployment evidence with the chain. Never deploys.

    * `deploying` + contract id -> promote to `deployed` and fill the WASM hash.
    * `failed` + contract id -> the contract was created after all; promote.
    * `deployed` + diverging/missing contract or hash -> `failed` + report.
    * `deploying` without contract id, claim older than the timeout -> `failed`.
    * RPC unavailable -> `unavailable`; the recorded state is left untouched.
    """
    probe = probe or read_contract_wasm_hash
    now = _utcnow()
    rows = (
        db.query(models_invest.Invest)
        .filter(
            or_(
                models_invest.Invest.deploy_state.in_(
                    [const.DEPLOY_STATUS_DEPLOYING, const.DEPLOY_STATUS_FAILED]
                ),
                and_(
                    models_invest.Invest.deploy_state
                    == const.DEPLOY_STATUS_DEPLOYED,
                    models_invest.Invest.contract_address.isnot(None),
                ),
            )
        )
        .all()
    )

    reports: List[Dict] = []
    for row in rows:
        if not row.contract_address:
            if row.deploy_state != const.DEPLOY_STATUS_DEPLOYING:
                # A failed attempt that never produced a contract: nothing on
                # chain to reconcile, a retry will claim it again.
                continue
            claimed_at = row.deploy_claimed_at
            if claimed_at is None or (now - claimed_at) < timedelta(
                seconds=stale_after_seconds
            ):
                reports.append(_report(row, STATUS_IN_PROGRESS))
                continue
            _fail(db, row.id, "deployment interrupted before a contract was recorded")
            reports.append(
                _report(
                    row,
                    STATUS_INTERRUPTED,
                    "no contract id was recorded; retry the deployment",
                )
            )
            continue

        try:
            actual_hash = probe(row.contract_address)
        except ContractProbeError:
            reports.append(_report(row, STATUS_UNAVAILABLE))
            continue

        if actual_hash is None:
            _fail(db, row.id, "recorded contract does not exist on the network")
            reports.append(
                _report(row, STATUS_MISMATCH, "recorded contract was not found on chain")
            )
            continue

        if row.wasm_hash and row.wasm_hash != actual_hash:
            _fail(
                db,
                row.id,
                f"WASM hash mismatch: recorded {row.wasm_hash}, chain {actual_hash}",
            )
            reports.append(
                _report(row, STATUS_MISMATCH, "recorded WASM hash does not match the chain")
            )
            continue

        changed = row.deploy_state != const.DEPLOY_STATUS_DEPLOYED or (
            row.wasm_hash != actual_hash
        )
        row.wasm_hash = actual_hash
        if row.deploy_state != const.DEPLOY_STATUS_DEPLOYED:
            row.deploy_state = const.DEPLOY_STATUS_DEPLOYED
            row.deploy_failed_reason = None
        if row.deployed_at is None:
            row.deployed_at = now
        db.commit()
        reports.append(
            _report(row, STATUS_RECONCILED if changed else STATUS_DEPLOYED)
        )

    return reports
