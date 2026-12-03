"""Encrypted payment proofs and supporting documents (D-05).

Covers the two stores that were plaintext before `services/document_storage.py`:

* fiat payment proofs (`invest_order.proof_file`);
* `users_documents_others`.

The tests use fake Transit, like `test_kyc_documents.py`: the wrapped data key
only exists inside the fake, so a file copied without its wrapped key cannot be
decrypted. They also pin the migration CLI's idempotency and the fail-closed
behaviour when Vault is unavailable.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image
from stellar_sdk import Keypair

import config
from api.v1 import roles
from api.v1.base.base_login import _create_access_token
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_security, models_user
from api.v1.services import document_migration, document_storage, orders
from vault.transit import TransitUnavailable


CONTRACT = "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _png(size=(10, 10)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (210, 40, 40)).save(buffer, "PNG")
    return buffer.getvalue()


def _pdf() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (10, 10), (40, 60, 200)).save(buffer, "PDF")
    return buffer.getvalue()


PDF = _pdf()
PNG = _png()


class FakeTransit:
    def __init__(self, available: bool = True):
        self.available = available
        self._wrapped: dict[str, bytes] = {}

    def generate_data_key(self):
        if not self.available:
            raise TransitUnavailable("vault is down")
        key = os.urandom(32)
        wrapped = f"vault:v1:{uuid.uuid4().hex}"
        self._wrapped[wrapped] = key
        return key, wrapped

    def decrypt_data_key(self, wrapped: str) -> bytes:
        if not self.available:
            raise TransitUnavailable("vault is down")
        try:
            return self._wrapped[wrapped]
        except KeyError as exc:
            raise TransitUnavailable("unknown ciphertext") from exc


@pytest.fixture
def transit(monkeypatch):
    fake = FakeTransit()
    monkeypatch.setattr(document_storage, "get_transit_client", lambda: fake)
    return fake


@pytest.fixture
def seeded(migrated_database):
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    wallet = Keypair.random().public_key

    owner = models_user.User(
        email=f"doc-owner-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        wallet_address=wallet,
        date_created=_now(),
        date_modified=_now(),
    )
    other = models_user.User(
        email=f"doc-other-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=1,
        wallet_address=Keypair.random().public_key,
        date_created=_now(),
        date_modified=_now(),
    )
    admin = models_user.UserAdmin(
        user=f"doc-admin-{suffix}",
        hashed_password="not-a-real-hash",
        date_created=_now(),
    )
    invest = models_invest.Invest(
        slug=f"doc-{suffix}",
        is_draft=False,
        is_completed=False,
        is_paused=False,
        category_id=2,
        name="Document Test",
        title="Document Test",
        summary="summary",
        description="description",
        file="file.png",
        file_top="file.png",
        risk=1,
        is_important=False,
        hide_time_data=False,
        hide_date_start_round=False,
        hide_date_end_round=False,
        hide_profit_estimated=False,
        hide_risk=False,
        hide_value_round=False,
        hide_num_tokens=False,
        contract_address=CONTRACT,
        date_created=_now(),
    )
    session.add_all([owner, other, admin, invest])
    session.flush()

    order = models_security.InvestOrder(
        id=str(uuid.uuid4()),
        user_id=owner.id,
        invest_id=invest.id,
        kind="fiat",
        status="pending_payment",
        amount=10,
        unit_price=100,
        total_payment=1000,
        payment_token="native",
        treasury_address=Keypair.random().public_key,
        contract_address=CONTRACT,
        network="testnet",
        wallet_address=wallet,
        phase="round-1",
        date_created=_now(),
        date_modified=_now(),
    )
    session.add(order)
    session.commit()

    ids = {
        "owner_id": owner.id,
        "other_id": other.id,
        "admin_id": admin.id,
        "invest_id": invest.id,
        "order_id": order.id,
    }
    session.close()

    yield ids

    cleanup = SessionLocal()
    cleanup.query(models_security.SecurityAuditEvent).filter(
        models_security.SecurityAuditEvent.event.in_(
            ["payment_proof_access", "user_document_access"]
        )
    ).delete(synchronize_session=False)
    cleanup.query(models_security.InvestOrder).filter(
        models_security.InvestOrder.id == ids["order_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.UserDocumentsOthers).filter(
        models_user.UserDocumentsOthers.user_id.in_(
            [ids["owner_id"], ids["other_id"]]
        )
    ).delete(synchronize_session=False)
    cleanup.query(models_invest.Invest).filter(
        models_invest.Invest.id == ids["invest_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.User).filter(
        models_user.User.id.in_([ids["owner_id"], ids["other_id"]])
    ).delete(synchronize_session=False)
    cleanup.query(models_user.UserAdmin).filter(
        models_user.UserAdmin.id == ids["admin_id"]
    ).delete(synchronize_session=False)
    cleanup.commit()
    cleanup.close()


def _auth(user_id, role, email=None):
    claims = {"id": str(user_id), "role": role}
    if role == roles.ROLE_USER:
        claims.update(
            {
                "email": email or "investor@example.com",
                "name": "Investor",
                "kyc_valid": 1,
                "language": "es",
            }
        )
    else:
        claims.update({"username": "doc-admin"})
    token = _create_access_token(claims, timedelta(minutes=10))
    return {"Authorization": f"Bearer {token}"}


def _owner_headers(seeded):
    return _auth(seeded["owner_id"], roles.ROLE_USER)


def _admin_headers(seeded):
    return _auth(seeded["admin_id"], roles.ROLE_ADMIN)


def _order(order_id):
    session = SessionLocal()
    try:
        return session.get(models_security.InvestOrder, order_id)
    finally:
        session.close()


def _document_row(document_id):
    session = SessionLocal()
    try:
        return session.get(models_user.UserDocumentsOthers, document_id)
    finally:
        session.close()


def _blob_path(key: str) -> Path:
    return Path(config.settings.DOCUMENT_STORAGE_ROOT) / key[len("documents/") :]


def _upload_proof(client, seeded, data: bytes = None):
    return client.post(
        f"/v1/private/marketplace/buy_tokens/{seeded['order_id']}/proof",
        files={"file": ("proof.png", data or PNG, "image/png")},
        headers=_owner_headers(seeded),
    )


def _create_user_document(client, seeded, data: bytes = None, filename="document.pdf"):
    return client.post(
        f"/v1/private/users/documents_others/{seeded['owner_id']}",
        files={"file": (filename, data or PDF, "application/pdf")},
        headers=_admin_headers(seeded),
    )


def _audit_rows(event: str):
    session = SessionLocal()
    try:
        return (
            session.query(models_security.SecurityAuditEvent)
            .filter(models_security.SecurityAuditEvent.event == event)
            .order_by(models_security.SecurityAuditEvent.id)
            .all()
        )
    finally:
        session.close()


# --------------------------------------------------------------------------- #
# Payment proofs
# --------------------------------------------------------------------------- #
def test_payment_proof_is_encrypted_at_rest(client, transit, seeded):
    response = _upload_proof(client, seeded)
    assert response.status_code == 200, response.text
    assert response.json()["proof_uploaded"] is True

    order = _order(seeded["order_id"])
    assert order.proof_storage_kind == "encrypted"
    assert order.proof_file.startswith("documents/payment_proof/")
    assert len(order.proof_sha256) == 64

    blob = _blob_path(order.proof_file)
    raw = blob.read_bytes()
    assert raw.startswith(document_storage.MAGIC)
    assert PNG not in raw
    assert list((Path(config.settings.DOCUMENT_STORAGE_ROOT) / ".tmp").iterdir()) == []
    assert oct(blob.stat().st_mode & 0o777) == "0o600"
    assert oct(blob.parent.stat().st_mode & 0o777) == "0o700"

    plaintext, mime, _meta = document_storage.read_document(
        order.proof_file,
        expected_kind=document_storage.KIND_PAYMENT_PROOF,
        expected_owner_id=seeded["owner_id"],
        expected_binding_id=seeded["order_id"],
    )
    assert mime == "image/png"
    assert plaintext.startswith(b"\x89PNG")
    assert hashlib.sha256(plaintext).hexdigest() == order.proof_sha256


def test_payment_proof_rejects_a_swapped_or_tampered_header(client, transit, seeded):
    assert _upload_proof(client, seeded).status_code == 200
    order = _order(seeded["order_id"])
    blob = _blob_path(order.proof_file)

    # The order id is part of the authenticated header: a row pointing at a
    # proof bound to another order is refused before it is served.
    with pytest.raises(document_storage.DocumentStorageError):
        document_storage.read_document(
            order.proof_file,
            expected_kind=document_storage.KIND_PAYMENT_PROOF,
            expected_owner_id=seeded["owner_id"],
            expected_binding_id="another-order",
        )

    raw = bytearray(blob.read_bytes())
    marker = b'"binding_id":"'
    index = raw.find(marker)
    assert index > 0
    raw[index + len(marker)] = ord("x")
    blob.write_bytes(bytes(raw))

    with pytest.raises(document_storage.DocumentStorageError):
        document_storage.read_document(
            order.proof_file,
            expected_kind=document_storage.KIND_PAYMENT_PROOF,
            expected_owner_id=seeded["owner_id"],
            expected_binding_id=seeded["order_id"],
        )


def test_payment_proof_download_is_authorized_and_audited(client, transit, seeded):
    assert _upload_proof(client, seeded).status_code == 200
    order = _order(seeded["order_id"])
    plaintext, _mime, _meta = document_storage.read_document(
        order.proof_file,
        expected_kind=document_storage.KIND_PAYMENT_PROOF,
        expected_owner_id=seeded["owner_id"],
        expected_binding_id=seeded["order_id"],
    )

    response = client.get(
        f"/v1/private/marketplace/buy_tokens/{seeded['order_id']}/proof",
        headers=_admin_headers(seeded),
    )
    assert response.status_code == 200, response.text
    assert response.content == plaintext
    assert response.headers["cache-control"].startswith("no-store")
    assert response.headers["x-content-type-options"] == "nosniff"

    rows = _audit_rows("payment_proof_access")
    assert rows[-1].outcome == "success"
    assert rows[-1].resource == "payment_proof"
    assert rows[-1].detail.endswith(":encrypted")
    assert seeded["order_id"] in rows[-1].detail

    # Another investor does not own the order.
    other = client.get(
        f"/v1/private/marketplace/buy_tokens/{seeded['order_id']}/proof",
        headers=_auth(seeded["other_id"], roles.ROLE_USER),
    )
    assert other.status_code == 404

    # No credential at all.
    assert (
        client.get(
            f"/v1/private/marketplace/buy_tokens/{seeded['order_id']}/proof"
        ).status_code
        == 401
    )


def test_payment_proof_upload_fails_closed_when_vault_is_down(
    client, seeded, monkeypatch
):
    monkeypatch.setattr(
        document_storage, "get_transit_client", lambda: FakeTransit(available=False)
    )
    response = _upload_proof(client, seeded)
    assert response.status_code == 503

    order = _order(seeded["order_id"])
    assert order.proof_file is None
    assert not list(Path(config.settings.DOCUMENT_STORAGE_ROOT).rglob("*.doc*"))
    assert list((Path(config.settings.DOCUMENT_STORAGE_ROOT) / ".tmp").iterdir()) == []


def test_oversized_proof_is_rejected_before_storage(client, transit, seeded, monkeypatch):
    monkeypatch.setattr(orders, "MAX_PROOF_BYTES", 32)
    response = _upload_proof(client, seeded)
    assert response.status_code == 413
    assert _order(seeded["order_id"]).proof_file is None
    assert not list(Path(config.settings.DOCUMENT_STORAGE_ROOT).rglob("*.doc*"))


def test_antivirus_hook_runs_for_both_document_stores(
    client, transit, seeded, monkeypatch
):
    from api.v1.base import base_files

    scanned: list[str] = []
    monkeypatch.setattr(
        base_files.antivirus, "scan_upload", lambda path: scanned.append(str(path))
    )

    assert _upload_proof(client, seeded).status_code == 200
    assert _create_user_document(client, seeded).status_code == 200
    assert len(scanned) == 2


# --------------------------------------------------------------------------- #
# users_documents_others
# --------------------------------------------------------------------------- #
def test_user_document_is_encrypted_and_never_returned_as_base64(
    client, transit, seeded
):
    response = _create_user_document(client, seeded)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["file"] is None
    assert body["storage_kind"] == "encrypted"
    assert body["download_url"].startswith("/v1/public/documents/others/")

    row = _document_row(body["id"])
    assert row.file.startswith("documents/user_document/")
    assert row.content_sha256 == hashlib.sha256(PDF).hexdigest()

    blob = _blob_path(row.file)
    raw = blob.read_bytes()
    assert raw.startswith(document_storage.MAGIC)
    assert PDF not in raw
    assert oct(blob.stat().st_mode & 0o777) == "0o600"
    assert oct(blob.parent.stat().st_mode & 0o777) == "0o700"

    listing = client.get(
        f"/v1/private/users/documents_others?user_id={seeded['owner_id']}",
        headers=_admin_headers(seeded),
    )
    assert listing.status_code == 200, listing.text
    documents = listing.json()
    assert len(documents) == 1
    assert documents[0]["file"] is None
    assert documents[0]["download_url"].startswith(
        f"/v1/public/documents/others/{body['id']}?"
    )
    assert not any(isinstance(item.get("file"), str) for item in documents)

    served = client.get(documents[0]["download_url"])
    assert served.status_code == 200, served.text
    assert served.content == PDF
    assert served.headers["cache-control"].startswith("no-store")

    rows = _audit_rows("user_document_access")
    assert ("success", "user_document") in [
        (row.outcome, row.resource) for row in rows
    ]


def test_user_document_signed_url_is_scoped_and_expires(client, transit, seeded):
    created = _create_user_document(client, seeded).json()
    issued = created["download_url"]

    tampered = issued.replace(
        f"uid={seeded['admin_id']}", f"uid={seeded['other_id']}"
    ).replace("r=admin", "r=user")
    assert client.get(tampered).status_code == 403

    expired = document_storage.build_download_url(
        document_id=created["id"],
        owner_user_id=seeded["owner_id"],
        requester_user_id=seeded["admin_id"],
        requester_role="admin",
        now=int(time.time()) - 3600,
    )
    assert client.get(expired["url"]).status_code == 403

    swapped = issued.replace(
        f"/others/{created['id']}", f"/others/{created['id'] + 1}"
    )
    assert client.get(swapped).status_code == 403


def test_user_document_download_requires_a_registered_principal(client, transit, seeded):
    created = _create_user_document(client, seeded).json()

    # A token for an investor who does not own the document cannot mint a URL.
    response = client.get(
        f"/v1/private/users/documents_others/{created['id']}/url",
        headers=_auth(seeded["other_id"], roles.ROLE_USER),
    )
    assert response.status_code == 404

    # A correctly signed URL for an account that no longer exists is refused
    # after the signature check, because the requester is re-read from the DB.
    orphan = document_storage.build_download_url(
        document_id=created["id"],
        owner_user_id=seeded["owner_id"],
        requester_user_id=999_999_999,
        requester_role="user",
    )
    assert client.get(orphan["url"]).status_code == 401


def test_delete_removes_ciphertext_and_row(client, transit, seeded):
    created = _create_user_document(client, seeded).json()
    row = _document_row(created["id"])
    blob = _blob_path(row.file)
    assert blob.is_file()

    response = client.delete(
        f"/v1/private/users/documents_others/{seeded['owner_id']}/{created['id']}",
        headers=_admin_headers(seeded),
    )
    assert response.status_code == 200, response.text
    assert not blob.exists()
    assert not Path(str(blob) + document_storage.META_SUFFIX).exists()
    assert _document_row(created["id"]) is None


def test_document_volume_is_not_served_statically(client, transit, seeded):
    created = _create_user_document(client, seeded).json()
    row = _document_row(created["id"])

    for path in (
        f"/private/{row.file}",
        f"/{row.file}",
        f"/v1/public/{row.file}",
        f"/documents/{row.file}",
    ):
        assert client.get(path).status_code == 404, path


# --------------------------------------------------------------------------- #
# Legacy migration
# --------------------------------------------------------------------------- #
def test_legacy_user_document_is_readable_then_migrated(
    client, transit, seeded, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    legacy = tmp_path / "private" / "upload_files" / "earastellar" / "users" / str(
        seeded["owner_id"]
    ) / "legacy.pdf"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(PDF)

    session = SessionLocal()
    row = models_user.UserDocumentsOthers(
        user_id=seeded["owner_id"],
        file="upload_files/earastellar/users/%s/legacy.pdf" % seeded["owner_id"],
        file_type=None,
        document_type="document",
        description="legacy",
    )
    session.add(row)
    session.commit()
    document_id = row.id
    session.close()

    # Compatibility: the signed endpoint still serves the plaintext file.
    url = document_storage.build_download_url(
        document_id=document_id,
        owner_user_id=seeded["owner_id"],
        requester_user_id=seeded["admin_id"],
        requester_role="admin",
    )["url"]
    served = client.get(url)
    assert served.status_code == 200
    assert served.content == PDF
    assert _audit_rows("user_document_access")[-1].detail == "legacy_file"

    session = SessionLocal()
    try:
        results = document_migration.migrate_user_documents(db=session)
    finally:
        session.close()

    mine = [item for item in results if item["id"] == document_id]
    assert mine and mine[0]["action"] == "migrated"

    migrated = _document_row(document_id)
    assert migrated.file.startswith("documents/user_document/")
    assert migrated.storage_kind == "encrypted"
    assert migrated.content_sha256 == hashlib.sha256(PDF).hexdigest()
    assert not legacy.exists()

    blob = _blob_path(migrated.file)
    before = blob.read_bytes()
    before_stat = blob.stat().st_mtime_ns

    session = SessionLocal()
    try:
        second = document_migration.migrate_user_documents(db=session)
    finally:
        session.close()

    assert second == []
    assert blob.read_bytes() == before
    assert blob.stat().st_mtime_ns == before_stat

    served = client.get(url)
    assert served.status_code == 200
    assert served.content == PDF
    assert _audit_rows("user_document_access")[-1].detail == "encrypted"


def test_legacy_base64_user_document_is_migrated(
    client, transit, seeded, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    encoded = base64.b64encode(PDF).decode("ascii")

    session = SessionLocal()
    row = models_user.UserDocumentsOthers(
        user_id=seeded["owner_id"],
        file=encoded,
        file_type=None,
        document_type="document",
        description="inline base64",
    )
    session.add(row)
    session.commit()
    document_id = row.id
    session.close()

    session = SessionLocal()
    try:
        results = document_migration.migrate_user_documents(db=session)
    finally:
        session.close()

    mine = [item for item in results if item["id"] == document_id]
    assert mine and mine[0]["action"] == "migrated"

    migrated = _document_row(document_id)
    assert migrated.file.startswith("documents/user_document/")
    assert base64.b64encode(PDF).decode("ascii") not in migrated.file

    data, mime, source = document_storage.read_user_document(
        migrated.file, expected_owner_id=seeded["owner_id"]
    )
    assert data == PDF
    assert source == "encrypted"

    session = SessionLocal()
    try:
        assert document_migration.migrate_user_documents(db=session) == []
    finally:
        session.close()


def test_legacy_payment_proof_is_migrated_idempotently(
    client, transit, seeded, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    legacy = (
        tmp_path
        / "private"
        / "upload_files"
        / "earastellar"
        / "payment_proofs"
        / seeded["order_id"]
        / "proof.pdf"
    )
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(PDF)

    value = (
        "upload_files/earastellar/payment_proofs/%s/proof.pdf" % seeded["order_id"]
    )
    session = SessionLocal()
    order = session.get(models_security.InvestOrder, seeded["order_id"])
    order.proof_file = value
    session.commit()
    session.close()

    session = SessionLocal()
    try:
        results = document_migration.migrate_payment_proofs(db=session)
    finally:
        session.close()

    migrated = _order(seeded["order_id"])
    assert migrated.proof_file.startswith("documents/payment_proof/")
    assert migrated.proof_storage_kind == "encrypted"
    assert migrated.proof_sha256 == hashlib.sha256(PDF).hexdigest()
    assert not legacy.exists()
    assert any(item["id"] == seeded["order_id"] for item in results)

    blob = _blob_path(migrated.proof_file)
    before = blob.read_bytes()

    session = SessionLocal()
    try:
        assert document_migration.migrate_payment_proofs(db=session) == []
    finally:
        session.close()
    assert blob.read_bytes() == before

    served = client.get(
        f"/v1/private/marketplace/buy_tokens/{seeded['order_id']}/proof",
        headers=_admin_headers(seeded),
    )
    assert served.status_code == 200
    assert served.content == PDF


def test_migration_leaves_the_source_when_verification_fails(
    transit, seeded, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    legacy = tmp_path / "private" / "upload_files" / "earastellar" / "proof.pdf"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(PDF)

    session = SessionLocal()
    order = session.get(models_security.InvestOrder, seeded["order_id"])
    order.proof_file = "upload_files/earastellar/proof.pdf"
    session.commit()
    session.close()

    # A source that cannot be decrypted back after storing aborts the run and
    # must not shred the only copy.
    original_read = document_storage.read_document

    def broken_read(*args, **kwargs):
        raise document_storage.DocumentStorageError("simulated verification failure")

    monkeypatch.setattr(document_storage, "read_document", broken_read)
    session = SessionLocal()
    try:
        with pytest.raises(document_storage.DocumentStorageError):
            document_migration.migrate_payment_proofs(db=session)
    finally:
        session.close()

    assert legacy.is_file()
    monkeypatch.setattr(document_storage, "read_document", original_read)


# --------------------------------------------------------------------------- #
# Migration CLI in a clean interpreter
# --------------------------------------------------------------------------- #
# The two tests below start a fresh Python process on purpose. Importing
# `document_migration` inside the suite proves nothing: `conftest` imports the
# app, which already registered every model on `Base.metadata`. The CLI is run
# by an operator in its own interpreter, and that is the path that broke.

_CLI_PROBE = (
    "import json;"
    "from api.v1.database import Base;"
    "{imports};"
    "print(json.dumps(sorted(Base.metadata.tables)))"
)

_CLI_RUNNER = """
import os
import runpy
import sys
import uuid

