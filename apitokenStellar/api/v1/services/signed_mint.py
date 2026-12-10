"""Signing a mint quote.

The flow is deliberately ordered so that nothing irreversible happens before
every check passes:

1. the quote is the caller's own and still usable;
2. the order still yields the same payment token and treasury the quote was
   issued for (a substituted address refuses to sign);
3. the treasury exists on chain and can pay mint fees, so the self-service mint
   does not fail after the investor already paid for the `approve`;
4. on-chain compliance says the current wallet may buy;
5. the nonce is read and parsed, with bounded retries, or the request fails
   with `503`;
6. the signer key is read from Vault;
7. only then is the v2 preimage built, signed, and the quote claimed.

Any failure before step 7 leaves the quote unused and returns no signature.
`HTTPException` status codes are preserved as required: `409` for an unfunded
treasury, an unspent Vault secret or a stale quote, `503` for an unreachable
registry or RPC.
"""

import calendar
import logging
import time
from datetime import datetime
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session
from starlette import status
from stellar_sdk import Keypair, StrKey

from api.v1.services.quotes import (
    QuoteError,
    consume_quote,
    ensure_quote_is_usable,
    verify_quote_matches_order,
)
from blockchain.stellar.mint_preimage import (
    FUNCTION_USER_MINT,
    FUNCTION_USER_MINT_WITH_TOKEN,
    PreimageError,
    mint_preimage_v2_hash,
    raw_account_id,
    raw_contract_id,
)
from blockchain.stellar.network import current_network_id, current_network_name
from api.v1.services.compliance import assert_wallet_compliance
from blockchain.nft_utils import _require_relayer_funds
from blockchain.stellar.stellar_utils import (
    NonceUnavailableError,
    get_user_nonce_strict,
)
from config import COMPLIANT_ID_CONTRACT_ID
from vault.vault_client import SecretBackendError, SecretNotFoundError, get_vault_client

# Three attempts is enough to ride out one flaky RPC without letting a slow
# registry hold a request open indefinitely.
NONCE_READ_ATTEMPTS = 3
NONCE_RETRY_DELAY_SECONDS = 0.2

COMPLIANCE_MIN_LEVEL = 1


def _function_for_order(order) -> int:
    """Mint entry point implied by the order kind.

    A crypto order is self-service: the investor's wallet is the caller and the
    payment is pulled from its allowance (`user_mint_with_token`). A fiat order
    was already paid; its custody path uses `user_mint` (task 4.2).
    """
    kind = str(getattr(order, "kind", "") or "")
    if kind == "crypto":
        return FUNCTION_USER_MINT_WITH_TOKEN
    if kind == "fiat":
        return FUNCTION_USER_MINT
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="server.Order kind does not support a signed mint",
    )


def read_nonce_with_retries(
    caller_public_key: str,
    contract_id: str,
    *,
    attempts: int = NONCE_READ_ATTEMPTS,
    delay: float = NONCE_RETRY_DELAY_SECONDS,
) -> int:
    """Read the on-chain nonce, retrying a bounded number of times.

    Raises `NonceUnavailableError` when every attempt failed. There is no
    fallback value.
    """
    last_error: Optional[Exception] = None
    for attempt in range(1, attempts + 1):
        try:
            return get_user_nonce_strict(caller_public_key, contract_id)
        except NonceUnavailableError as exc:
            last_error = exc
            if attempt < attempts:
                time.sleep(delay)
    logging.error(
        "Nonce unavailable for %s on %s after %s attempts: %s",
        caller_public_key,
        contract_id,
        attempts,
        last_error,
    )
    raise NonceUnavailableError("nonce unavailable after bounded retries")


def require_compliant_wallet(
    db: Session,
    *,
    user,
    wallet_address: str,
    contract_id: Optional[str] = None,
    min_level: int = COMPLIANCE_MIN_LEVEL,
    expected_country: Optional[str] = None,
) -> None:
    """Deny a non-compliant wallet and fail closed when the registry is down."""
    assert_wallet_compliance(
        db,
        user=user,
        wallet_address=wallet_address,
        expected_country=expected_country,
        contract_id=contract_id,
        min_level=min_level,
    )


def _get_signer_secret(invest_id: int) -> str:
    try:
        return str(get_vault_client().get_invest_signer(invest_id))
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


def _expires_at_seconds(expires_at: datetime) -> int:
    return calendar.timegm(expires_at.utctimetuple())


