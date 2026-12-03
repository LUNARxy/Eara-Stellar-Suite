"""Deployment single-flight, signer reuse, reconciliation and read-only state.

Maps to OpenSpec tasks 10.1-10.4 and to rows DS-07..DS-10 and ICR-01..ICR-05 of
`docs/security-test-matrix.md`. Vault, the chain probe and the deployment
transaction are faked; the database state is real.
"""

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from api.v1 import const, roles
from api.v1.base.base_login import _create_access_token, _get_password_hash
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_user
from api.v1.services import deployment
from blockchain.stellar.stellar_deploy import DeploymentResult
from stellar_sdk import Keypair

PASSWORD = "S3cure-Passphrase-For-Tests"
ADMINS = [
    "GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF",
    "GBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB",
    "GCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC",
]
CONTRACT = "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"
CONTRACT_TWO = "CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA"
WASM_HASH = "a" * 64
OTHER_HASH = "b" * 64
DEPLOY_SOURCE = Keypair.random().public_key


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class _Vault:
    """In-memory stand-in with the compare-and-swap contract of the real one."""

    def __init__(self):
        self.signers = {}
        self.signers_created = 0
        self.signers_returned = 0

    def ensure_invest_signer(self, invest_id, factory):
        self.signers_returned += 1
        if invest_id in self.signers:
            return self.signers[invest_id], False
        secret = factory()
        self.signers[invest_id] = secret
        self.signers_created += 1
        return secret, True


class _World:
    def __init__(self):
        self.invest_ids = []
        self.admin_ids = []

    def invest(self, **overrides):
        session = SessionLocal()
        try:
            row = models_invest.Invest(
                slug=f"deploy-{uuid.uuid4().hex}",
                is_draft=False,
                is_completed=False,
                is_paused=False,
                category_id=2,
                name="Deployment Test",
                title="Deployment Test",
                summary="summary",
                description="description",
                file="file.png",
                file_top="file_top.png",
                risk=1,
                is_important=False,
                date_created=_now(),
                **overrides,
            )
            session.add(row)
            session.commit()
            self.invest_ids.append(row.id)
            return {"id": row.id}
        finally:
            session.close()

    def admin(self):
        session = SessionLocal()
        try:
            row = models_user.UserAdmin(
                user=f"deploy-admin-{uuid.uuid4().hex}",
                hashed_password=_get_password_hash(PASSWORD),
                role=roles.ROLE_SUPERADMIN,
                date_created=_now(),
            )
            session.add(row)
            session.commit()
            self.admin_ids.append(row.id)
            return {"id": row.id, "user": row.user}
        finally:
            session.close()

    def cleanup(self):
        session = SessionLocal()
        try:
            if self.invest_ids:
                session.query(models_invest.Invest).filter(
                    models_invest.Invest.id.in_(self.invest_ids)
                ).delete(synchronize_session=False)
            if self.admin_ids:
                session.query(models_user.UserAdmin).filter(
                    models_user.UserAdmin.id.in_(self.admin_ids)
                ).delete(synchronize_session=False)
            session.commit()
        finally:
            session.close()


@pytest.fixture
def world(migrated_database):
    w = _World()
    try:
        yield w
    finally:
        w.cleanup()


@pytest.fixture
def vault(monkeypatch):
    fake = _Vault()
    monkeypatch.setattr(deployment, "get_vault_client", lambda: fake)
    # The contract id is derived locally from the deploy account; faking the
    # account keeps the test offline without touching the derivation.
    monkeypatch.setattr(deployment, "deploy_source_address", lambda: DEPLOY_SOURCE)
    return fake


@pytest.fixture
def no_contract_on_chain(monkeypatch):
    monkeypatch.setattr(deployment, "read_contract_wasm_hash", lambda contract_id: None)


