import logging
import requests
from cachetools import cached, TTLCache
from datetime import datetime
from decimal import Decimal
from threading import Lock

from fastapi import HTTPException
from sqlalchemy.orm import Session
from starlette import status
from stellar_sdk.exceptions import NotFoundError

from api.v1.models import models_invest
from blockchain.stellar.stellar_keypair import sign_user_mint
from blockchain.stellar.stellar_utils import (
    get_spendable_xlm_balance,
    get_user_nonce,
    invoke_and_wait,
)
from vault.vault_client import SecretBackendError, SecretNotFoundError, get_vault_client

# A Soroban transaction costs ~100 stroops of base fee plus a resource fee that
# is usually well under 0.01 XLM. 0.5 XLM leaves a wide margin (it is also the
# base reserve, so this is the floor below which an account is effectively
# unusable) while still catching a relayer that was never funded.
MIN_RELAYER_XLM = Decimal("0.5")

_COINBASE_SPOT_URL = "https://api.coinbase.com/v2/prices/{base}-{quote}/spot"

# 60s basta: el precio se usa para firmar una compra o valorar un portfolio y
# evita golpear el endpoint público en cada request (se llama varias veces por
# operación). `lock` porque TTLCache no es thread-safe y uvicorn sirve en hilos.
_fiat_price_cache = TTLCache(maxsize=64, ttl=60)
_fiat_price_cache_lock = Lock()


@cached(_fiat_price_cache, lock=_fiat_price_cache_lock)
def get_api_crypto_fiat_price(crypto: str, fiat: str):
    """Precio de 1 `crypto` expresado en `fiat`, desde Coinbase spot (sin API key).

    Sustituye a CryptoCompare, que desde 2026-10 exige API key y devolvía 401
    (`KeyError` con el nombre de la divisa en los call sites).

    Mantiene la semántica anterior (`fsym=crypto`, `tsyms=fiat`): devuelve CUÁNTO
    `fiat` vale 1 `crypto`. Varios call sites la usan "al revés" a propósito
    pasando la fiat como primer argumento -- p. ej.
    `get_api_crypto_fiat_price('EUR', 'XLM')` espera XLM por EUR, y `('ETH', 'USD')`
    espera USD por ETH. Coinbase soporta ambos órdenes para pares fiat/cripto
    (`/v2/prices/EUR-XLM/spot` y `/v2/prices/ETH-USD/spot`), así que no hace falta
    invertir nada en los llamantes.

    Los fallos NO se cachean.

    Raises:
        RuntimeError: pareja no soportada (p. ej. el token de prueba SUSD, que no
            cotiza en ningún exchange), error de red o payload inesperado.
    """
    base = (crypto or "").strip().upper()
    quote = (fiat or "").strip().upper()
    url = _COINBASE_SPOT_URL.format(base=base, quote=quote)

    try:
        response = requests.get(url, timeout=10)
    except requests.RequestException as exc:
        raise RuntimeError(
            f"price feed unreachable for {base}-{quote}: {exc}"
        ) from exc

    if response.status_code != 200:
        raise RuntimeError(
            f"price feed returned HTTP {response.status_code} for {base}-{quote}"
        )

    try:
        amount = response.json()["data"]["amount"]
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(
            f"unexpected price feed payload for {base}-{quote}"
        ) from exc

    return float(amount)


