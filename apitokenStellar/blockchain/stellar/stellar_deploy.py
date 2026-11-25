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
from functools import lru_cache
from pathlib import Path
from typing import List, Optional

from stellar_sdk import Keypair, SorobanServer
from stellar_sdk import scval
from stellar_sdk.contract import ContractClient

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
) -> str:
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

    Returns:
        El contract id (C...) de la instancia creada.
    """
    if not 3 <= len(admins) <= 10:
        raise ValueError("The contract requires between 3 and 10 admins")
    if len(set(admins)) != len(admins):
        raise ValueError("Admins must not be repeated")
    if not 1 <= threshold <= len(admins):
        raise ValueError("Threshold must be between 1 and the number of admins")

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
        network_passphrase=STELLAR_NETWORK_PASSPHRASE,
    )

    logging.info("LunarXY contract deployed at %s", contract_id)
    return contract_id