def _login(client, username):
    client.cookies.clear()
    response = client.post(
        "/v1/public/login/access_token",
        data={"username": username, "password": PASSWORD, "scope": "admin"},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _deploy(client, invest_id, token, symbol="LUN", key=None):
    headers = {"Authorization": f"Bearer {token}"}
    if key:
        headers["Idempotency-Key"] = key
    return client.post(
        f"/v1/private/invest/phases_mint/deploy_contract/{invest_id}",
        data={
            "admins": json.dumps(ADMINS),
            "threshold": 2,
            "name": "Lunar Test",
            "symbol": symbol,
        },
        headers=headers,
    )


def _read(invest_id):
    session = SessionLocal()
    try:
        return (
            session.query(models_invest.Invest)
            .filter(models_invest.Invest.id == invest_id)
            .one()
        )
    finally:
        session.close()


# ---------------------------------------------------------------------------
# 10.1 - conditional claim
# ---------------------------------------------------------------------------


def test_concurrent_deploys_claim_once(world):
    """DS-07: two racing claims produce one winner; only it deploys."""
    invest = world.invest()
    key = deployment.deployment_idempotency_key(
        invest["id"], ADMINS, 2, "Lunar Test", "LUN"
    )

    def attempt():
        session = SessionLocal()
        try:
            return deployment.claim_deployment(session, invest["id"], key).claimed
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: attempt(), range(2)))

    assert sorted(results) == [False, True]

    row = _read(invest["id"])
    assert row.deploy_state == const.DEPLOY_STATUS_DEPLOYING
    assert row.deploy_idempotency_key == key
    assert row.contract_address is None


def test_second_request_observes_in_progress(client, world, vault, no_contract_on_chain):
    """A request that loses the claim sees the in-progress state, not a second deploy."""
    invest = world.invest(
        deploy_state=const.DEPLOY_STATUS_DEPLOYING,
        deploy_claimed_at=_now(),
        deploy_idempotency_key="f" * 64,
    )
    admin = world.admin()
    token = _login(client, admin["user"])

    response = _deploy(client, invest["id"], token)
    assert response.status_code == 409, response.text
    assert "progress" in response.text.lower()

    row = _read(invest["id"])
    assert row.deploy_state == const.DEPLOY_STATUS_DEPLOYING
    assert row.contract_address is None
    assert vault.signers_created == 0


# ---------------------------------------------------------------------------
# 10.2 - signer generated once, reused on retry
# ---------------------------------------------------------------------------


def test_retry_reuses_stored_signer(client, world, vault, no_contract_on_chain, monkeypatch):
    """DS-08: the failed attempt's signer is reused; no second key is created."""
    invest = world.invest()
    admin = world.admin()
    token = _login(client, admin["user"])

    def failing_deploy(**_):
        raise RuntimeError("upload failed")

    monkeypatch.setattr(deployment, "deploy_lunarxy_contract", failing_deploy)
    first = _deploy(client, invest["id"], token)
    assert first.status_code == 503, first.text
    assert vault.signers_created == 1

    row = _read(invest["id"])
    assert row.deploy_state == const.DEPLOY_STATUS_FAILED
    assert row.deploy_failed_reason
    assert row.contract_address is None
    first_signer = row.signer_public_key_hex
    assert first_signer

    monkeypatch.setattr(
        deployment,
        "deploy_lunarxy_contract",
        lambda **_: DeploymentResult(contract_id=CONTRACT, wasm_hash=WASM_HASH),
    )
    second = _deploy(client, invest["id"], token)
    assert second.status_code == 200, second.text

    assert vault.signers_created == 1
    assert second.json()["signer_public_key_hex"] == first_signer
    assert _read(invest["id"]).deploy_state == const.DEPLOY_STATUS_DEPLOYED


# ---------------------------------------------------------------------------
# 10.3 - idempotent recording and reconciliation
# ---------------------------------------------------------------------------


