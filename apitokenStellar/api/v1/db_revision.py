"""Fail fast when the database schema is not at the packaged Alembic head.

Schema changes are owned by migrations (`alembic upgrade head`, run by the
compose `api-migrate` job). The API must not start against an old or missing
revision: it would serve queries for columns that do not exist yet, or, worse,
run with constraints it assumes are in place.
"""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from api.v1.database import engine

# api/v1/db_revision.py -> apitokenStellar/
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _alembic_config() -> Config:
    # Same file the CLI uses, but resolved absolutely so the check does not
    # depend on the process working directory.
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    return config


def expected_revision() -> str | None:
    """Revision packaged in this code checkout (the migration head)."""
    return ScriptDirectory.from_config(_alembic_config()).get_current_head()


def applied_revision() -> str | None:
    """Revision recorded in the database, or None when it was never migrated."""
    with engine.connect() as connection:
        if not inspect(connection).has_table("alembic_version"):
            return None
        return connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one_or_none()


def assert_database_is_current() -> None:
    expected = expected_revision()
    applied = applied_revision()
    if applied != expected:
        raise RuntimeError(
            "Database schema is not at the expected Alembic revision: "
            f"applied={applied!r}, expected={expected!r}. "
            "Run `alembic upgrade head` (the compose `api-migrate` job does "
            "this) before starting the API."
        )
