"""KYC document protection (OpenSpec `security-hardening` 11.5).

Maps to DP-15..DP-18 in docs/security-test-matrix.md:

  DP-15 document unreadable at rest  -> test_ciphertext_unreadable_without_vault_key
  DP-16 direct static access fails   -> test_static_kyc_path_forbidden
  DP-17 time-limited and audited     -> test_signed_url_expires_and_audits_access
  DP-18 retention deletes            -> test_retention_deletes_document

The tests never talk to a real Vault. `FakeTransit` models the one property that
matters: the wrapping key lives inside the key service, so a file whose header
was copied without its wrapped key cannot be decrypted. A fresh fake instance
therefore behaves exactly like a Vault that never saw that document.
"""

from __future__ import annotations

import io
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import config
from api.v1 import roles
from api.v1.base.base_login import _create_access_token
from api.v1.database import SessionLocal
from api.v1.models import models_security, models_user
from api.v1.services import kyc_backup, kyc_retention, kyc_storage
from vault.transit import TransitUnavailable


# --------------------------------------------------------------------------- #
# A Transit stand-in with no recoverable key material in the wrapped blob
# --------------------------------------------------------------------------- #
class FakeTransit:
    def __init__(self, available: bool = True):
        self.available = available
        self._wrapped: dict[str, bytes] = {}
        self.created = 0

    def generate_data_key(self):
        if not self.available:
            raise TransitUnavailable("vault is down")
        key = os.urandom(32)
        wrapped = f"vault:v1:{uuid.uuid4().hex}"
        self._wrapped[wrapped] = key
        self.created += 1
        return key, wrapped

    def decrypt_data_key(self, wrapped: str) -> bytes:
        if not self.available:
            raise TransitUnavailable("vault is down")
        try:
            return self._wrapped[wrapped]
        except KeyError as exc:
            raise TransitUnavailable("unknown ciphertext") from exc


