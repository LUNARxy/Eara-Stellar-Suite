"""
Despliegue de instancias del contrato del token desde el backend.

Cada invest tiene su propio contrato. Este módulo sube el wasm compilado y crea
la instancia con los argumentos del constructor, sin depender del CLI `stellar`:
`stellar-sdk` ya expone las dos operaciones necesarias.

El constructor recibe todo lo que el contrato necesita para operar desde el
primer segundo (admins, threshold, metadata, red, registro de compliance, clave
del firmante y tokens de pago). Así el deploy deja la instancia comprable sin
esperar el timelock de las propuestas M-of-N, que sigue gobernando cualquier
cambio posterior.

El firmante es la cuenta de despliegue, cuya clave vive en Vault
(`secret/data/eara/platform/deploy`). Solo paga la subida y el despliegue: el
constructor escribe los admins recibidos como parámetro, así que esta cuenta no
conserva autoridad sobre el contrato creado.
"""

import base64
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import List, Optional

from stellar_sdk import Address, Keypair, Network, SorobanServer, StrKey
from stellar_sdk import scval, xdr
from stellar_sdk.contract import ContractClient
from stellar_sdk.utils import sha256

from blockchain.stellar.mint_preimage import network_id_from_passphrase
from config import STELLAR_NETWORK_PASSPHRASE, STELLAR_RPC_URL
from vault.vault_client import get_vault_client


# El Dockerfile multi-stage copia el wasm compilado junto al código: el código
# vive en /app/blockchain/stellar, así que `parents[2]` es /app (WORKDIR de la
# imagen) y el wasm queda en /app/contracts. Con `parents[3]` se buscaba en
# /contracts, una ruta que no existe en la imagen. En local se resuelve contra el
# workspace de contratos del repo.
_WASM_ENV_PATH = Path(__file__).resolve().parents[2] / "contracts" / "lunarxy_token.wasm"
# Segunda copia del wasm, fuera de /app, que el bind mount de desarrollo no tapa.
_WASM_IMAGE_PATH = Path("/opt/eara/lunarxy_token.wasm")
_WASM_WORKSPACE_PATH = (
    Path(__file__).resolve().parents[3]
    / "stellar_contracts"
    / "target"
    / "wasm32v1-none"
    / "release"
    / "lunarxy_token.wasm"
)
# En desarrollo el código se monta sobre /app y tapa /app/contracts; por eso la
# imagen lleva también la copia de /opt/eara. El target del workspace se monta
# aparte (ver docker-compose.yml) y, si existe, gana a la copia de la imagen:
# un build local reciente es lo que se despliega.
_WASM_MOUNT_PATH = Path("/contracts-wasm/lunarxy_token.wasm")


@lru_cache(maxsize=1)
def load_lunarxy_wasm() -> bytes:
    """
    Devuelve el wasm del contrato LunarXY.

    Se cachea porque el fichero no cambia en tiempo de ejecución y cada
    despliegue lo subiría de nuevo si se releyera.
    """
    override = os.environ.get("LUNARXY_WASM_PATH")
    candidates = []
    if override:
        candidates.append(Path(override))
    candidates.extend(
        [_WASM_ENV_PATH, _WASM_MOUNT_PATH, _WASM_IMAGE_PATH, _WASM_WORKSPACE_PATH]
    )

    for candidate in candidates:
        if candidate.is_file():
            logging.info("LunarXY wasm loaded from %s", candidate)
            return candidate.read_bytes()
    raise RuntimeError(
        "Token contract wasm not found. Build it with `stellar contract build` in "
        "stellar_contracts/ or rebuild the backend image."
    )


