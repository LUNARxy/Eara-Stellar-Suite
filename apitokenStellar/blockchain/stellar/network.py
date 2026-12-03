"""The Stellar network the backend is operating on.

`STELLAR_NETWORK` in `config.py` is the single selector: it derives the Horizon
and Soroban RPC endpoints, the passphrase and the native SAC. This module only
reports that selection and refuses an unknown network, so a quote for testnet
can never be signed by a backend pointed at mainnet.
"""

from blockchain.stellar.mint_preimage import (
    network_id_from_passphrase,
    raw_account_id,
    raw_contract_id,
)
from config import STELLAR_NETWORK, STELLAR_NETWORK_PASSPHRASE

NETWORK_PASSPHRASES = {
    "testnet": "Test SDF Network ; September 2015",
    "mainnet": "Public Global Stellar Network ; September 2015",
    "futurenet": "Test SDF Future Network ; October 2022",
}


class UnknownNetworkError(RuntimeError):
    """The configured passphrase does not name a supported network."""


def network_name_from_passphrase(passphrase: str) -> str:
    for name, known in NETWORK_PASSPHRASES.items():
        if passphrase == known:
            return name
    raise UnknownNetworkError("unrecognised Stellar network passphrase")


def current_network_name() -> str:
    """Name of the network selected by the backend configuration."""
    if STELLAR_NETWORK not in NETWORK_PASSPHRASES:
        raise UnknownNetworkError("unrecognised Stellar network")
    return STELLAR_NETWORK


def current_network_id() -> bytes:
    """32-byte id of the selected network, as bound in the signed preimage."""
    return network_id_from_passphrase(STELLAR_NETWORK_PASSPHRASE)


def is_account_address(value: str) -> bool:
    try:
        raw_account_id(value)
    except Exception:
        return False
    return True


def is_contract_address(value: str) -> bool:
    try:
        raw_contract_id(value)
    except Exception:
        return False
    return True
