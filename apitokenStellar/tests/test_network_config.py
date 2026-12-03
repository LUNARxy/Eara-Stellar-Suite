"""Single Stellar network selector (OpenSpec 12.3).

Maps to rows SNC-01..SNC-04 of `docs/security-test-matrix.md`. The selector is
`STELLAR_NETWORK`; Horizon, Soroban RPC, the passphrase and the native SAC are
derived from it, and a startup that mixes two networks must fail loudly.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from stellar_sdk import Asset

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TESTNET_HORIZON = "https://horizon-testnet.stellar.org"
TESTNET_RPC = "https://soroban-testnet.stellar.org"
TESTNET_PASSPHRASE = "Test SDF Network ; September 2015"
TESTNET_COMPLIANT_ID = (
    "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"
)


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


def test_selector_derives_testnet_values():
    settings = _settings(STELLAR_NETWORK="testnet")

    assert settings.STELLAR_HORIZON_URL == TESTNET_HORIZON
    assert settings.STELLAR_RPC_URL == TESTNET_RPC
    assert settings.STELLAR_NETWORK_PASSPHRASE == TESTNET_PASSPHRASE
    assert settings.COMPLIANT_ID_CONTRACT_ID == TESTNET_COMPLIANT_ID
    assert settings.STELLAR_NATIVE_SAC_CONTRACT_ID == Asset.native().contract_id(
        TESTNET_PASSPHRASE
    )
    assert settings.STELLAR_NATIVE_SAC_CONTRACT_ID.startswith("C")


def test_network_change_updates_all_values():
    testnet = _settings(STELLAR_NETWORK="testnet")
    mainnet = _settings(STELLAR_NETWORK="mainnet")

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
    # No mainnet registry is deployed yet; the selector must not fall back to
    # the testnet contract.
    assert mainnet.COMPLIANT_ID_CONTRACT_ID == ""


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
    result = _import_config(
        tmp_path, {"STELLAR_NETWORK": "mainnet", field: value}
    )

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