from api.v1.services import document_storage


class _Transit:
    def __init__(self):
        self._keys = {}

    def generate_data_key(self):
        key = os.urandom(32)
        wrapped = "vault:v1:" + uuid.uuid4().hex
        self._keys[wrapped] = key
        return key, wrapped

    def decrypt_data_key(self, wrapped):
        return self._keys[wrapped]


# The only stand-in is Vault; everything else is the production code path.
# One instance, because the wrapped key it hands out must still be known when
# the same run reads the ciphertext back for verification.
_transit = _Transit()
document_storage.get_transit_client = lambda: _transit
sys.argv = ["document_migration", *sys.argv[1:]]
runpy.run_module("api.v1.services.document_migration", run_name="__main__")
"""


def _cli_env(**overrides):
    return {
        **os.environ,
        "PYTHONPATH": str(PROJECT_ROOT),
        **overrides,
    }


def test_migration_cli_imports_every_model_module(tmp_path):
    """The CLI must load the same model set as Alembic, not only its two stores.

    Regression: importing just `models_security` and `models_user` left
    `invest` out of `Base.metadata`, so flushing the `invest_order` update
    raised `NoReferencedTableError: ... could not find table 'invest'`.
    """

    def tables(imports):
        result = subprocess.run(
            [sys.executable, "-c", _CLI_PROBE.format(imports=imports)],
            cwd=str(tmp_path),
            env=_cli_env(),
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    assert tables("import api.v1.services.document_migration") == tables(
        "from api.v1.models import models_blockchain, models_governor, "
        "models_invest, models_security, models_user"
    )


def test_migration_cli_migrates_a_legacy_proof_on_sqlite(seeded, tmp_path):
    """Run the real `__main__` entrypoint against the SQLite test database.

    It carries one legacy plaintext proof, exactly like the failing operator
    run, and must migrate it, shred the source, then report nothing on a second
    pass.
    """
    legacy = (
        tmp_path
        / "private"
        / "upload_files"
        / "earastellar"
        / "payment_proofs"
        / seeded["order_id"]
        / "proof.pdf"
    )
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(PDF)

    value = f"upload_files/earastellar/payment_proofs/{seeded['order_id']}/proof.pdf"
    session = SessionLocal()
    order = session.get(models_security.InvestOrder, seeded["order_id"])
    order.proof_file = value
    session.commit()
    session.close()

    runner = tmp_path / "run_document_migration.py"
    runner.write_text(_CLI_RUNNER)
    env = _cli_env(DOCUMENT_STORAGE_ROOT=config.settings.DOCUMENT_STORAGE_ROOT)

    def run_cli():
        result = subprocess.run(
            [sys.executable, str(runner), "payment-proofs", "--json"],
            cwd=str(tmp_path),
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)["payment_proofs"]

    migrated = run_cli()
    assert [item["id"] for item in migrated] == [seeded["order_id"]]
    assert migrated[0]["action"] == "migrated"

    order = _order(seeded["order_id"])
    assert order.proof_storage_kind == "encrypted"
    assert order.proof_file.startswith("documents/payment_proof/")
    assert order.proof_sha256 == hashlib.sha256(PDF).hexdigest()
    assert not legacy.exists()

    blob = _blob_path(order.proof_file)
    assert blob.is_file()
    assert blob.read_bytes().startswith(document_storage.MAGIC)
    assert Path(str(blob) + document_storage.META_SUFFIX).is_file()
    assert PDF not in blob.read_bytes()

    assert run_cli() == []
