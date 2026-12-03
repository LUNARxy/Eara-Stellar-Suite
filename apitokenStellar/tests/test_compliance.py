"""KYC derives from the current wallet's compliance (OpenSpec 6.6)."""

import uuid
from datetime import datetime, timezone

import pytest
from stellar_sdk import Keypair

from api.v1.database import SessionLocal
from api.v1.models import models_user
from api.v1.services import compliance


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture
def seeded(migrated_database):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    wallet = Keypair.random().public_key
    user = models_user.User(
        email=f"comp-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        wallet_address=wallet,
    )
    session.add(user)
    session.flush()
    session.add(models_user.UserDataPhysicalPerson(user_id=user.id, country="ES"))
    session.commit()
    ids = {"user_id": user.id, "wallet": wallet}
    session.close()
    yield ids

    cleanup = SessionLocal()
    cleanup.query(models_user.UserDataPhysicalPerson).filter(
        models_user.UserDataPhysicalPerson.user_id == ids["user_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.User).filter(
        models_user.User.id == ids["user_id"]
    ).delete(synchronize_session=False)
    cleanup.commit()
    cleanup.close()


def _record(country="ES"):
    return {
        "status": "Verified",
        "level": 1,
        "expires_at": 2000000000,
        "country_code": country,
    }


def test_cached_kyc_does_not_override_chain(seeded, monkeypatch):
    monkeypatch.setattr(
        compliance, "check_compliance_with_country", lambda *a, **k: False
    )
    db = SessionLocal()
    user = db.get(models_user.User, seeded["user_id"])

    with pytest.raises(Exception) as exc:
        compliance.assert_wallet_compliance(
            db, user=user, expected_country="ES"
        )
    assert getattr(exc.value, "status_code", None) == 403
    db.refresh(user)
    assert user.kyc_valid == 3
    db.close()


def test_registry_failure_denies(seeded, monkeypatch):
    def down(*_args, **_kwargs):
        raise RuntimeError("rpc down")

    monkeypatch.setattr(compliance, "check_compliance_with_country", down)
    db = SessionLocal()
    user = db.get(models_user.User, seeded["user_id"])

    with pytest.raises(Exception) as exc:
        compliance.assert_wallet_compliance(
            db, user=user, expected_country="ES"
        )
    assert getattr(exc.value, "status_code", None) == 503
    db.refresh(user)
    assert user.kyc_valid == 1
    db.close()


def test_country_mismatch_denied(seeded, monkeypatch):
    monkeypatch.setattr(
        compliance, "check_compliance_with_country", lambda *a, **k: True
    )
    monkeypatch.setattr(
        compliance, "get_compliance_record", lambda *a, **k: _record("PT")
    )
    db = SessionLocal()
    user = db.get(models_user.User, seeded["user_id"])

    with pytest.raises(Exception) as exc:
        compliance.assert_wallet_compliance(
            db, user=user, expected_country="ES"
        )
    assert getattr(exc.value, "status_code", None) == 403
    db.refresh(user)
    assert user.kyc_valid == 3
    db.close()


def test_approval_uses_country_aware_check(seeded, monkeypatch):
    calls = []

    def aware(wallet, registry, level):
        calls.append((wallet, registry, level))
        return True

    monkeypatch.setattr(compliance, "check_compliance_with_country", aware)
    monkeypatch.setattr(
        compliance, "get_compliance_record", lambda *a, **k: _record("ES")
    )
    db = SessionLocal()
    user = db.get(models_user.User, seeded["user_id"])

    compliance.assert_wallet_compliance(db, user=user, expected_country="ES")

    assert calls and calls[0][0] == seeded["wallet"]
    db.refresh(user)
    assert user.kyc_valid == 1
    db.close()


def test_record_read_failure_denies(seeded, monkeypatch):
    monkeypatch.setattr(
        compliance, "check_compliance_with_country", lambda *a, **k: True
    )

    def down(*_args, **_kwargs):
        raise RuntimeError("rpc down")

    monkeypatch.setattr(compliance, "get_compliance_record", down)
    db = SessionLocal()
    user = db.get(models_user.User, seeded["user_id"])

    with pytest.raises(Exception) as exc:
        compliance.assert_wallet_compliance(
            db, user=user, expected_country="ES"
        )
    assert getattr(exc.value, "status_code", None) == 503
    db.close()


def test_stale_wallet_is_not_used(seeded, monkeypatch):
    monkeypatch.setattr(
        compliance, "check_compliance_with_country", lambda *a, **k: True
    )
    db = SessionLocal()
    user = db.get(models_user.User, seeded["user_id"])

    with pytest.raises(Exception) as exc:
        compliance.assert_wallet_compliance(
            db,
            user=user,
            wallet_address=Keypair.random().public_key,
            expected_country="ES",
        )
    assert getattr(exc.value, "status_code", None) == 403
    db.close()
