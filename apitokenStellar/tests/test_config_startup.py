"""Startup configuration tests (OpenSpec 7.1)."""

import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
COMPOSE = PROJECT_ROOT.parent / "docker-compose.yml"

STRONG_SECRET = "f3a9c1e7b5d24680f3a9c1e7b5d24680f3a9c1e7b5d24680f3a9c1e7b5d24680"
DEFAULT_SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


def _import_config(tmp_path, extra_env):
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(PROJECT_ROOT),
        "SQLALCHEMY_DATABASE_URL": "sqlite://",
        **extra_env,
    }
    return subprocess.run(
        [sys.executable, "-c", "import config"],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_missing_jwt_secret_fails_startup(tmp_path):
    result = _import_config(tmp_path, {})
    assert result.returncode != 0
    assert "JWT_SECRET_KEY" in result.stderr


def test_production_rejects_test_secret(tmp_path):
    result = _import_config(
        tmp_path,
        {
            "ENVIRONMENT": "production",
            "IS_DEVELOPMENT_ENVIROMENT": "false",
            "STELLAR_NETWORK": "testnet",
            "JWT_SECRET_KEY": "test-secret-that-is-long-enough-for-production-1234",
        },
    )
    assert result.returncode != 0
    assert "JWT_SECRET_KEY" in result.stderr


def test_production_rejects_compose_default_secret(tmp_path):
    result = _import_config(
        tmp_path,
        {
            "ENVIRONMENT": "production",
            "IS_DEVELOPMENT_ENVIROMENT": "false",
            "STELLAR_NETWORK": "testnet",
            "JWT_SECRET_KEY": DEFAULT_SECRET,
        },
    )
    assert result.returncode != 0
    assert "JWT_SECRET_KEY" in result.stderr


def test_production_requires_development_flag_off(tmp_path):
    result = _import_config(
        tmp_path,
        {
            "ENVIRONMENT": "production",
            "IS_DEVELOPMENT_ENVIROMENT": "true",
            "STELLAR_NETWORK": "testnet",
            "JWT_SECRET_KEY": STRONG_SECRET,
        },
    )
    assert result.returncode != 0
    assert "IS_DEVELOPMENT_ENVIROMENT" in result.stderr


def test_production_accepts_a_strong_secret(tmp_path):
    result = _import_config(
        tmp_path,
        {
            "ENVIRONMENT": "production",
            "IS_DEVELOPMENT_ENVIROMENT": "false",
            "STELLAR_NETWORK": "testnet",
            "JWT_SECRET_KEY": STRONG_SECRET,
        },
    )
    assert result.returncode == 0, result.stderr


def test_development_keeps_its_existing_local_secret(tmp_path):
    result = _import_config(
        tmp_path,
        {
            "ENVIRONMENT": "development",
            "IS_DEVELOPMENT_ENVIROMENT": "true",
            "JWT_SECRET_KEY": DEFAULT_SECRET,
        },
    )
    assert result.returncode == 0, result.stderr


def test_compose_requires_the_secrets_without_defaults():
    text = COMPOSE.read_text()
    for marker in (
        "${JWT_SECRET_KEY:?",
        "${ADMIN_USER:?",
        "${ADMIN_PASSWORD:?",
        "${MYSQL_APP_PASSWORD:?",
        "${MYSQL_MIGRATE_PASSWORD:?",
        "${MYSQL_ROOT_PASSWORD:?",
        "${VAULT_DEV_TOKEN:?",
    ):
        assert marker in text
    assert "${JWT_SECRET_KEY:-" not in text
    assert "${ADMIN_PASSWORD:-" not in text
