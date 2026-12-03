"""Single Stellar network selector (OpenSpec 12.3).

Maps to rows SNC-01..SNC-04 of `docs/security-test-matrix.md`. The selector is
`STELLAR_NETWORK`; Horizon, Soroban RPC, the passphrase and the native SAC are
derived from it, and a startup that mixes two networks must fail loudly.

D-08: `mainnet` has no default Soroban RPC and no registry in the table. Both
must be supplied explicitly, must belong to mainnet and must be valid, or the
backend refuses to start.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from stellar_sdk import Asset, StrKey

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TESTNET_HORIZON = "https://horizon-testnet.stellar.org"
TESTNET_RPC = "https://soroban-testnet.stellar.org"
TESTNET_PASSPHRASE = "Test SDF Network ; September 2015"
TESTNET_COMPLIANT_ID = (
    "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"
)

MAINNET_HORIZON = "https://horizon.stellar.org"
MAINNET_RPC = "https://rpc-mainnet.example.net/soroban"
MAINNET_PASSPHRASE = "Public Global Stellar Network ; September 2015"
# A syntactically valid contract address that is not the testnet registry.
MAINNET_COMPLIANT_ID = StrKey.encode_contract(bytes([0x42]) * 32)


def _settings(**overrides):
    """Build a Settings instance isolated from the checkout's `.env`."""
    from config import Settings

    values = {
        "_env_file": None,
        "SQLALCHEMY_DATABASE_URL": "sqlite://",
        "JWT_SECRET_KEY": "test-only-jwt-secret-not-for-production",
    }
    values.update(overrides)
    return Settings(**values)


