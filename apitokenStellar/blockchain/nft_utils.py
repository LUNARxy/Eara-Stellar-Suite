import logging
import requests
from cachetools import cached, TTLCache
from datetime import datetime
from threading import Lock

from fastapi import HTTPException
from sqlalchemy.orm import Session
from starlette import status

from api.v1.models import models_invest
from blockchain.stellar.stellar_keypair import sign_user_mint
from blockchain.stellar.stellar_utils import invoke_and_wait, get_user_nonce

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


def _mint_tokens_stellar(
    invest: models_invest.Invest,
    amount: int,
    uid: int,
    db: Session,
    phase,
) -> dict:
    """
    Custodial mint of LunarXY tokens on Stellar/Soroban via user_mint.

    The backend acts as `caller` using invest.pooled_wallet (signs the Soroban tx
    with invest.pooled_wallet_key) and generates the Ed25519 off-chain signature
    (with invest.sign_secret) that the contract verifies.

    Flow:
        1. Get active phase (if not provided)
        2. Calculate price in XLM base units from phase fiat price + exchange rate
        3. Fetch the on-chain nonce for invest.pooled_wallet
        4. Sign the user_mint message with invest.sign_secret (off-chain Ed25519)
        5. Invoke user_mint on the contract, signing the tx with invest.pooled_wallet_key

    Args:
        invest: Invest record; invest.pooled_wallet is the Stellar caller (G...),
                invest.pooled_wallet_key is its secret key (S...)
        amount: Number of tokens to mint (i128)
        uid:    User ID in the database (u64)
        db:     SQLAlchemy session
        phase:  Active mint phase (or None to look it up)

    Returns:
        {"status": bool, "message": str, "result": ..., "transaction_hash": str}
    """
    from stellar_sdk import scval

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

    # 3. Get on-chain nonce for the caller (invest.pooled_wallet)
    caller_address = str(invest.pooled_wallet)
    nonce = get_user_nonce(
        caller_public_key=caller_address,
        contract_id=str(invest.contract_address),
    )

    # 4. Generate Ed25519 off-chain signature with the invest signer key.
    # The contract stores a single SignerKey, so every phase of an invest
    # shares the same signer; a per-phase key would only work for one of them.
    if not invest.sign_secret:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Invest signer key not configured",
        )
    sig_bytes = sign_user_mint(
        secret_key=str(invest.sign_secret),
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

    # 6. Invoke user_mint — tx signed by invest.pooled_wallet_key
    caller_secret_key = str(invest.pooled_wallet_key)
    result = invoke_and_wait(
        secret_key=caller_secret_key,
        contract_id=str(invest.contract_address),
        function_name="user_mint",
        args=args,
    )

    logging.info(
        f"Stellar user_mint for user {uid} -> {caller_address}: "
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