def _require_relayer_funds(caller_address: str) -> None:
    """Fail early when the invest treasury cannot pay a mint fee.

    The relayer signs every custodial mint, so it pays the fee. Without spendable
    XLM the invoke fails on-chain with a fee error, which is confusing because
    the failure happens *after* the mint message was already signed. Checking
    here turns that into a clear 409 that names the account and its balance.

    A funding problem is an operator error, not a transient one, so this raises
    rather than degrading: minting against an unfunded treasury would only queue
    up purchases that cannot settle.
    """
    try:
        spendable = get_spendable_xlm_balance(caller_address)
    except NotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "server.Invest relayer account is not funded on the network"
                f" ({caller_address})"
            ),
        ) from exc
    except Exception as exc:
        # Horizon unreachable. Do not block a mint on a monitoring failure: the
        # transaction itself will surface a genuine fee problem, and the relayer
        # balance is not something this code can repair.
        logging.warning(
            "Could not read relayer balance for %s: %s", caller_address, exc
        )
        return

    if spendable < MIN_RELAYER_XLM:
        logging.error(
            "Relayer %s has %s spendable XLM, below the %s required to pay mint fees",
            caller_address,
            spendable,
            MIN_RELAYER_XLM,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "server.Invest relayer has insufficient XLM to pay the mint fee"
                f" ({caller_address}: {spendable} spendable XLM)"
            ),
        )