def _import_config(tmp_path, extra_env):
    """Import `config` in a subprocess so startup failures are observable."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(PROJECT_ROOT),
        "SQLALCHEMY_DATABASE_URL": "sqlite://",
        "JWT_SECRET_KEY": "test-only-jwt-secret-not-for-production",
        "IS_DEVELOPMENT_ENVIROMENT": "true",
    }
    env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-c", "import config"],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _mainnet_env(**overrides):
    env = {
        "STELLAR_NETWORK": "mainnet",
        "STELLAR_RPC_URL": MAINNET_RPC,
        "COMPLIANT_ID_CONTRACT_ID": MAINNET_COMPLIANT_ID,
    }
    env.update(overrides)
    return env


def test_selector_derives_testnet_values():
    settings = _settings(STELLAR_NETWORK="testnet")

    assert settings.STELLAR_HORIZON_URL == TESTNET_HORIZON
    assert settings.STELLAR_RPC_URL == TESTNET_RPC
    assert settings.STELLAR_NETWORK_PASSPHRASE == TESTNET_PASSPHRASE
    assert settings.COMPLIANT_ID_CONTRACT_ID == TESTNET_COMPLIANT_ID
    assert StrKey.is_valid_contract(settings.COMPLIANT_ID_CONTRACT_ID)
    assert settings.STELLAR_NATIVE_SAC_CONTRACT_ID == Asset.native().contract_id(
        TESTNET_PASSPHRASE
    )
    assert settings.STELLAR_NATIVE_SAC_CONTRACT_ID.startswith("C")


def test_testnet_still_starts_with_no_extra_configuration(tmp_path):
    """D-08 hardens mainnet only; testnet keeps its defaults."""
    result = _import_config(tmp_path, {"STELLAR_NETWORK": "testnet"})

    assert result.returncode == 0, result.stderr


def test_network_change_updates_all_values():
    testnet = _settings(STELLAR_NETWORK="testnet")
    mainnet = _settings(**_mainnet_env())

    assert testnet.STELLAR_HORIZON_URL != mainnet.STELLAR_HORIZON_URL
    assert testnet.STELLAR_RPC_URL != mainnet.STELLAR_RPC_URL
    assert (
        testnet.STELLAR_NETWORK_PASSPHRASE
        != mainnet.STELLAR_NETWORK_PASSPHRASE
    )
    assert (
        testnet.STELLAR_NATIVE_SAC_CONTRACT_ID
        != mainnet.STELLAR_NATIVE_SAC_CONTRACT_ID
    )
    # The explicit mainnet values are used as given, never replaced with the
    # testnet registry or a community RPC.
    assert mainnet.STELLAR_RPC_URL == MAINNET_RPC
    assert mainnet.COMPLIANT_ID_CONTRACT_ID == MAINNET_COMPLIANT_ID


def test_matching_legacy_values_are_accepted(tmp_path):
    """A compose file that still passes the trio keeps working when consistent."""
    result = _import_config(
        tmp_path,
        {
            "STELLAR_NETWORK": "testnet",
            "STELLAR_HORIZON_URL": TESTNET_HORIZON,
            "STELLAR_RPC_URL": TESTNET_RPC,
            "STELLAR_NETWORK_PASSPHRASE": TESTNET_PASSPHRASE,
            "COMPLIANT_ID_CONTRACT_ID": TESTNET_COMPLIANT_ID,
        },
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "field, value",
    [
        ("STELLAR_HORIZON_URL", TESTNET_HORIZON),
        ("STELLAR_RPC_URL", TESTNET_RPC),
        ("STELLAR_NETWORK_PASSPHRASE", TESTNET_PASSPHRASE),
        ("COMPLIANT_ID_CONTRACT_ID", TESTNET_COMPLIANT_ID),
    ],
)
def test_mixed_network_startup_fails(tmp_path, field, value):
    result = _import_config(tmp_path, {"STELLAR_NETWORK": "mainnet", field: value})

    assert result.returncode != 0
    assert field in result.stderr


def test_missing_or_unknown_network_fails(tmp_path):
    unknown = _import_config(tmp_path, {"STELLAR_NETWORK": "stellar-dev"})
    assert unknown.returncode != 0
    assert "STELLAR_NETWORK" in unknown.stderr

    missing_in_production = _import_config(
        tmp_path,
        {
            "ENVIRONMENT": "production",
            "IS_DEVELOPMENT_ENVIROMENT": "false",
        },
    )
    assert missing_in_production.returncode != 0
    assert "STELLAR_NETWORK" in missing_in_production.stderr


def test_mainnet_has_no_default_rpc_or_registry():
    """D-08: nothing in the tree may point mainnet at a community endpoint."""
    from config import STELLAR_NETWORKS

    assert STELLAR_NETWORKS["mainnet"]["rpc_url"] is None
    assert STELLAR_NETWORKS["mainnet"]["compliant_id_contract_id"] is None

    source = (PROJECT_ROOT / "config.py").read_text(encoding="utf-8")
    assert "mainnet.sorobanrpc.com" not in source

    # And selecting mainnet with nothing else must fail rather than fall back.
    with pytest.raises(ValueError):
        _settings(STELLAR_NETWORK="mainnet")


def test_mainnet_requires_an_explicit_rpc(tmp_path):
    result = _import_config(
        tmp_path, _mainnet_env(STELLAR_RPC_URL="")
    )

    assert result.returncode != 0
    assert "STELLAR_RPC_URL is required" in result.stderr
    assert "STELLAR_NETWORK=mainnet" in result.stderr


def test_mainnet_requires_an_explicit_registry(tmp_path):
    result = _import_config(
        tmp_path, _mainnet_env(COMPLIANT_ID_CONTRACT_ID="")
    )

    assert result.returncode != 0
    assert "COMPLIANT_ID_CONTRACT_ID is required" in result.stderr
    assert "registry" in result.stderr


def test_mainnet_starts_with_an_explicit_rpc_and_registry(tmp_path):
    result = _import_config(tmp_path, _mainnet_env())

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "registry",
    [
        "not-an-address",
        "CABC",
        "GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF",
    ],
)
def test_mainnet_rejects_a_registry_that_is_not_a_contract(
    tmp_path, registry
):
    result = _import_config(
        tmp_path, _mainnet_env(COMPLIANT_ID_CONTRACT_ID=registry)
    )

    assert result.returncode != 0
    assert "COMPLIANT_ID_CONTRACT_ID" in result.stderr
    assert "contract" in result.stderr.lower()


def test_mainnet_rejects_an_invalid_rpc_url(tmp_path):
    result = _import_config(
        tmp_path, _mainnet_env(STELLAR_RPC_URL="rpc-mainnet.example.net")
    )

    assert result.returncode != 0
    assert "STELLAR_RPC_URL" in result.stderr
    assert "http" in result.stderr.lower()


@pytest.mark.parametrize(
    "field, value, other_network",
    [
        ("STELLAR_RPC_URL", TESTNET_RPC, "testnet"),
        ("COMPLIANT_ID_CONTRACT_ID", TESTNET_COMPLIANT_ID, "testnet"),
    ],
)
def test_mainnet_rejects_another_networks_endpoint_or_registry(
    tmp_path, field, value, other_network
):
    result = _import_config(tmp_path, _mainnet_env(**{field: value}))

    assert result.returncode != 0
    assert field in result.stderr
    assert other_network in result.stderr


def test_derived_mainnet_values_are_consistent():
    settings = _settings(**_mainnet_env())

    assert settings.STELLAR_NETWORK == "mainnet"
    assert settings.STELLAR_NETWORK_PASSPHRASE == MAINNET_PASSPHRASE
    assert settings.STELLAR_HORIZON_URL == MAINNET_HORIZON
    assert settings.STELLAR_RPC_URL == MAINNET_RPC
    assert settings.COMPLIANT_ID_CONTRACT_ID == MAINNET_COMPLIANT_ID
    assert settings.STELLAR_NATIVE_SAC_CONTRACT_ID == Asset.native().contract_id(
        MAINNET_PASSPHRASE
    )