def deploy_lunarxy_contract(
    admins: List[str],
    threshold: int,
    name: str,
    symbol: str,
    compliance_registry: str,
    signer_key: bytes,
    payment_tokens: List[str],
    wasm: Optional[bytes] = None,
    salt: Optional[bytes] = None,
) -> "DeploymentResult":
    """
    Despliega una instancia del contrato LunarXY y devuelve su contract id.

    Los admins y el threshold los teclea el operador: el backend no puede
    deducirlos de la base de datos. El contrato impone sus propias reglas
    (3-10 admins sin duplicados, threshold entre 1 y el número de admins), así
    que la validación de aquí es solo para dar un error legible antes de pagar
    una transacción.

    El resto del constructor **nunca** viene de la petición: la red, el registro
    de compliance, la clave del firmante y los tokens de pago son estado del
    servidor. `services.deployment` los deriva (config, Vault y BD) y los pasa
    ya resueltos; aquí solo se validan para no pagar una transacción que la
    cadena rechazaría.

    Orden de los argumentos del constructor (ABI de 8):

        0 admins: Vec<Address>
        1 threshold: u32
        2 name: String
        3 symbol: String
        4 network_id: BytesN<32>
        5 compliance_registry: Address
        6 signer_key: BytesN<32>
        7 payment_tokens: Vec<Address>

    Args:
        admins: Direcciones Strkey (G...) de los administradores del contrato.
        threshold: Número de aprobaciones necesarias.
        name: Nombre del token.
        symbol: Símbolo del token.
        compliance_registry: Address (C...) del registro global Compliant-ID de
            la red activa. Una address de otra red deja el contrato sin poder
            comprobar elegibilidad.
        signer_key: Clave pública Ed25519 de 32 bytes del firmante del invest,
            la que el contrato verifica en `user_mint`/`user_mint_with_token`.
        payment_tokens: Addresses (C...) aceptadas como pago; el SAC nativo XLM
            debe estar siempre entre ellas.
        wasm: Wasm ya cargado; si se omite se lee del disco.
        salt: Salt determinista de 32 bytes. El caller lo deriva del invest y
            de la idempotency key, de modo que un reintento apunta al mismo
            contract id en vez de crear otro. Sin salt, el SDK usa uno aleatorio.

    Returns:
        `DeploymentResult` con el contract id (C...) y el hash del wasm que la
        red devolvió al subirlo.
    """
    if not 3 <= len(admins) <= 10:
        raise ValueError("The contract requires between 3 and 10 admins")
    if len(set(admins)) != len(admins):
        raise ValueError("Admins must not be repeated")
    if not 1 <= threshold <= len(admins):
        raise ValueError("Threshold must be between 1 and the number of admins")
    if salt is not None and len(salt) != 32:
        raise ValueError("salt must be 32 bytes long")
    if not StrKey.is_valid_contract(str(compliance_registry or "")):
        raise ValueError("compliance_registry must be a Soroban contract address (C...)")
    if not isinstance(signer_key, (bytes, bytearray)) or len(signer_key) != 32:
        raise ValueError("signer_key must be 32 bytes long")
    if not payment_tokens:
        raise ValueError("payment_tokens must list at least the native XLM contract")
    if len(set(payment_tokens)) != len(payment_tokens):
        # The contract panics on a duplicate entry, and that would be paid for.
        raise ValueError("payment_tokens must not repeat")
    for token in payment_tokens:
        if not StrKey.is_valid_contract(str(token or "")):
            raise ValueError("every payment token must be a Soroban contract address (C...)")

    if wasm is None:
        wasm = load_lunarxy_wasm()

    # Strict read: a missing key raises, it is never replaced by a database
    # value or a freshly generated key.
    deploy_secret = get_vault_client().get_platform_deploy()
    signer = Keypair.from_secret(deploy_secret)
    source = signer.public_key
    server = SorobanServer(STELLAR_RPC_URL)

    constructor_args = [
        scval.to_vec([scval.to_address(admin) for admin in admins]),
        scval.to_uint32(threshold),
        scval.to_string(name),
        scval.to_string(symbol),
        # The contract binds the network into the signed mint preimage, so the
        # constructor must receive the same 32-byte id the signer uses:
        # SHA-256 of the active network passphrase. Hardcoding it would let a
        # testnet-deployed contract verify mainnet-signed mints, or vice versa.
        scval.to_bytes(network_id_from_passphrase(STELLAR_NETWORK_PASSPHRASE)),
        # The registry is part of the constructor so a fresh instance can check
        # eligibility immediately; proposing it afterwards would leave the
        # contract unusable for the duration of the governance timelock.
        scval.to_address(compliance_registry),
        # Ed25519 public key `user_mint` verifies every signed mint against.
        # Registering it here avoids waiting for a signer-rotation proposal.
        scval.to_bytes(bytes(signer_key)),
        # SEP-41 contracts the instance accepts as payment; the native XLM SAC
        # is always one of them, otherwise `user_mint_with_token` could pull no
        # funds at all.
        scval.to_vec([scval.to_address(token) for token in payment_tokens]),
    ]

    logging.info("Uploading LunarXY wasm (%d bytes)", len(wasm))
    wasm_id = ContractClient.upload_contract_wasm(
        contract=wasm,
        source=source,
        signer=signer,
        soroban_server=server,
        network_passphrase=STELLAR_NETWORK_PASSPHRASE,
    )

    logging.info("Creating LunarXY instance with threshold %s", threshold)
    contract_id = ContractClient.create_contract(
        wasm_id=wasm_id,
        source=source,
        signer=signer,
        soroban_server=server,
        constructor_args=constructor_args,
        salt=salt,
        network_passphrase=STELLAR_NETWORK_PASSPHRASE,
    )

    logging.info("LunarXY contract deployed at %s", contract_id)
    return DeploymentResult(contract_id=contract_id, wasm_hash=bytes(wasm_id).hex())


