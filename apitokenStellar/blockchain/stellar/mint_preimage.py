"""Canonical v2 signed-mint preimage.

This is the backend half of the layout defined in
`openspec/changes/security-hardening/design.md` and implemented by the contract
in `stellar_contracts/contracts/lunarxy-token/src/preimage.rs` (mirrored by its
test helper `test_helpers.rs`):

    "EARA_MINT_V2" || network_id(32) || contract_id(32) || caller(32)
      || function_tag(u8) || amount(i128 LE) || total_payment(i128 LE)
      || quote_id(16) || nonce(u64 LE) || expires_at(u64 LE)
      || payment_token(32) || treasury(32)   # user_mint_with_token only

Addresses are raw 32-byte keys (contract hash or Ed25519 public key), not
StrKey strings, so the encoding cannot drift between Python and Rust. Integers
are fixed-width little-endian. Ed25519 signs the SHA-256 digest of the whole
byte string.

The payment suffix is appended only for `user_mint_with_token`, the only entry
point that carries a payment token and a treasury: 173 bytes for `user_mint`
and 237 for `user_mint_with_token`. The function tag is inside the digest, so
the two lengths cannot be confused and a custodial signature can never be
replayed as a payment authorization.
"""

import hashlib
from typing import Optional, Union

from stellar_sdk import StrKey

MINT_PREIMAGE_PREFIX_V2 = b"EARA_MINT_V2"
MINT_PREIMAGE_V2_CUSTODIAL_LEN = 173
MINT_PREIMAGE_V2_PAYMENT_LEN = 237

FUNCTION_USER_MINT = 1
FUNCTION_USER_MINT_WITH_TOKEN = 2
FUNCTION_TAGS = {FUNCTION_USER_MINT, FUNCTION_USER_MINT_WITH_TOKEN}

_I128_MIN = -(2**127)
_I128_MAX = 2**127 - 1
_U64_MAX = 2**64 - 1

BytesLike = Union[bytes, bytearray]


class PreimageError(ValueError):
    """A value cannot be represented in the canonical preimage."""


def network_id_from_passphrase(passphrase: str) -> bytes:
    """Return the 32-byte network id: SHA-256 of the network passphrase."""
    if not passphrase:
        raise PreimageError("network passphrase is empty")
    return hashlib.sha256(passphrase.encode("utf-8")).digest()


def raw_contract_id(contract_id: str) -> bytes:
    """Decode a `C...` StrKey contract address to its raw 32-byte key."""
    try:
        raw = StrKey.decode_contract(contract_id)
    except Exception as exc:  # invalid checksum, wrong version byte, garbage
        raise PreimageError("invalid contract address") from exc
    if len(raw) != 32:
        raise PreimageError("contract address is not 32 bytes")
    return raw


def raw_account_id(account_id: str) -> bytes:
    """Decode a `G...` StrKey account address to its raw 32-byte public key."""
    try:
        raw = StrKey.decode_ed25519_public_key(account_id)
    except Exception as exc:
        raise PreimageError("invalid account address") from exc
    if len(raw) != 32:
        raise PreimageError("account address is not 32 bytes")
    return raw


def quote_id_bytes(quote_id: Union[str, BytesLike]) -> bytes:
    """Normalise a quote id to its 16 raw bytes.

    Accepts the 32-character hex form stored in the database or the 16 bytes
    themselves.
    """
    if isinstance(quote_id, (bytes, bytearray)):
        raw = bytes(quote_id)
    else:
        text = str(quote_id or "").strip()
        if len(text) != 32:
            raise PreimageError("quote id must be 32 hex characters")
        try:
            raw = bytes.fromhex(text)
        except ValueError as exc:
            raise PreimageError("quote id is not hexadecimal") from exc
    if len(raw) != 16:
        raise PreimageError("quote id must be 16 bytes")
    return raw


def function_tag(function: Union[int, str]) -> int:
    """Resolve a function name or tag to the single byte bound in the preimage."""
    if isinstance(function, str):
        tags = {
            "user_mint": FUNCTION_USER_MINT,
            "user_mint_with_token": FUNCTION_USER_MINT_WITH_TOKEN,
        }
        try:
            return tags[function]
        except KeyError as exc:
            raise PreimageError("unknown mint function") from exc
    if function not in FUNCTION_TAGS:
        raise PreimageError("unknown mint function tag")
    return int(function)


def _check_i128(value: int, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise PreimageError(f"{field} must be an integer")
    if value < _I128_MIN or value > _I128_MAX:
        raise PreimageError(f"{field} does not fit in i128")
    return value


def _check_u64(value: int, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise PreimageError(f"{field} must be an integer")
    if value < 0 or value > _U64_MAX:
        raise PreimageError(f"{field} does not fit in u64")
    return value


def build_mint_preimage_v2(
    *,
    network_id: BytesLike,
    contract_id: BytesLike,
    caller: BytesLike,
    function: Union[int, str],
    amount: int,
    total_payment: int,
    quote_id: Union[str, BytesLike],
    nonce: int,
    expires_at: int,
    payment_token: Optional[BytesLike] = None,
    treasury: Optional[BytesLike] = None,
) -> bytes:
    """Build the unhashed v2 preimage, field order frozen by the design.

    `payment_token` and `treasury` are required for `user_mint_with_token` and
    forbidden for `user_mint`, matching the contract builder: a field can never
    be silently dropped from (or added to) the digest.
    """
    network_id = bytes(network_id)
    contract_id = bytes(contract_id)
    caller = bytes(caller)
    for name, value in (
        ("network_id", network_id),
        ("contract_id", contract_id),
        ("caller", caller),
    ):
        if len(value) != 32:
            raise PreimageError(f"{name} must be 32 bytes")

    tag = function_tag(function)
    preimage = b"".join(
        (
            MINT_PREIMAGE_PREFIX_V2,
            network_id,
            contract_id,
            caller,
            bytes((tag,)),
            _check_i128(amount, "amount").to_bytes(16, "little", signed=True),
            _check_i128(total_payment, "total_payment").to_bytes(
                16, "little", signed=True
            ),
            quote_id_bytes(quote_id),
            _check_u64(nonce, "nonce").to_bytes(8, "little"),
            _check_u64(expires_at, "expires_at").to_bytes(8, "little"),
        )
    )

    if tag == FUNCTION_USER_MINT_WITH_TOKEN:
        if payment_token is None or treasury is None:
            raise PreimageError(
                "payment_token and treasury are required for user_mint_with_token"
            )
        payment_key = bytes(payment_token)
        treasury_key = bytes(treasury)
        for name, value in (("payment_token", payment_key), ("treasury", treasury_key)):
            if len(value) != 32:
                raise PreimageError(f"{name} must be 32 bytes")
        preimage += payment_key + treasury_key
        expected_len = MINT_PREIMAGE_V2_PAYMENT_LEN
    else:
        if payment_token is not None or treasury is not None:
            raise PreimageError(
                "custodial mint preimage cannot bind payment addresses"
            )
        expected_len = MINT_PREIMAGE_V2_CUSTODIAL_LEN

    if len(preimage) != expected_len:
        raise PreimageError("preimage length does not match the frozen layout")
    return preimage


def mint_preimage_v2_hash(**kwargs) -> bytes:
    """SHA-256 digest of the v2 preimage: the 32 bytes Ed25519 signs."""
    return hashlib.sha256(build_mint_preimage_v2(**kwargs)).digest()