def _sign_and_consume(
    db: Session,
    *,
    quote,
    signer_secret: str,
    caller_address: str,
    contract_address: str,
    function: int,
    nonce: int,
    payment_token_address: Optional[str] = None,
    treasury_address: Optional[str] = None,
    now: Optional[datetime] = None,
) -> dict:
    """Build the v2 digest, sign it and consume the quote atomically."""
    # Read once, from the value that is on the row, and use the same number for
    # the digest and for the response: a client that rebuilds the preimage must
    # never see a different `expires_at` from the one that was signed.
    expires_at_seconds = _expires_at_seconds(quote.expires_at)
    try:
        network_id = current_network_id()
        premium = dict(
            network_id=network_id,
            contract_id=raw_contract_id(contract_address),
            caller=raw_account_id(caller_address),
            function=function,
            amount=int(quote.amount),
            total_payment=int(quote.total_payment),
            quote_id=quote.quote_id,
            nonce=nonce,
            expires_at=expires_at_seconds,
        )
        if function == FUNCTION_USER_MINT_WITH_TOKEN:
            # The payment suffix is part of the digest, so the payment token
            # and treasury are pinned by the signature. They come from the
            # order (re-validated against the quote), never from config or the
            # request.
            premium["payment_token"] = raw_contract_id(payment_token_address)
            premium["treasury"] = raw_account_id(treasury_address)
        # Built once so the digest signed and the digest the client can rebuild
        # come from the same bytes. `build_mint_preimage_v2` is the authority.
        digest = mint_preimage_v2_hash(**premium)
    except (PreimageError, QuoteError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Quote cannot be signed",
        ) from exc

    keypair = Keypair.from_secret(signer_secret)
    signature = keypair.sign(digest)

    try:
        consume_quote(db, quote.quote_id, now=now)
    except QuoteError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"server.Quote rejected: {exc.code}",
        ) from exc

    db.commit()

    return {
        "quote_id": quote.quote_id,
        "network": quote.network,
        "network_id": network_id.hex(),
        "contract": contract_address,
        "payment_token": quote.payment_token,
        "treasury": quote.treasury_address,
        "caller": caller_address,
        "function": (
            "user_mint_with_token"
            if function == FUNCTION_USER_MINT_WITH_TOKEN
            else "user_mint"
        ),
        "function_tag": function,
        "amount": int(quote.amount),
        "total_payment": int(quote.total_payment),
        "nonce": nonce,
        "expires_at": expires_at_seconds,
        "signature": signature.hex(),
        "signer_public_key": StrKey.decode_ed25519_public_key(
            keypair.public_key
        ).hex(),
    }


def sign_quote(
    db: Session,
    *,
    quote,
    order,
    invest,
    user,
    wallet_address: str,
    now: Optional[datetime] = None,
) -> dict:
    """Validate, sign and consume one self-service (crypto) quote."""
    try:
        ensure_quote_is_usable(quote, now=now)
    except QuoteError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"server.Quote rejected: {exc.code}",
        ) from exc

    if int(quote.user_id) != int(user.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="server.Quote not found",
        )
    if str(quote.wallet_address) != str(wallet_address):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="server.Quote belongs to another wallet",
        )

    try:
        payment_token_address, treasury_address = verify_quote_matches_order(
            order, quote, current_network_name()
        )
    except QuoteError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"server.Quote rejected: {exc.code}",
        ) from exc

    contract_address = str(getattr(invest, "contract_address", "") or "").strip()
    if not contract_address:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Invest contract not deployed",
        )

    # `user_mint_with_token` reads `balance(treasury)` before pulling the
    # payment, so a treasury that does not exist on chain makes the mint revert
    # with the SAC's `AccountMissingError` (#6) *after* the investor has paid for
    # the `approve`: the wallet signs, pays a fee, and the purchase can never
    # settle. The check the custodial paths already use turns that into a 409
    # that names the address, before anything is signed or the quote consumed.
    _require_relayer_funds(treasury_address)

    require_compliant_wallet(
        db, user=user, wallet_address=wallet_address, expected_country=order.country
    )

    try:
        nonce = read_nonce_with_retries(wallet_address, contract_address)
    except NonceUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="server.Error reading the on-chain nonce",
        ) from exc

    signer_secret = _get_signer_secret(int(invest.id))
    function = _function_for_order(order)

    return _sign_and_consume(
        db,
        quote=quote,
        signer_secret=signer_secret,
        caller_address=wallet_address,
        contract_address=contract_address,
        function=function,
        nonce=nonce,
        payment_token_address=payment_token_address,
        treasury_address=treasury_address,
        now=now,
    )


def sign_custodial_quote(
    db: Session,
    *,
    quote,
    order,
    invest,
    investor,
    relayer_address: str,
    nonce: int,
    now: Optional[datetime] = None,
) -> dict:
    """Sign a custodial (`user_mint`, tag 1) quote for an approved fiat order.

    The caller — and therefore the account the contract credits — is the
    investment relayer, not the investor. The 173-byte preimage carries no
    payment token or treasury; the investor's wallet is still re-checked against
    the quote and against on-chain compliance before anything is signed.
    """
    try:
        ensure_quote_is_usable(quote, now=now)
    except QuoteError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"server.Quote rejected: {exc.code}",
        ) from exc

    if order.kind != "fiat" or int(quote.user_id) != int(investor.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Quote is not a custodial fiat quote",
        )

    try:
        verify_quote_matches_order(order, quote, current_network_name())
    except QuoteError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"server.Quote rejected: {exc.code}",
        ) from exc

    if str(quote.wallet_address) != str(investor.wallet_address or ""):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Order wallet is no longer the account's current wallet",
        )

    contract_address = str(getattr(invest, "contract_address", "") or "").strip()
    if not contract_address:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Invest contract not deployed",
        )

    require_compliant_wallet(
        db,
        user=investor,
        wallet_address=quote.wallet_address,
        expected_country=order.country,
    )

    signer_secret = _get_signer_secret(int(invest.id))

    return _sign_and_consume(
        db,
        quote=quote,
        signer_secret=signer_secret,
        caller_address=relayer_address,
        contract_address=contract_address,
        function=FUNCTION_USER_MINT,
        nonce=nonce,
        now=now,
    )