def deploy_source_address() -> str:
    """Public address of the platform deploy account (pays fees, holds no power)."""
    return Keypair.from_secret(get_vault_client().get_platform_deploy()).public_key


def derive_contract_id(
    source_address: str, salt: bytes, network_passphrase: str = STELLAR_NETWORK_PASSPHRASE
) -> str:
    """Contract id a `create_contract` from `source_address` with `salt` produces.

    Soroban derives the id from the network, the source account and the salt, so
    it is known *before* the transaction is sent. Recording it lets a retry or
    the reconciler recognise a contract that was created on-chain while the
    backend was interrupted, instead of deploying a second one.
    """
    if len(salt) != 32:
        raise ValueError("salt must be 32 bytes long")

    preimage = xdr.HashIDPreimage(
        xdr.EnvelopeType.ENVELOPE_TYPE_CONTRACT_ID,
        contract_id=xdr.HashIDPreimageContractID(
            network_id=xdr.Hash(Network(network_passphrase).network_id()),
            contract_id_preimage=xdr.ContractIDPreimage(
                xdr.ContractIDPreimageType.CONTRACT_ID_PREIMAGE_FROM_ADDRESS,
                from_address=xdr.ContractIDPreimageFromAddress(
                    address=Address(source_address).to_xdr_sc_address(),
                    salt=xdr.Uint256(salt),
                ),
            ),
        ),
    )
    return StrKey.encode_contract(sha256(preimage.to_xdr_bytes()))


def _decode_entry_data(raw: bytes) -> "xdr.LedgerEntryData":
    """Decode a base64 payload into contract-data XDR.

    `getLedgerEntries` returns the entry *data* (the RPC's `xdr` field is a
    `LedgerEntryData`), while older fixtures and callers may hand over a full
    `LedgerEntry`. Both are accepted; the data union is what the parser needs.
    """
    try:
        return xdr.LedgerEntryData.from_xdr_bytes(raw)
    except Exception:
        return xdr.LedgerEntry.from_xdr_bytes(raw).data


