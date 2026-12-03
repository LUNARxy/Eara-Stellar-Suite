"""Parse the mint invocation out of a Stellar transaction envelope.

A transaction hash proves nothing by itself: the same hash can come from any
operation on any contract. The canonical verifier needs the *arguments* of the
invoked function, so this module decodes the Soroban `InvokeContract` operation
from the envelope returned by the RPC and exposes exactly the fields the order
is checked against.

Parsing is pure: no network, no database. The RPC wrapper lives in
`stellar_utils.fetch_transaction_response`.
"""

from dataclasses import dataclass
from typing import Optional

from stellar_sdk import Address
from stellar_sdk.xdr import TransactionEnvelope

FUNCTION_USER_MINT = "user_mint"
FUNCTION_USER_MINT_WITH_TOKEN = "user_mint_with_token"

_USER_MINT_ARGS = 7
_USER_MINT_WITH_TOKEN_ARGS = 9


class EvidenceError(ValueError):
    """The transaction is not a well-formed LunarXY mint invocation."""


@dataclass(frozen=True)
class MintInvocation:
    network: str
    contract: str
    function: str
    caller: str
    amount: int
    total_payment: int
    quote_id: str
    nonce: int
    expires_at: int
    signature: bytes
    payment_token: Optional[str] = None
    treasury: Optional[str] = None


def _address(sc_val, field: str) -> str:
    if sc_val.address is None:
        raise EvidenceError(f"{field} is not an address")
    try:
        return Address.from_xdr_sc_address(sc_val.address).address
    except Exception as exc:
        raise EvidenceError(f"{field} cannot be decoded") from exc


def _i128(sc_val, field: str) -> int:
    if sc_val.i128 is None:
        raise EvidenceError(f"{field} is not an i128")
    return sc_val.i128.hi.int64 * (2**64) + sc_val.i128.lo.uint64


def _u64(sc_val, field: str) -> int:
    if sc_val.u64 is None:
        raise EvidenceError(f"{field} is not a u64")
    return int(sc_val.u64.uint64)


def _bytes(sc_val, field: str) -> bytes:
    if sc_val.bytes is None:
        raise EvidenceError(f"{field} is not bytes")
    return bytes(sc_val.bytes.sc_bytes)


def _invoke_contract(envelope_xdr: str):
    try:
        envelope = TransactionEnvelope.from_xdr(envelope_xdr)
    except Exception as exc:
        raise EvidenceError("transaction envelope cannot be decoded") from exc

    if envelope.v1 is None:
        raise EvidenceError("only v1 transaction envelopes are supported")

    operations = envelope.v1.tx.operations
    if len(operations) != 1:
        raise EvidenceError("mint transaction must contain exactly one operation")

    body = operations[0].body
    op = body.invoke_host_function_op
    if op is None:
        raise EvidenceError("transaction is not an invoke-host-function operation")

    host_function = op.host_function
    invoke = host_function.invoke_contract
    if invoke is None:
        raise EvidenceError("host function is not a contract invocation")

    return invoke


def parse_invocation(envelope_xdr: str, network: str) -> MintInvocation:
    """Decode the mint arguments from a transaction envelope.

    Raises `EvidenceError` for anything that is not exactly a LunarXY
    `user_mint` / `user_mint_with_token` invocation with the expected arity.
    """
    invoke = _invoke_contract(envelope_xdr)

    try:
        function = bytes(invoke.function_name.sc_symbol).decode("utf-8")
    except Exception as exc:
        raise EvidenceError("function name cannot be decoded") from exc

    try:
        contract = Address.from_xdr_sc_address(invoke.contract_address).address
    except Exception as exc:
        raise EvidenceError("contract address cannot be decoded") from exc

    args = invoke.args

    if function == FUNCTION_USER_MINT_WITH_TOKEN:
        if len(args) != _USER_MINT_WITH_TOKEN_ARGS:
            raise EvidenceError("user_mint_with_token has an unexpected arity")
        return MintInvocation(
            network=network,
            contract=contract,
            function=function,
            caller=_address(args[0], "caller"),
            amount=_i128(args[1], "amount"),
            payment_token=_address(args[2], "payment_token"),
            treasury=_address(args[3], "treasury"),
            total_payment=_i128(args[4], "total_payment"),
            quote_id=_bytes(args[5], "quote_id").hex(),
            nonce=_u64(args[6], "nonce"),
            expires_at=_u64(args[7], "expires_at"),
            signature=_bytes(args[8], "signature"),
        )

    if function == FUNCTION_USER_MINT:
        if len(args) != _USER_MINT_ARGS:
            raise EvidenceError("user_mint has an unexpected arity")
        return MintInvocation(
            network=network,
            contract=contract,
            function=function,
            caller=_address(args[0], "caller"),
            amount=_i128(args[1], "amount"),
            total_payment=_i128(args[2], "total_payment"),
            quote_id=_bytes(args[3], "quote_id").hex(),
            nonce=_u64(args[4], "nonce"),
            expires_at=_u64(args[5], "expires_at"),
            signature=_bytes(args[6], "signature"),
        )

    raise EvidenceError("transaction does not invoke a LunarXY mint function")
