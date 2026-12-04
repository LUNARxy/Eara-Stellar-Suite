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
            "ANTIVIRUS_REQUIRED": "true",
            "ANTIVIRUS_COMMAND": "clamdscan --no-summary --infected",
            "RATE_LIMIT_REDIS_URL": "redis://:secret@redis:6379/0",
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


def _production_env(**overrides):
    env = {
        "ENVIRONMENT": "production",
        "IS_DEVELOPMENT_ENVIROMENT": "false",
        "STELLAR_NETWORK": "testnet",
        "JWT_SECRET_KEY": STRONG_SECRET,
        # The shared throttling store is mandatory in production (D-02).
        "RATE_LIMIT_REDIS_URL": "redis://:secret@redis:6379/0",
    }
    env.update(overrides)
    return env


def test_production_requires_the_antivirus_flag(tmp_path):
    """D-04: an unscanned production stack must not start."""
    result = _import_config(
        tmp_path,
        _production_env(
            ANTIVIRUS_COMMAND="clamdscan --no-summary --infected --token=s3cr3t"
        ),
    )

    assert result.returncode != 0
    assert "ANTIVIRUS_REQUIRED" in result.stderr
    assert "s3cr3t" not in result.stderr, "the startup error must not echo the command"


def test_production_requires_an_antivirus_command(tmp_path):
    result = _import_config(
        tmp_path,
        _production_env(ANTIVIRUS_REQUIRED="true", ANTIVIRUS_COMMAND="   "),
    )

    assert result.returncode != 0
    assert "ANTIVIRUS_COMMAND" in result.stderr


def test_production_starts_with_a_configured_scanner(tmp_path):
    result = _import_config(
        tmp_path,
        _production_env(
            ANTIVIRUS_REQUIRED="true",
            ANTIVIRUS_COMMAND="clamdscan --no-summary --infected",
        ),
    )

    assert result.returncode == 0, result.stderr


def test_production_requires_a_shared_rate_limit_store(tmp_path):
    """D-02: a per-process budget is not a production limit."""
    result = _import_config(
        tmp_path,
        _production_env(
            RATE_LIMIT_REDIS_URL="",
            ANTIVIRUS_REQUIRED="true",
            ANTIVIRUS_COMMAND="clamdscan --no-summary --infected",
        ),
    )

    assert result.returncode != 0
    assert "RATE_LIMIT_REDIS_URL" in result.stderr


def test_production_rejects_the_in_process_fallback(tmp_path):
    result = _import_config(
        tmp_path,
        _production_env(
            RATE_LIMIT_REDIS_FALLBACK_IN_PROCESS="true",
            ANTIVIRUS_REQUIRED="true",
            ANTIVIRUS_COMMAND="clamdscan --no-summary --infected",
        ),
    )

    assert result.returncode != 0
    assert "RATE_LIMIT_REDIS_FALLBACK_IN_PROCESS" in result.stderr


def test_production_rejects_a_non_redis_store_url(tmp_path):
    result = _import_config(
        tmp_path,
        _production_env(
            RATE_LIMIT_REDIS_URL="http://redis:6379/0",
            ANTIVIRUS_REQUIRED="true",
            ANTIVIRUS_COMMAND="clamdscan --no-summary --infected",
        ),
    )

    assert result.returncode != 0
    assert "RATE_LIMIT_REDIS_URL" in result.stderr


def test_production_rejects_a_wildcard_forwarded_allow_ips(tmp_path):
    """H-2: `*` makes `X-Forwarded-For` client-controlled for every sender."""
    result = _import_config(
        tmp_path,
        _production_env(
            ANTIVIRUS_REQUIRED="true",
            ANTIVIRUS_COMMAND="clamdscan --no-summary --infected",
            FORWARDED_ALLOW_IPS="*",
        ),
    )

    assert result.returncode != 0
    assert "FORWARDED_ALLOW_IPS" in result.stderr


def test_production_rejects_a_wildcard_inside_a_list(tmp_path):
    result = _import_config(
        tmp_path,
        _production_env(
            ANTIVIRUS_REQUIRED="true",
            ANTIVIRUS_COMMAND="clamdscan --no-summary --infected",
            FORWARDED_ALLOW_IPS="10.0.0.0/8, *",
        ),
    )

    assert result.returncode != 0
    assert "FORWARDED_ALLOW_IPS" in result.stderr


def test_production_accepts_an_explicit_proxy_address(tmp_path):
    result = _import_config(
        tmp_path,
        _production_env(
            ANTIVIRUS_REQUIRED="true",
            ANTIVIRUS_COMMAND="clamdscan --no-summary --infected",
            FORWARDED_ALLOW_IPS="10.42.0.10,10.42.0.0/24",
        ),
    )

    assert result.returncode == 0, result.stderr


def test_test_environment_keeps_the_optional_hook(tmp_path):
    result = _import_config(
        tmp_path,
        {
            "ENVIRONMENT": "test",
            "IS_DEVELOPMENT_ENVIROMENT": "false",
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
