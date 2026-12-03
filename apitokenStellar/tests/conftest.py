"""Pytest fixtures for the backend.

`config.py` reads its settings at import time, so the test environment has to be
in place before anything imports `main`. These assignments therefore live at
module scope: pytest imports `conftest.py` before the test modules.

The default `.env` points at MySQL, but the suite runs on a throwaway SQLite
file so it needs no database server. `check_same_thread=false` is required
because TestClient executes the app in a worker thread.
"""

import atexit
import os
import shutil
import tempfile
from pathlib import Path

_TEST_DIR = Path(tempfile.mkdtemp(prefix="eara-backend-tests-"))

os.environ["SQLALCHEMY_DATABASE_URL"] = (
    f"sqlite:///{_TEST_DIR / 'test.db'}?check_same_thread=false"
)
os.environ["JWT_SECRET_KEY"] = "test-only-jwt-secret-not-for-production"
os.environ.setdefault("IS_DEVELOPMENT_ENVIROMENT", "true")
# The suite exercises testnet addresses and testnet-derived SAC ids. Fixing the
# selector here keeps the quote/signing tests independent of a developer's .env.
os.environ.setdefault("STELLAR_NETWORK", "testnet")

import pytest  # noqa: E402  (import after the environment is configured)

atexit.register(shutil.rmtree, _TEST_DIR, True)


@pytest.fixture(scope="session")
def migrated_database():
    """Build the schema the same way production does: with migrations.

    `main` refuses to start on a stale revision, and the test database starts
    empty, so the suite has to migrate before importing the app.
    """
    from alembic import command
    from alembic.config import Config

    project_root = Path(__file__).resolve().parents[1]
    alembic_config = Config(str(project_root / "alembic.ini"))
    alembic_config.set_main_option("script_location", str(project_root / "alembic"))
    command.upgrade(alembic_config, "head")
    yield


@pytest.fixture(scope="session")
def app(migrated_database):
    import main

    return main.app


@pytest.fixture(scope="session")
def client(app):
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """Start every test from an empty throttle state.

    The limiter is in-process by design (task 8.5), so counters otherwise leak
    between tests and a suite-wide run would trip the per-IP budget.
    """
    from api.v1.services import rate_limit

    rate_limit.reset_all()
    yield
    rate_limit.reset_all()


@pytest.fixture(autouse=True)
def _isolated_document_root(tmp_path, monkeypatch):
    """Keep payment proofs and supporting documents out of the checkout.

    The KYC suite already points `KYC_STORAGE_ROOT` at a tmp dir; this does the
    same for the document store so a test that uploads a proof never writes to
    `apitokenStellar/private/documents`.
    """
    import config

    monkeypatch.setattr(
        config.settings, "DOCUMENT_STORAGE_ROOT", str(tmp_path / "documents")
    )
    yield