def test_derive_contract_id_is_deterministic():
    """The recorded/pre-computed id must match a retry's target exactly."""
    from blockchain.stellar.stellar_deploy import derive_contract_id

    salt = deployment.deployment_salt("k" * 64)
    first = derive_contract_id(DEPLOY_SOURCE, salt)
    assert first == derive_contract_id(DEPLOY_SOURCE, salt)
    assert first.startswith("C") and len(first) == 56
    assert first != derive_contract_id(DEPLOY_SOURCE, deployment.deployment_salt("j" * 64))


def test_wasm_hash_parser_reads_contract_instance():
    from types import SimpleNamespace as NS

    from blockchain.stellar.stellar_deploy import wasm_hash_from_instance_entry
    from stellar_sdk import xdr

    wasm = bytes(range(32))
    entry = NS(
        xdr=NS(
            data=NS(
                type=xdr.LedgerEntryType.CONTRACT_DATA,
                contract_data=NS(
                    val=NS(
                        type=xdr.SCValType.SCV_CONTRACT_INSTANCE,
                        instance=NS(
                            executable=NS(
                                type=xdr.ContractExecutableType.CONTRACT_EXECUTABLE_WASM,
                                wasm_hash=NS(hash=wasm),
                            )
                        ),
                    )
                ),
            )
        )
    )
    assert wasm_hash_from_instance_entry(entry) == wasm.hex()
    assert wasm_hash_from_instance_entry(NS(xdr=NS(data=NS(type="other")))) is None


def test_contract_id_recorded_once(client, world, vault, no_contract_on_chain, monkeypatch):
    """ICR-04: the same request replays the recorded id; a different one is refused."""
    invest = world.invest()
    admin = world.admin()
    token = _login(client, admin["user"])

    calls = []

    def deploy(**_):
        calls.append(1)
        return DeploymentResult(contract_id=CONTRACT, wasm_hash=WASM_HASH)

    monkeypatch.setattr(deployment, "deploy_lunarxy_contract", deploy)

    first = _deploy(client, invest["id"], token)
    assert first.status_code == 200, first.text
    assert first.json()["contract_address"] == CONTRACT
    assert first.json()["wasm_hash"] == WASM_HASH

    replay = _deploy(client, invest["id"], token)
    assert replay.status_code == 200, replay.text
    assert replay.json()["contract_address"] == CONTRACT
    assert len(calls) == 1

    changed = _deploy(client, invest["id"], token, symbol="OTHER")
    assert changed.status_code == 409, changed.text

    row = _read(invest["id"])
    assert row.contract_address == CONTRACT
    assert row.wasm_hash == WASM_HASH
    assert len(calls) == 1


def test_reconcile_orphaned_deployment(world, monkeypatch):
    """DS-09: a contract that exists on-chain is adopted, never redeployed."""
    invest = world.invest(
        deploy_state=const.DEPLOY_STATUS_DEPLOYING,
        contract_address=CONTRACT,
        deploy_claimed_at=_now(),
        deploy_idempotency_key="f" * 64,
    )

    def must_not_deploy(**_):
        raise AssertionError("reconciliation must not deploy")

    monkeypatch.setattr(deployment, "deploy_lunarxy_contract", must_not_deploy)

    session = SessionLocal()
    try:
        reports = deployment.reconcile_deployments(
            session, probe=lambda contract_id: WASM_HASH
        )
    finally:
        session.close()

    assert [r["status"] for r in reports if r["invest_id"] == invest["id"]] == [
        deployment.STATUS_RECONCILED
    ]
    row = _read(invest["id"])
    assert row.deploy_state == const.DEPLOY_STATUS_DEPLOYED
    assert row.contract_address == CONTRACT
    assert row.wasm_hash == WASM_HASH
    assert row.deployed_at is not None


