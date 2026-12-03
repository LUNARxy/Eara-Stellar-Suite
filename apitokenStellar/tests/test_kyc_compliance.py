"""KYC approval writes compliance as the platform issuer (OpenSpec 6.1/6.2)."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from stellar_sdk import Keypair

from api.v1 import roles
from api.v1.base.base_login import _create_access_token
from api.v1.database import SessionLocal
from api.v1.models import models_user
from api.v1.services import compliance


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _admin_headers(admin_id):
    token = _create_access_token(
        {"id": str(admin_id), "role": roles.ROLE_ADMIN, "username": "admin"},
        timedelta(minutes=10),
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def seeded(migrated_database):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    wallet = Keypair.random().public_key
    user = models_user.User(
        email=f"kyc-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=0,
        wallet_address=wallet,
    )
    admin = models_user.UserAdmin(
        user=f"admin-{suffix}", hashed_password="not-a-real-hash", date_created=_now()
    )
    session.add_all([user, admin])
    session.flush()
    session.add(
        models_user.UserDataPhysicalPerson(user_id=user.id, country="ES")
    )
    session.commit()
    ids = {"user_id": user.id, "admin_id": admin.id, "wallet": wallet}
    session.close()
    yield ids

    cleanup = SessionLocal()
    cleanup.query(models_user.UserDataPhysicalPerson).filter(
        models_user.UserDataPhysicalPerson.user_id == ids["user_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.User).filter(
        models_user.User.id == ids["user_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.UserAdmin).filter(
        models_user.UserAdmin.id == ids["admin_id"]
    ).delete(synchronize_session=False)
    cleanup.commit()
    cleanup.close()


@pytest.fixture
def chain(seeded, monkeypatch):
    platform = Keypair.random()
    state = {"trusted": {platform.public_key}, "set": []}

    class _Vault:
        def get_platform_compliance_admin(self):
            return platform.secret

    monkeypatch.setattr(compliance, "get_vault_client", lambda: _Vault())
    monkeypatch.setattr(
        compliance,
        "is_trusted_issuer",
        lambda wallet, _contract: wallet in state["trusted"],
    )
    monkeypatch.setattr(
        compliance,
        "set_compliance",
        lambda **kwargs: state["set"].append(kwargs),
    )
    return {"platform": platform, **state}


def test_kyc_approval_writes_platform_attributed_record(
    seeded, chain, client
):
    response = client.put(
        f"/v1/private/users/update_kyc_status/{seeded['user_id']}",
        data={"type_validate": 1},
        headers=_admin_headers(seeded["admin_id"]),
    )
    assert response.status_code == 200, response.text

    session = SessionLocal()
    assert session.get(models_user.User, seeded["user_id"]).kyc_valid == 1
    session.close()

    assert len(chain["set"]) == 1
    call = chain["set"][0]
    issuer_public = Keypair.from_secret(call["issuer_secret_key"]).public_key
    assert issuer_public == chain["platform"].public_key
    assert issuer_public != seeded["wallet"]
    assert call["user_public_key"] == seeded["wallet"]
    assert call["status"] == "Verified"
    assert call["country_code"] == "ES"
    assert call["expires_at"] > int(datetime.now().timestamp())

    # 6.1: approval never grants issuer authority to the investor wallet.
    assert seeded["wallet"] not in chain["trusted"]


def test_kyc_approval_fails_closed_when_platform_issuer_is_untrusted(
    seeded, chain, client, monkeypatch
):
    monkeypatch.setattr(compliance, "is_trusted_issuer", lambda _wallet, _contract: False)

    response = client.put(
        f"/v1/private/users/update_kyc_status/{seeded['user_id']}",
        data={"type_validate": 1},
        headers=_admin_headers(seeded["admin_id"]),
    )
    assert response.status_code == 409
    assert "issuer governance" in response.text

    # No self-grant and no certificate write happened.
    assert chain["set"] == []
    session = SessionLocal()
    assert session.get(models_user.User, seeded["user_id"]).kyc_valid == 0
    session.close()


def test_kyc_approval_fails_closed_when_registry_read_fails(
    seeded, chain, client, monkeypatch
):
    def failing(_wallet, _contract):
        raise RuntimeError("rpc down")

    monkeypatch.setattr(compliance, "is_trusted_issuer", failing)

    response = client.put(
        f"/v1/private/users/update_kyc_status/{seeded['user_id']}",
        data={"type_validate": 1},
        headers=_admin_headers(seeded["admin_id"]),
    )
    assert response.status_code == 503
    assert chain["set"] == []


def test_kyc_approval_without_country_is_refused(seeded, chain, client):
    session = SessionLocal()
    session.query(models_user.UserDataPhysicalPerson).filter(
        models_user.UserDataPhysicalPerson.user_id == seeded["user_id"]
    ).delete(synchronize_session=False)
    session.commit()
    session.close()

    response = client.put(
        f"/v1/private/users/update_kyc_status/{seeded['user_id']}",
        data={"type_validate": 1},
        headers=_admin_headers(seeded["admin_id"]),
    )
    assert response.status_code == 409
    assert chain["set"] == []

    session = SessionLocal()
    assert session.get(models_user.User, seeded["user_id"]).kyc_valid == 0
    session.close()


def test_registry_failure_aborts_approval(seeded, chain, client, monkeypatch):
    def failing(**_kwargs):
        raise RuntimeError("registry down")

    monkeypatch.setattr(compliance, "set_compliance", failing)

    response = client.put(
        f"/v1/private/users/update_kyc_status/{seeded['user_id']}",
        data={"type_validate": 1},
        headers=_admin_headers(seeded["admin_id"]),
    )
    assert response.status_code == 503

    session = SessionLocal()
    assert session.get(models_user.User, seeded["user_id"]).kyc_valid == 0
    session.close()