def _png(size=(10, 10)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture
def transit(monkeypatch):
    fake = FakeTransit()
    monkeypatch.setattr(kyc_storage, "get_transit_client", lambda: fake)
    monkeypatch.setattr(kyc_backup, "get_transit_client", lambda: fake)
    return fake


@pytest.fixture(autouse=True)
def _kyc_root_env(tmp_path, monkeypatch):
    root = tmp_path / "kyc"
    monkeypatch.setattr(config.settings, "KYC_STORAGE_ROOT", str(root))
    return root


@pytest.fixture
def kyc_root(_kyc_root_env):
    return _kyc_root_env


@pytest.fixture
def source_file(tmp_path):
    path = tmp_path / "identity.png"
    path.write_bytes(_png())
    return path


@pytest.fixture
def seeded_user(migrated_database):
    """One investor and one administrator, removed afterwards."""
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    user = models_user.User(
        email=f"kyc-doc-{suffix}@example.com",
        hashed_password="not-a-real-hash",
        is_active=True,
        is_promoter=False,
        kyc_valid=0,
        token_version=0,
    )
    admin = models_user.UserAdmin(
        user=f"kyc-admin-{suffix}",
        hashed_password="not-a-real-hash",
        date_created=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    session.add_all([user, admin])
    session.commit()
    ids = {"user_id": user.id, "admin_id": admin.id}
    session.close()

    yield ids

    cleanup = SessionLocal()
    cleanup.query(models_user.UserDataDocuments).filter(
        models_user.UserDataDocuments.user_id == ids["user_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_security.SecurityAuditEvent).filter(
        models_security.SecurityAuditEvent.event == "kyc_document_access"
    ).filter(
        models_security.SecurityAuditEvent.user_id.in_(
            [ids["user_id"], ids["admin_id"]]
        )
    ).delete(synchronize_session=False)
    cleanup.query(models_user.User).filter(
        models_user.User.id == ids["user_id"]
    ).delete(synchronize_session=False)
    cleanup.query(models_user.UserAdmin).filter(
        models_user.UserAdmin.id == ids["admin_id"]
    ).delete(synchronize_session=False)
    cleanup.commit()
    cleanup.close()


def _admin_headers(admin_id: int) -> dict:
    token = _create_access_token(
        {"id": str(admin_id), "role": roles.ROLE_ADMIN, "username": "kyc-admin"},
        timedelta(minutes=10),
    )
    return {"Authorization": f"Bearer {token}"}


def _store(seeded_user, source_file, *, file_type=3, retention_days=None):
    return kyc_storage.store_document(
        user_id=seeded_user["user_id"],
        source=source_file,
        mime="image/png",
        file_type=file_type,
        retention_days=retention_days,
    )


def _insert_document(user_id: int, key: str, document_type: str = "image") -> int:
    session = SessionLocal()
    try:
        row = models_user.UserDataDocuments(
            user_id=user_id,
            file=key,
            file_type=3,
            document_type=document_type,
        )
        session.add(row)
        session.commit()
        return row.id
    finally:
        session.close()


# --------------------------------------------------------------------------- #
# DP-15 — unreadable at rest
# --------------------------------------------------------------------------- #
def test_ciphertext_unreadable_without_vault_key(
    transit, seeded_user, source_file, monkeypatch, kyc_root
):
    stored = _store(seeded_user, source_file)

    blob = kyc_root / stored.key[len("kyc/") :]
    raw = blob.read_bytes()

    assert raw.startswith(kyc_storage.MAGIC)
    assert _png() not in raw, "the plaintext image must not appear in the stored file"
    # The work directory must not retain the plaintext either.
    assert list((kyc_root / ".tmp").glob("*")) == []

    assert kyc_storage.read_document(stored.key)[0] == _png()

    # Same file, a key service that never wrapped this document: no recovery.
    monkeypatch.setattr(kyc_storage, "get_transit_client", lambda: FakeTransit())
    with pytest.raises(kyc_storage.KycStorageUnavailable):
        kyc_storage.read_document(stored.key)


def test_upload_fails_closed_when_vault_is_down(
    seeded_user, source_file, monkeypatch, kyc_root
):
    monkeypatch.setattr(kyc_storage, "get_transit_client", lambda: FakeTransit(available=False))

    with pytest.raises(kyc_storage.KycStorageUnavailable):
        _store(seeded_user, source_file)

    assert list(kyc_root.rglob("*.kyc*")) == []
    assert list((kyc_root / ".tmp").glob("*")) == []


def test_permissions_are_minimal(transit, seeded_user, source_file, kyc_root):
    stored = _store(seeded_user, source_file)

    blob = kyc_root / stored.key[len("kyc/") :]
    assert oct(kyc_root.stat().st_mode & 0o777) == "0o700"
    assert oct((kyc_root / ".tmp").stat().st_mode & 0o777) == "0o700"
    assert oct(blob.stat().st_mode & 0o777) == "0o600"
    assert oct(blob.parent.stat().st_mode & 0o777) == "0o700"
    assert oct(
        Path(str(blob) + kyc_storage.META_SUFFIX).stat().st_mode & 0o777
    ) == "0o600"


# --------------------------------------------------------------------------- #
# DP-16 — no static serving
# --------------------------------------------------------------------------- #
def test_static_kyc_path_forbidden(client, transit, seeded_user, source_file, kyc_root):
    stored = _store(seeded_user, source_file)
    assert (kyc_root / stored.key[len("kyc/") :]).is_file(), "the blob must exist"

    for path in (
        f"/private/{stored.key}",
        f"/{stored.key}",
        f"/v1/public/{stored.key}",
        f"/kyc/{stored.key}",
    ):
        response = client.get(path)
        assert response.status_code == 404, f"{path} was served: {response.status_code}"


# --------------------------------------------------------------------------- #
# DP-17 — signed URL: short-lived, scoped, audited
# --------------------------------------------------------------------------- #
def _issue_url(client, document_id: int, admin_id: int) -> dict:
    response = client.get(
        f"/v1/private/kyc/documents/{document_id}/url",
        headers=_admin_headers(admin_id),
    )
    assert response.status_code == 200, response.text
    return response.json()


def _audit_rows(document_id_user_id: int):
    session = SessionLocal()
    try:
        return (
            session.query(models_security.SecurityAuditEvent)
            .filter(models_security.SecurityAuditEvent.event == "kyc_document_access")
            .filter(models_security.SecurityAuditEvent.user_id == document_id_user_id)
            .order_by(models_security.SecurityAuditEvent.id)
            .all()
        )
    finally:
        session.close()


def test_signed_url_expires_and_audits_access(client, transit, seeded_user, source_file):
    stored = _store(seeded_user, source_file)
    document_id = _insert_document(seeded_user["user_id"], stored.key)

    issued = _issue_url(client, document_id, seeded_user["admin_id"])

    response = client.get(issued["url"])
    assert response.status_code == 200, response.text
    assert response.content == _png()
    assert response.headers["cache-control"].startswith("no-store")
    assert response.headers["x-content-type-options"] == "nosniff"

    rows = _audit_rows(seeded_user["admin_id"])
    assert [(row.outcome, row.detail) for row in rows] == [("success", "decrypted")]
    assert rows[0].resource == "kyc_document"
    assert rows[0].resource_id == document_id

    # A URL minted in the past is refused even though its HMAC still matches.
    expired = kyc_storage.build_download_url(
        document_id=document_id,
        owner_user_id=seeded_user["user_id"],
        requester_user_id=seeded_user["admin_id"],
        requester_role="admin",
        now=int(time.time()) - 3600,
    )
    denied = client.get(expired["url"])
    assert denied.status_code == 403
    assert _audit_rows(seeded_user["admin_id"])[-1].detail == "expired"

    # A token minted for another document does not work here.
    other_document = _insert_document(seeded_user["user_id"], stored.key)
    swapped = issued["url"].replace(
        f"/documents/{document_id}", f"/documents/{other_document}"
    )
    assert client.get(swapped).status_code == 403


def test_signed_url_does_not_work_for_another_principal(client, transit, seeded_user, source_file):
    stored = _store(seeded_user, source_file)
    document_id = _insert_document(seeded_user["user_id"], stored.key)
    issued = _issue_url(client, document_id, seeded_user["admin_id"])

    tampered = issued["url"].replace(
        f"uid={seeded_user['admin_id']}", f"uid={seeded_user['user_id']}"
    ).replace("r=admin", "r=user")

    assert client.get(tampered).status_code == 403
    assert _audit_rows(seeded_user["user_id"])[-1].detail == "bad_signature"


def test_investor_cannot_request_another_users_url(client, transit, seeded_user, source_file):
    stored = _store(seeded_user, source_file)
    document_id = _insert_document(seeded_user["user_id"], stored.key)

    token = _create_access_token(
        {"id": str(seeded_user["user_id"] + 1), "role": roles.ROLE_USER},
        timedelta(minutes=10),
    )
    # The synthetic investor does not exist, so the dependency refuses first;
    # a real investor would get the same 404 on the document.
    response = client.get(
        f"/v1/private/kyc/documents/{document_id}/url",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401


# --------------------------------------------------------------------------- #
# DP-18 — retention
# --------------------------------------------------------------------------- #
def test_retention_deletes_document(transit, seeded_user, source_file, kyc_root):
    stored = _store(seeded_user, source_file, retention_days=30)
    blob = kyc_root / stored.key[len("kyc/") :]
    meta = Path(str(blob) + kyc_storage.META_SUFFIX)
    assert blob.is_file() and meta.is_file()

    session = SessionLocal()
    try:
        results = kyc_retention.purge_expired(
            now=datetime.now(timezone.utc) + timedelta(days=31),
            db=session,
        )
    finally:
        session.close()

    mine = [item for item in results if item["key"] == stored.key]
    assert mine and mine[0]["action"] == "deleted"
    assert not blob.exists(), "ciphertext must be deleted"
    assert not meta.exists(), "metadata must be deleted"

    rows = _audit_rows(seeded_user["user_id"])
    assert len(rows) == 1
    assert rows[0].detail.startswith("retention_deleted:")
    assert rows[0].resource == "kyc_document"


def test_retention_keeps_unexpired_documents(transit, seeded_user, source_file, kyc_root):
    stored = _store(seeded_user, source_file, retention_days=30)

    results = kyc_retention.purge_expired(now=datetime.now(timezone.utc))

    mine = [item for item in results if item["key"] == stored.key]
    assert mine and mine[0]["action"] == "retained"
    assert (kyc_root / stored.key[len("kyc/") :]).is_file()


def test_upload_path_stores_ciphertext_and_no_plaintext(
    transit, seeded_user, kyc_root, tmp_path, monkeypatch
):
    """11.4 integration: the same validated upload is encrypted, not published."""
    from io import BytesIO

    from fastapi import UploadFile

    from api.v1.base import base_files
    from api.v1.models import models_user as user_models

    monkeypatch.chdir(tmp_path)

    session = SessionLocal()
    try:
        current_user = session.query(user_models.User).filter(
            user_models.User.id == seeded_user["user_id"]
        ).one()
        row = base_files._store_and_save_kyc_file(
            current_user=current_user,
            db=session,
            file=UploadFile(filename="dni.png", file=BytesIO(_png()), size=len(_png())),
            file_type=3,
            my_folder="upload_files/earastellar/users",
            name="dni_front",
        )
    finally:
        session.close()

    assert kyc_storage.is_encrypted_key(row.file)
    assert not (tmp_path / "private" / "upload_files").exists(), (
        "a KYC upload must not be published under the plaintext tree"
    )
    assert list((kyc_root / ".tmp").glob("*")) == []
    blob = kyc_root / row.file[len("kyc/") :]
    assert blob.is_file()
    assert _png() not in blob.read_bytes()


def test_profile_returns_signed_urls_instead_of_bytes(
    client, transit, seeded_user, source_file
):
    stored = _store(seeded_user, source_file)
    _insert_document(seeded_user["user_id"], stored.key)

    response = client.get(
        f"/v1/private/users/user?user_id={seeded_user['user_id']}",
        headers=_admin_headers(seeded_user["admin_id"]),
    )
    assert response.status_code == 200, response.text
    documents = response.json()["list_documents"]
    assert len(documents) == 1
    assert documents[0]["file"] is None
    assert documents[0]["download_url"].startswith(
        f"/v1/public/kyc/documents/{documents[0]['id']}?"
    )
    assert documents[0]["download_expires_at"]

    served = client.get(documents[0]["download_url"])
    assert served.status_code == 200
    assert served.content == _png()


# --------------------------------------------------------------------------- #
# Encrypted backups (supporting evidence for the retention scenario)
# --------------------------------------------------------------------------- #
def test_backup_is_encrypted_and_restores(
    tmp_path, transit, seeded_user, source_file, monkeypatch, kyc_root
):
    stored = _store(seeded_user, source_file)
    archive = tmp_path / "kyc-backup.kycbak"

    created = kyc_backup.create_backup(archive)
    assert created["files"] >= 2  # blob + metadata sidecar

    raw = archive.read_bytes()
    assert raw.startswith(kyc_backup.MAGIC)
    assert _png() not in raw

    restored = tmp_path / "restored"
    kyc_backup.restore_backup(archive, restored)

    restored_blob = restored / stored.key[len("kyc/") :]
    assert restored_blob.is_file()
    assert restored_blob.read_bytes() == (kyc_root / stored.key[len("kyc/") :]).read_bytes()
    assert oct(restored_blob.stat().st_mode & 0o777) == "0o600"

    # Restoring elsewhere then reading it still needs Vault.
    monkeypatch.setattr(kyc_storage, "get_transit_client", lambda: FakeTransit())
    with pytest.raises(kyc_storage.KycStorageUnavailable):
        kyc_storage.read_document(stored.key)