def test_reconcile_reports_wasm_mismatch(world):
    """ICR-05: a recorded hash that differs from the chain is reported, not served."""
    invest = world.invest(
        deploy_state=const.DEPLOY_STATUS_DEPLOYED,
        contract_address=CONTRACT,
        wasm_hash=WASM_HASH,
        deployed_at=_now(),
    )

    session = SessionLocal()
    try:
        reports = deployment.reconcile_deployments(
            session, probe=lambda contract_id: OTHER_HASH
        )
    finally:
        session.close()

    assert [r["status"] for r in reports if r["invest_id"] == invest["id"]] == [
        deployment.STATUS_MISMATCH
    ]
    row = _read(invest["id"])
    assert row.deploy_state == const.DEPLOY_STATUS_FAILED
    assert "mismatch" in (row.deploy_failed_reason or "").lower()
    # The recorded evidence is kept; it is the served state that stops claiming
    # the address is valid.
    assert row.contract_address == CONTRACT
    assert row.wasm_hash == WASM_HASH


def test_reconcile_leaves_state_when_chain_is_unreadable(world, monkeypatch):
    invest = world.invest(
        deploy_state=const.DEPLOY_STATUS_DEPLOYING,
        contract_address=CONTRACT,
        deploy_claimed_at=_now(),
    )

    def unreachable(contract_id):
        raise deployment.ContractProbeError(contract_id)

    session = SessionLocal()
    try:
        reports = deployment.reconcile_deployments(session, probe=unreachable)
    finally:
        session.close()

    assert [r["status"] for r in reports if r["invest_id"] == invest["id"]] == [
        deployment.STATUS_UNAVAILABLE
    ]
    assert _read(invest["id"]).deploy_state == const.DEPLOY_STATUS_DEPLOYING


def test_reconcile_fails_stale_claim_without_contract(world):
    invest = world.invest(
        deploy_state=const.DEPLOY_STATUS_DEPLOYING,
        deploy_claimed_at=_now() - timedelta(hours=1),
    )

    session = SessionLocal()
    try:
        reports = deployment.reconcile_deployments(session, probe=lambda _: None)
    finally:
        session.close()

    assert [r["status"] for r in reports if r["invest_id"] == invest["id"]] == [
        deployment.STATUS_INTERRUPTED
    ]
    row = _read(invest["id"])
    assert row.deploy_state == const.DEPLOY_STATUS_FAILED
    assert row.contract_address is None


# ---------------------------------------------------------------------------
# 10.4 - console reads the recorded state
# ---------------------------------------------------------------------------


def test_client_cannot_set_deploy_state(client, world):
    """DS-10 / ICR-02: the legacy status route is gone and the row is unchanged."""
    invest = world.invest(deploy_state=const.DEPLOY_STATUS_PENDING)
    admin = world.admin()
    token = _login(client, admin["user"])

    response = client.put(
        f"/v1/private/invest/phases_mint/mark_deploy/{invest['id']}",
        data={"status_invest": 2, "deploy_state": const.DEPLOY_STATUS_DEPLOYED},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code in (404, 405), response.text
    assert _read(invest["id"]).deploy_state == const.DEPLOY_STATUS_PENDING


def test_invest_payload_reports_recorded_deploy_state(client, world):
    """ICR-01: during deployment the payload shows the state and the known address."""
    invest = world.invest(
        deploy_state=const.DEPLOY_STATUS_DEPLOYING,
        contract_address=CONTRACT,
        deploy_claimed_at=_now(),
    )
    admin = world.admin()
    token = _login(client, admin["user"])

    response = client.get(
        f"/v1/private/invest/by_id/{invest['id']}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["deploy_state"] == const.DEPLOY_STATUS_DEPLOYING
    assert payload["contract_address"] == CONTRACT


def test_failed_deployment_served_as_failed(client, world):
    """ICR-03: `failed` is served as failed and presents no usable address."""
    invest = world.invest(
        deploy_state=const.DEPLOY_STATUS_FAILED,
        contract_address=None,
        deploy_failed_reason="deployment failed: upload failed",
    )
    admin = world.admin()
    token = _login(client, admin["user"])

    response = client.get(
        f"/v1/private/invest/by_id/{invest['id']}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["deploy_state"] == const.DEPLOY_STATUS_FAILED
    assert payload["contract_address"] is None