def _mint_tokens_stellar(
    invest: models_invest.Invest,
    amount: int,
    uid: int,
    db: Session,
    phase,
) -> dict:
    """
    Custodial mint of LunarXY tokens on Stellar/Soroban via user_mint.

    The backend acts as `caller` using a per-invest relayer key kept in Vault
    (it signs the Soroban tx and pays the fee) and generates the Ed25519
    off-chain signature with the invest signer key, also in Vault, which the
    contract verifies.

    **The tokens land in the relayer account, and that is intended.** The
    contract has no recipient parameter: `user_mint` does `caller.require_auth()`
    and then `receive_balance(&caller, amount)`, so the account that signs is
    the account that receives. For this flow the relayer is the invest treasury
    (what the old `pooled_wallet` column used to be): funds contributed by the
    promoter are held in a pool the platform controls, not credited to an
    investor wallet. Delivering tokens to an investor is a later, separate
    `transfer` from that pool.

    Do not "fix" this by calling the admin-only `mint(admin, to, amount)`: its
    `require_admin` checks set membership only, ignoring the M-of-N threshold,
    so handing that authority to the backend would let a single compromised
    process inflate the token without limit and defeat the multisig the
    contract exists to provide.

    Flow:
        1. Get active phase (if not provided)
        2. Calculate price in XLM base units from phase fiat price + exchange rate
        3. Fetch the on-chain nonce for the relayer (address derived from its key)
        4. Sign the user_mint message with the invest signer key (off-chain Ed25519)
        5. Invoke user_mint on the contract, signing the tx with the relayer key

    Args:
        invest: Invest record. The relayer and signer keys are read from Vault
                by invest id, never from this row.
        amount: Number of tokens to mint (i128)
        uid:    User ID in the database (u64). Recorded on-chain in the mint
                event for auditability; it is not a recipient.
        db:     SQLAlchemy session
        phase:  Active mint phase (or None to look it up)

    Returns:
        {"status": bool, "message": str, "result": ..., "transaction_hash": str}
    """
    from stellar_sdk import scval
    from stellar_sdk import Keypair

    # 1. Get active phase
    if not phase:
        phase = get_active_phase(invest.id, db)

    # 2. Get payment token data from DB to calculate the XLM price
    q = db.query(models_invest.InvestMintERC20Tokens)
    q = q.filter(models_invest.InvestMintERC20Tokens.invest_id == invest.id)
    q = q.filter(models_invest.InvestMintERC20Tokens.token_symbol == "XLM")
    tokens_data = q.first()
    if not tokens_data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.InvestMintERC20Tokens not found",
        )

    token_decimals = int(tokens_data.token_decimals)
    try:
        price_token_fiat = get_api_crypto_fiat_price(
            phase.symbol_fiat, tokens_data.token_symbol
        )
    except RuntimeError as exc:
        # El precio forma parte del mensaje firmado que el contrato verifica.
        # Firmar un importe inventado cuando el feed falla produciría un mint con
        # un precio incorrecto, así que el mint custodial falla igual que la compra.
        logging.error(
            "Price feed unavailable for %s->%s (phase %s): %s",
            phase.symbol_fiat,
            tokens_data.token_symbol,
            phase.phase,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Price feed unavailable",
        ) from exc
    price = int((phase.price_fiat * price_token_fiat) * (10**token_decimals))
    if phase.fee_percent > 0:
        price = int(price * (1 + (phase.fee_percent / 100)))

    # 3. The relayer is the `caller`, and `user_mint` credits the caller, so the
    # tokens end up in this account (the invest treasury). See the docstring:
    # that is the intended behaviour, not a missing recipient parameter.
    # Deriving the address from the key instead of reading a column makes it
    # impossible for the two to drift apart (a NULL legacy wallet column used
    # to reach `Address('None')` and fail with "Unsupported address type").
    try:
        relayer_secret = get_vault_client().get_invest_relayer(invest.id)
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

    relayer_keypair = Keypair.from_secret(relayer_secret)
    caller_address = relayer_keypair.public_key

    # A relayer with no spendable XLM cannot pay the fee, and the failure would
    # otherwise surface as an opaque transaction error after the Ed25519
    # signature has already been produced. Check first and say what is wrong.
    _require_relayer_funds(caller_address)

    nonce = get_user_nonce(
        caller_public_key=caller_address,
        contract_id=str(invest.contract_address),
    )

    # 4. Generate Ed25519 off-chain signature with the invest signer key.
    # The contract stores a single SignerKey, so every phase of an invest
    # shares the same signer; a per-phase key would only work for one of them.
    try:
        signer_secret = get_vault_client().get_invest_signer(invest.id)
    except SecretNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Invest signer key not provisioned in Vault",
        ) from exc
    except SecretBackendError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Vault is unreachable",
        ) from exc

    sig_bytes = sign_user_mint(
        secret_key=signer_secret,
        contract_id=str(invest.contract_address),
        amount=amount,
        price=price,
        nonce=nonce,
        uid=uid,
    )

    # 5. Build contract args for user_mint(caller, amount, price, nonce, uid, signature)
    args = [
        scval.to_address(caller_address),  # caller: Address
        scval.to_int128(amount),           # amount: i128
        scval.to_int128(price),            # price: i128
        scval.to_uint64(nonce),            # nonce: u64
        scval.to_uint64(uid),              # uid: u64
        scval.to_bytes(sig_bytes),         # signature: BytesN<64>
    ]

    # 6. Invoke user_mint — tx signed by the relayer key from Vault
    result = invoke_and_wait(
        secret_key=relayer_secret,
        contract_id=str(invest.contract_address),
        function_name="user_mint",
        args=args,
    )

    logging.info(
        f"Stellar user_mint for user {uid} -> treasury {caller_address}: "
        f"{amount} tokens, price={price}, tx={result.get('transaction_hash')}"
    )

    return result


def mint_tokens_to_pooled_wallets(
    invest: models_invest.Invest,
    amount: int,
    uid: int,
    db: Session,
    phase,
):
    """Mint into the invest treasury pool (the relayer account).

    Named after the old `pooled_wallet` column: the pool still exists, it just
    lives in Vault now. See `_mint_tokens_stellar` for why the recipient is the
    signing account and why the admin-only `mint` must not be used instead.
    """
    return _mint_tokens_stellar(invest, amount, uid, db, phase)


def get_active_phase(invest_id: int, db: Session) -> models_invest.InvestMintPhases:
    current_datetime = datetime.now()

    q = db.query(models_invest.InvestMintPhases)
    q = q.filter(models_invest.InvestMintPhases.invest_id == invest_id)
    q = q.filter(models_invest.InvestMintPhases.date_start <= current_datetime)
    q = q.filter(models_invest.InvestMintPhases.date_end >= current_datetime)

    phase_item = q.first()

    if not phase_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.InvestMintPhases not found",
        )

    return phase_item
