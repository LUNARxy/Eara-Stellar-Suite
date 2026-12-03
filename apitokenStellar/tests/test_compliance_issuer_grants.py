"""Investor issuer-grant cleanup tests (OpenSpec 6.3)."""

import uuid

import pytest
from stellar_sdk import Keypair

from api.v1.database import SessionLocal
from api.v1.models import models_user
from api.v1.services import compliance_maintenance as maintenance


def _record(level=1, expires=2000000000, country="ES"):
    return {
        "status": "Verified",
        "level": level,
        "expires_at": expires,
        "country_code": country,
    }


@pytest.fixture
def seeded(migrated_database):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    wallets = [Keypair.random().public_key for _ in range(2)]
    users = [
        models_user.User(
            email=f"issuer-{suffix}-{i}@example.com",
            hashed_password="not-a-real-hash",
            is_active=True,
            is_promoter=False,
            kyc_valid=1,
            wallet_address=wallets[i],
        )
        for i in range(2)
    ]
    session.add_all(users)
    session.commit()
    ids = {"user_ids": [u.id for u in users], "wallets": wallets}
    session.close()
    yield ids

    cleanup = SessionLocal()
    cleanup.query(models_user.User).filter(
        models_user.User.id.in_(ids["user_ids"])
    ).delete(synchronize_session=False)
    cleanup.commit()
    cleanup.close()


@pytest.fixture
def registry(seeded, monkeypatch):
    platform = Keypair.random()
    other = Keypair.random().public_key
    trusted = {platform.public_key, seeded["wallets"][0], seeded["wallets"][1], other}
    records = {
        seeded["wallets"][0]: _record(level=2, country="ES"),
        seeded["wallets"][1]: _record(level=1, country="PT"),
    }
    calls = {"remove": [], "set": []}

    class _Vault:
        def get_platform_compliance_admin(self):
            return platform.secret

    monkeypatch.setattr(maintenance, "get_vault_client", lambda: _Vault())
    monkeypatch.setattr(
        maintenance,
        "get_trusted_issuers",
        lambda caller, contract: sorted(trusted),
    )

    def fake_remove(secret, contract, issuer):
        trusted.remove(issuer)
        calls["remove"].append(issuer)

    monkeypatch.setattr(maintenance, "remove_trusted_issuer", fake_remove)
    monkeypatch.setattr(
        maintenance,
        "get_compliance_record",
        lambda caller, contract, wallet: records.get(wallet),
    )
    monkeypatch.setattr(
        maintenance, "set_compliance", lambda **kwargs: calls["set"].append(kwargs)
    )
    return {
        "platform": platform,
        "other": other,
        "trusted": trusted,
        "records": records,
        "calls": calls,
    }


def test_dry_run_plans_without_writing(seeded, registry):
    db = SessionLocal()
    before = set(registry["trusted"])
    result = maintenance.run(db, dry_run=True)
    db.close()

    assert result["dry_run"] is True
    assert result["investor_issuers"] == 2
    assert {action["wallet"] for action in result["actions"]} == set(
        seeded["wallets"]
    )
    assert registry["trusted"] == before
    assert registry["calls"] == {"remove": [], "set": []}


def test_run_revokes_and_reissues_idempotently(seeded, registry):
    db = SessionLocal()
    first = maintenance.run(db, dry_run=False)
    assert first["investor_issuers"] == 2
    assert all(action["revoked"] for action in first["actions"])

    # Only the platform issuer and the non-investor address remain.
    assert registry["trusted"] == {
        registry["platform"].public_key,
        registry["other"],
    }
    assert set(registry["calls"]["remove"]) == set(seeded["wallets"])
    assert len(registry["calls"]["set"]) == 2
    for call in registry["calls"]["set"]:
        assert call["issuer_secret_key"] == registry["platform"].secret
        assert call["status"] == "Verified"
        assert call["country_code"] in ("ES", "PT")

    second = maintenance.run(db, dry_run=False)
    db.close()

    assert second["investor_issuers"] == 0
    assert len(registry["calls"]["remove"]) == 2
    assert len(registry["calls"]["set"]) == 2


def test_unreadable_registry_fails_closed(seeded, registry, monkeypatch):
    def failing(_caller, _contract):
        raise RuntimeError("rpc down")

    monkeypatch.setattr(maintenance, "get_trusted_issuers", failing)
    db = SessionLocal()
    with pytest.raises(RuntimeError):
        maintenance.run(db, dry_run=True)
    db.close()


def test_cli_dry_run_exit_code(seeded, monkeypatch):
    from process import compliance_issuer_grants as cli

    monkeypatch.setattr(
        cli,
        "run",
        lambda db, dry_run: {
            "dry_run": dry_run,
            "investor_issuers": 0,
            "actions": [],
        },
    )
    assert cli.main(["--dry-run"]) == 0
