"""One-time, externally supplied admin bootstrap (OpenSpec 7.2)."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api.v1.models import models_user
from docker import seed_admin


@pytest.fixture
def isolated_session(monkeypatch):
    engine = create_engine("sqlite://")
    models_user.UserAdmin.__table__.create(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(seed_admin, "SessionLocal", Session)
    return Session


def _count(Session):
    session = Session()
    try:
        return session.query(models_user.UserAdmin).count()
    finally:
        session.close()


def test_missing_credentials_create_no_account(isolated_session, monkeypatch):
    monkeypatch.delenv("ADMIN_USER", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    assert seed_admin.main() == 2
    assert _count(isolated_session) == 0


def test_default_or_weak_password_is_refused(isolated_session, monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "admin")
    assert seed_admin.main() == 3
    assert _count(isolated_session) == 0


def test_bootstrap_is_one_time_with_strong_credentials(isolated_session, monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "ops-admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "S3cure-Bootstrap-Passphrase")
    assert seed_admin.main() == 0
    assert _count(isolated_session) == 1

    monkeypatch.setenv("ADMIN_USER", "second-admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "Another-S3cure-Passphrase")
    assert seed_admin.main() == 0
    assert _count(isolated_session) == 1
