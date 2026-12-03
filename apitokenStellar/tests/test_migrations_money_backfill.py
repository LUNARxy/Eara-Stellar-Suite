"""Real Alembic backfill test: legacy floats become integer minor units.

Runs the migrations on a throwaway SQLite database, stops at the revision
before the money migration, inserts legacy rows, then upgrades to head.
"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC = Path(sys.executable).parent / "alembic"
PRE_MONEY_REVISION = "c4d8e2f1a9b7"


def _run_alembic(database: Path, target: str) -> None:
    env = {
        **os.environ,
        "SQLALCHEMY_DATABASE_URL": f"sqlite:///{database}?check_same_thread=false",
        "JWT_SECRET_KEY": "migration-test-secret-not-for-production",
        "IS_DEVELOPMENT_ENVIROMENT": "true",
        "STELLAR_NETWORK_PASSPHRASE": "Test SDF Network ; September 2015",
    }
    result = subprocess.run(
        [str(ALEMBIC), "upgrade", target],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr


def test_legacy_float_backfill(tmp_path):
    database = tmp_path / "backfill.db"
    _run_alembic(database, PRE_MONEY_REVISION)

    connection = sqlite3.connect(database)
    connection.executescript(
        """
        INSERT INTO users_invest
            (user_id, invest_id, num_tokens, price_token, value, fees, type,
             buy_subtype, phase, date_created, date_modified)
        VALUES
            (1, 1, 10, 6.5, 65.0, 0.5, 2, 1, NULL, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
            (1, 1, 10, 1000000.0, 10000000.0, 0.0, 2, 3, NULL, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
            (1, NULL, 0, 0.0, 100.0, 0.0, 30, NULL, NULL, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
            (1, NULL, 0, 0.0, 20.0, 0.0, 31, NULL, NULL, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
            (1, NULL, 0, 0.0, 5.0, 0.0, 33, NULL, NULL, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
            (1, 1, 10, 6.5, 65.0, 0.0, 2, 1, 'p1', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP);

        INSERT INTO invest_mint_phases
            (invest_id, phase, is_private, create_active, max_tokens, pay_with_eth,
             price_eth_wey, price_fiat, symbol_fiat, num_tokens_min_to_buy,
             date_start, date_end, date_created, fee_percent,
             is_email_on_funding_back, is_email_on_funding, is_email_in_course)
        VALUES
            (1, 'p1', 0, 1, 100, 0, '0', 6.5, 'EUR', 1,
             CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 0.0, 0, 0, 0);

        INSERT INTO invest_profit (invest_id, profit, date_profit)
        VALUES (1, 300.0, CURRENT_TIMESTAMP);

        INSERT INTO invest_order
            (id, user_id, invest_id, kind, status, amount, unit_price,
             total_payment, payment_token, treasury_address, network, phase,
             date_created, date_modified)
        VALUES
            ('00000000-0000-0000-0000-000000000001', 1, 1, 'fiat',
             'pending_payment', 5, 100, 500, 'native', 'GTREASURY', 'testnet',
             'p1', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP);
        """
    )
    connection.commit()
    connection.close()

    _run_alembic(database, "head")

    connection = sqlite3.connect(database)
    rows = connection.execute(
        "SELECT currency, price_token, value, fees FROM users_invest ORDER BY id"
    ).fetchall()
    assert rows[0] == ("EUR", 650, 6500, 50)
    assert rows[1] == ("XLM", 1000000, 10000000, 0)

    balance = connection.execute(
        "SELECT balance FROM wallet_balance WHERE user_id = 1"
    ).fetchone()[0]
    assert balance == 7500

    price = connection.execute(
        "SELECT price_fiat FROM invest_mint_phases WHERE invest_id = 1"
    ).fetchone()[0]
    assert price == 650

    available = connection.execute(
        "SELECT available FROM invest_phase_quota "
        "WHERE invest_id = 1 AND phase = 'p1'"
    ).fetchone()[0]
    assert available == 85

    profit = connection.execute(
        "SELECT profit FROM invest_profit WHERE invest_id = 1"
    ).fetchone()[0]
    assert profit == 30000
    connection.close()
