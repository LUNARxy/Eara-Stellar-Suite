"""
Despliegue de instancias del contrato LunarXY desde el backend.

Cada invest tiene su propio contrato. Este módulo sube el wasm compilado y crea
la instancia con los argumentos del constructor, sin depender del CLI `stellar`:
`stellar-sdk` ya expone las dos operaciones necesarias.

El firmante es la cuenta de despliegue, cuya clave vive en Vault
(`secret/data/eara/platform/deploy`). Solo paga la subida y el despliegue: el
constructor escribe los admins recibidos como parámetro, así que esta cuenta no
conserva autoridad sobre el contrato creado.
"""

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

from config import STELLAR_NETWORK_PASSPHRASE, STELLAR_RPC_URL
from vault.vault_client import get_vault_client


# El Dockerfile multi-stage copia el wasm compilado junto al código. En local se
# resuelve contra el workspace de contratos del repo.
_WASM_ENV_PATH = Path(__file__).resolve().parents[3] / "contracts" / "lunarxy_token.wasm"
_WASM_WORKSPACE_PATH = (
    Path(__file__).resolve().parents[3]
    / "stellar_contracts"
    / "target"
    / "wasm32v1-none"
    / "release"
    / "lunarxy_token.wasm"
)
# En desarrollo el código se monta sobre /app y tapa el wasm de la imagen, así
# que el target del workspace se monta aparte (ver docker-compose.yml).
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
    candidates.extend([_WASM_ENV_PATH, _WASM_MOUNT_PATH, _WASM_WORKSPACE_PATH])

    for candidate in candidates:
        if candidate.is_file():
            logging.info("LunarXY wasm loaded from %s", candidate)
            return candidate.read_bytes()
    raise RuntimeError(
        "LunarXY wasm not found. Build it with `stellar contract build` in "
        "stellar_contracts/ or rebuild the backend image."
    )


def deploy_lunarxy_contract(
    admins: List[str],
    threshold: int,
    name: str,
    symbol: str,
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

    Args:
        admins: Direcciones Strkey (G...) de los administradores del contrato.
        threshold: Número de aprobaciones necesarias.
        name: Nombre del token.
        symbol: Símbolo del token.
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


def wasm_hash_from_instance_entry(entry) -> Optional[str]:
    """WASM hash of the contract instance in a `get_contract_data` result.

    Returns None when the instance is a Stellar Asset Contract (no wasm) or the
    entry does not hold a contract instance. Pure: no RPC, so it is testable.
    """
    try:
        data = entry.xdr.data
        if data.type != xdr.LedgerEntryType.CONTRACT_DATA:
            return None
        val = data.contract_data.val
        if val.type != xdr.SCValType.SCV_CONTRACT_INSTANCE:
            return None
        executable = val.instance.executable
        if executable.type != xdr.ContractExecutableType.CONTRACT_EXECUTABLE_WASM:
            return None
        return bytes(executable.wasm_hash.hash).hex()
    except (AttributeError, TypeError):
        return None


def read_contract_wasm_hash(contract_id: str) -> Optional[str]:
    """WASM hash currently deployed at `contract_id`, or None when it is absent.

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
    return wasm_hash_from_instance_entry(entry)


class ContractProbeError(RuntimeError):
    """The chain could not be read; the recorded evidence was not disproved."""

    def __init__(self, contract_id: str):
        self.contract_id = contract_id
        super().__init__(f"could not read contract {contract_id} from the Soroban RPC")


@dataclass(frozen=True)
class DeploymentResult:
    contract_id: str
    wasm_hash: str