def _as_ledger_entry_data(entry) -> Optional["xdr.LedgerEntryData"]:
    """Normalise the payloads `get_contract_data` callers may hand us.

    Accepted shapes:

    * `LedgerEntryResult` (the SDK's return type): `.xdr` is a base64 string.
    * a dict with an `xdr` field (raw RPC JSON).
    * a decoded `LedgerEntryData` or `LedgerEntry`.
    * a pre-decoded entry-like object (legacy tests).
    """
    if entry is None:
        return None
    if isinstance(entry, xdr.LedgerEntryData):
        return entry
    if isinstance(entry, xdr.LedgerEntry):
        return entry.data

    raw = entry.get("xdr") if isinstance(entry, dict) else getattr(entry, "xdr", None)
    if isinstance(raw, (bytes, bytearray)):
        return _decode_entry_data(bytes(raw))
    if isinstance(raw, str):
        return _decode_entry_data(base64.b64decode(raw.encode()))

    # Legacy entry-like object: either the data itself or a LedgerEntry wrapper.
    if hasattr(entry, "data"):
        return entry.data
    if raw is not None and hasattr(raw, "data"):
        return raw.data
    raise TypeError("unsupported ledger entry payload")


def wasm_hash_from_instance_entry(entry) -> Optional[str]:
    """WASM hash of the contract instance in a `get_contract_data` result.

    Accepts a `LedgerEntryResult` (base64 `.xdr`), a decoded `LedgerEntry` or
    `LedgerEntryData`, a dict with an `xdr` field, or a pre-decoded entry-like
    object. Returns None when the entry is absent or does not hold a WASM
    contract instance (for example a Stellar Asset Contract). Pure: no RPC, so
    it is testable.

    Raises `ValueError`/`TypeError` when the payload cannot be decoded; callers
    that need to tell "absent" from "unreadable" must handle that.
    """
    data = _as_ledger_entry_data(entry)
    if data is None:
        return None
    try:
        if data.type != xdr.LedgerEntryType.CONTRACT_DATA:
            return None
        val = data.contract_data.val
        if val.type != xdr.SCValType.SCV_CONTRACT_INSTANCE:
            return None
        executable = val.instance.executable
        if executable.type != xdr.ContractExecutableType.CONTRACT_EXECUTABLE_WASM:
            return None
        return bytes(executable.wasm_hash.hash).hex()
    except AttributeError as exc:
        raise TypeError("ledger entry does not hold a contract instance") from exc


def read_contract_wasm_hash(contract_id: str) -> Optional[str]:
    """WASM hash currently deployed at `contract_id`, or None when it is absent.

    Distinguishes three outcomes:

    * None: the contract does not exist (real absence).
    * a hash: the contract exists and its WASM hash was read.
    * `WasmHashUnavailable`: the contract exists but the hash could not be read.

    Raises `ContractProbeError` when the RPC cannot answer: "could not check"
    must never be reported as "does not exist", because the reconciler would
    then mark a healthy deployment failed.
    """
    server = SorobanServer(STELLAR_RPC_URL)
    try:
        entry = server.get_contract_data(
            contract_id=contract_id,
            key=xdr.SCVal(xdr.SCValType.SCV_LEDGER_KEY_CONTRACT_INSTANCE),
        )
    except Exception as exc:
        raise ContractProbeError(contract_id) from exc
    if entry is None:
        return None
    try:
        wasm_hash = wasm_hash_from_instance_entry(entry)
    except Exception as exc:  # noqa: BLE001 - any decode failure is "unreadable"
        raise WasmHashUnavailable(contract_id) from exc
    if wasm_hash is None:
        # The entry exists but carries no WASM executable: the recorded contract
        # is there, its hash is just not readable. Never treat this as absence.
        raise WasmHashUnavailable(contract_id)
    return wasm_hash


class ContractProbeError(RuntimeError):
    """The chain could not be read; the recorded evidence was not disproved."""

    def __init__(self, contract_id: str):
        self.contract_id = contract_id
        super().__init__(f"could not read contract {contract_id} from the Soroban RPC")


class WasmHashUnavailable(ContractProbeError):
    """The contract exists, but its WASM hash cannot be read from the entry."""

    def __init__(self, contract_id: str):
        self.contract_id = contract_id
        RuntimeError.__init__(
            self,
            f"contract {contract_id} exists but its WASM hash is unavailable",
        )


@dataclass(frozen=True)
class DeploymentResult:
    contract_id: str
    wasm_hash: str
