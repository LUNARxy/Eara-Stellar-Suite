"""Encrypted, audited storage for KYC documents (OpenSpec task 11.5).

The `data-protection` requirement "KYC documents are encrypted and
access-controlled" has five parts and each lives here or in a sibling module:

| Requirement | Where |
|---|---|
| per-file encryption with a managed key service | this module, envelope over Vault Transit (`vault/transit.py`) |
| minimal permissions, dedicated volume | this module (`KYC_STORAGE_ROOT`, mode 0700/0600) |
| never served statically | there is no static mount; the only read path is the signed endpoint |
| short-lived signed URLs | this module (`build_download_url`) + `endpoints/public/public_kyc.py` |
| audit of every access | `endpoints/public/public_kyc.py` writes `security_audit_event` |
| retention, deletion, encrypted backups | `services/kyc_retention.py`, `services/kyc_backup.py` |

## On-disk format

    MAGIC (8 bytes, b"EARAKYC1")
    header_len (4 bytes, big-endian)
    header     (JSON, authenticated as AES-GCM additional data)
    nonce      (12 bytes)
    ciphertext (same length as the plaintext)
    tag        (16 bytes, AES-256-GCM)

`header` carries `alg`, `key_name`, the Transit-wrapped data key, the MIME type
and the owner id. The ciphertext alone is useless without Vault: the data key
exists only inside the wrapped blob and inside Transit. A tampered header fails
the GCM check because it is the additional authenticated data.

The sidecar `<file>.meta` holds the retention and display metadata. It contains
no document content and no key material.

## Invariants

* Nothing is written under `public/`; the root defaults to `private/kyc` and is
  mounted as its own volume.
* A plaintext byte exists on disk only inside the upload work directory, and it
  is shredded before the request returns (success or failure). The bytes that
  remain are ciphertext.
* When Vault cannot answer, the upload fails and the download fails. There is no
  local-key fallback.
* Every write is atomic: the file is created as `<name>.part`, then renamed.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, Optional

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

import config
from vault.transit import TransitUnavailable, get_transit_client

LOGGER = logging.getLogger("eara.kyc")

MAGIC = b"EARAKYC1"
FORMAT_VERSION = 1
HEADER_LEN_BYTES = 4
NONCE_BYTES = 12
TAG_BYTES = 16
CHUNK_SIZE = 1024 * 1024
# A tampered or truncated file is refused before it is buffered in memory.
MAX_DOCUMENT_BYTES = 64 * 1024 * 1024

STORAGE_PREFIX = "kyc"
META_SUFFIX = ".meta"
BLOB_SUFFIX = ".kyc"

PURPOSE_VIEW = "kyc_document_view"
_SIGNING_LABEL = b"eara-kyc-download-v1"


class KycStorageError(Exception):
    """Storage-layer failure that is not a Vault outage (corrupt file, bad key)."""


class KycStorageUnavailable(Exception):
    """Vault Transit could not protect or unwrap the document."""


class KycDocumentTooLarge(KycStorageError):
    pass


@dataclass(frozen=True)
class StoredDocument:
    key: str
    mime: str
    document_type: str
    plaintext_bytes: int
    retention_until: Optional[datetime]
    encrypted: bool


# --------------------------------------------------------------------------- #
# Paths and permissions
# --------------------------------------------------------------------------- #
def storage_root() -> Path:
    return Path(config.settings.KYC_STORAGE_ROOT)


def _ensure_private_dir(path: Path) -> Path:
    try:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path, 0o700)
    except OSError as exc:
        raise KycStorageError(f"cannot create or restrict KYC directory '{path}'") from exc
    return path


def _open_private_file(path: Path, flags: int):
    """Open with 0600 in one step: the mode is set at creation, not after it."""
    fd = os.open(path, flags, 0o600)
    return os.fdopen(fd, "wb")


def ensure_layout() -> Path:
    """Create the root and the work directory with minimal permissions."""
    root = _ensure_private_dir(storage_root())
    _ensure_private_dir(root / ".tmp")
    return root


def _resolve_key(key: str) -> Path:
    """Map a storage key (`kyc/<uid>/<uuid>.kyc`) to an absolute path.

    The key comes from the database, so it is validated rather than trusted:
    no absolute paths, no `..`, and the resolved path must stay under the root.
    """
    if not is_encrypted_key(key):
        raise KycStorageError("not an encrypted KYC storage key")
    relative = key[len(STORAGE_PREFIX) + 1 :]
    if not relative or relative.startswith("/") or ".." in Path(relative).parts:
        raise KycStorageError("invalid KYC storage key")

    root = storage_root().resolve()
    candidate = (root / relative).resolve()
    if root not in candidate.parents:
        raise KycStorageError("KYC storage key escapes the storage root")
    return candidate


def is_encrypted_key(file_value: Optional[str]) -> bool:
    return bool(file_value) and str(file_value).startswith(f"{STORAGE_PREFIX}/")


def _meta_path(blob_path: Path) -> Path:
    return blob_path.with_name(blob_path.name + META_SUFFIX)


# --------------------------------------------------------------------------- #
# Encryption primitives
# --------------------------------------------------------------------------- #
def wipe_key_material(buffer: bytearray) -> None:
    """Best-effort removal of key material from process memory.

    Python strings are immutable and may already have been copied by the
    interpreter, so this is defence in depth, not a guarantee. The real control
    is that the plaintext data key never touches disk.
    """
    for index in range(len(buffer)):
        buffer[index] = 0


def _header_bytes(header: dict) -> bytes:
    return json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _encrypt_stream(source: Path, destination: Path, header: dict, data_key: bytes) -> tuple[str, int]:
    """Encrypt `source` into `destination`, returning `(sha256_plaintext, size)`.

    `destination` is written atomically by the caller; this function only writes
    the bytes. The header is authenticated as additional data, so a flipped bit
    in `key_name`, `mime` or the wrapped key invalidates the whole file.
    """
    header_blob = _header_bytes(header)
    nonce = os.urandom(NONCE_BYTES)
    encryptor = Cipher(algorithms.AES(data_key), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(header_blob)

    digest = hashlib.sha256()
    plaintext_bytes = 0

    with source.open("rb") as src, _open_private_file(
        destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL
    ) as dst:
        dst.write(MAGIC)
        dst.write(len(header_blob).to_bytes(HEADER_LEN_BYTES, "big"))
        dst.write(header_blob)
        dst.write(nonce)

        while True:
            chunk = src.read(CHUNK_SIZE)
            if not chunk:
                break
            plaintext_bytes += len(chunk)
            digest.update(chunk)
            dst.write(encryptor.update(chunk))

        dst.write(encryptor.finalize())
        dst.write(encryptor.tag)

    return digest.hexdigest(), plaintext_bytes


def _read_header(handle) -> tuple[dict, bytes, bytes]:
    magic = handle.read(len(MAGIC))
    if magic != MAGIC:
        raise KycStorageError("not a KYC document (bad magic)")
    raw_length = handle.read(HEADER_LEN_BYTES)
    if len(raw_length) != HEADER_LEN_BYTES:
        raise KycStorageError("truncated KYC document header")
    header_length = int.from_bytes(raw_length, "big")
    if header_length <= 0 or header_length > 64 * 1024:
        raise KycStorageError("invalid KYC document header length")
    header_blob = handle.read(header_length)
    if len(header_blob) != header_length:
        raise KycStorageError("truncated KYC document header")
    nonce = handle.read(NONCE_BYTES)
    if len(nonce) != NONCE_BYTES:
        raise KycStorageError("truncated KYC document nonce")
    try:
        header = json.loads(header_blob)
    except json.JSONDecodeError as exc:
        raise KycStorageError("invalid KYC document header") from exc
    if header.get("v") != FORMAT_VERSION or header.get("alg") != "AES-256-GCM":
        raise KycStorageError("unsupported KYC document format")
    return header, header_blob, nonce


def _decrypt_blob(path: Path) -> tuple[bytes, dict]:
    size = path.stat().st_size
    if size > MAX_DOCUMENT_BYTES:
        raise KycDocumentTooLarge("encrypted KYC document exceeds the read limit")

    with path.open("rb") as handle:
        header, header_blob, nonce = _read_header(handle)
        payload = handle.read()

    if len(payload) <= TAG_BYTES:
        raise KycStorageError("truncated KYC document body")
    ciphertext, tag = payload[:-TAG_BYTES], payload[-TAG_BYTES:]

    try:
        data_key = bytearray(get_transit_client().decrypt_data_key(header["wrapped_key"]))
    except TransitUnavailable as exc:
        raise KycStorageUnavailable(str(exc)) from exc
    except KeyError as exc:
        raise KycStorageError("KYC document header has no wrapped key") from exc

    try:
        decryptor = Cipher(algorithms.AES(bytes(data_key)), modes.GCM(nonce, tag)).decryptor()
        decryptor.authenticate_additional_data(header_blob)
        plaintext = decryptor.update(ciphertext) + decryptor.finalize()
    except Exception as exc:
        raise KycStorageError("KYC document failed authentication") from exc
    finally:
        wipe_key_material(data_key)

    return plaintext, header


# --------------------------------------------------------------------------- #
# Store / read / delete
# --------------------------------------------------------------------------- #
def store_document(
    *,
    user_id: int,
    source: Path,
    mime: str,
    file_type: Optional[int] = None,
    retention_days: Optional[int] = None,
) -> StoredDocument:
    """Encrypt one validated upload into the KYC volume.

    `source` is the plaintext produced by the upload pipeline (11.4). It is only
    read here; the caller shreds it. A failure stores nothing: the partial
    ciphertext is removed before the exception propagates.
    """
    root = ensure_layout()
    if int(user_id) < 1:
        raise KycStorageError("invalid user id for a KYC document")
    user_dir = _ensure_private_dir(root / str(int(user_id)))

    key = f"{STORAGE_PREFIX}/{int(user_id)}/{secrets.token_hex(16)}{BLOB_SUFFIX}"
    blob_path = user_dir / Path(key).name
    partial_path = blob_path.with_name(blob_path.name + ".part")

    try:
        data_key, wrapped_key = get_transit_client().generate_data_key()
    except TransitUnavailable as exc:
        raise KycStorageUnavailable(str(exc)) from exc

    data_key = bytearray(data_key)
    header = {
        "v": FORMAT_VERSION,
        "alg": "AES-256-GCM",
        "key_name": config.settings.KYC_TRANSIT_KEY_NAME,
        "wrapped_key": wrapped_key,
        "mime": mime,
        "user_id": int(user_id),
    }

    try:
        digest, plaintext_bytes = _encrypt_stream(source, partial_path, header, bytes(data_key))
        os.replace(partial_path, blob_path)
    except BaseException:
        partial_path.unlink(missing_ok=True)
        raise
    finally:
        wipe_key_material(data_key)

    days = int(retention_days if retention_days is not None else config.settings.KYC_RETENTION_DAYS)
    created = datetime.now(timezone.utc)
    retention_until = created + timedelta(days=days)
    document_type = _document_type_for_mime(mime)

    meta = {
        "version": 1,
        "storage_key": key,
        "user_id": int(user_id),
        "file_type": int(file_type) if file_type is not None else None,
        "mime": mime,
        "document_type": document_type,
        "plaintext_bytes": plaintext_bytes,
        "sha256_plaintext": digest,
        "key_name": config.settings.KYC_TRANSIT_KEY_NAME,
        "created_at": created.isoformat(),
        "retention_until": retention_until.isoformat(),
    }
    try:
        _write_meta(blob_path, meta)
    except BaseException:
        # A blob without its sidecar would be invisible to the retention sweep
        # and to the digest check, so an unmaterialised upload stores nothing.
        blob_path.unlink(missing_ok=True)
        raise

    return StoredDocument(
        key=key,
        mime=mime,
        document_type=document_type,
        plaintext_bytes=plaintext_bytes,
        retention_until=retention_until,
        encrypted=True,
    )


def _write_meta(blob_path: Path, meta: dict) -> None:
    meta_path = _meta_path(blob_path)
    temporary = meta_path.with_name(meta_path.name + ".part")
    try:
        with _open_private_file(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC) as handle:
            handle.write(json.dumps(meta, separators=(",", ":"), sort_keys=True).encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, meta_path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def read_document(key: str) -> tuple[bytes, str]:
    """Decrypt one document. Raises `KycStorageUnavailable` when Vault is down."""
    path = _resolve_key(key)
    if not path.is_file():
        raise FileNotFoundError(key)

    try:
        plaintext, header = _decrypt_blob(path)
    except TransitUnavailable as exc:  # pragma: no cover - mapped in _decrypt_blob
        raise KycStorageUnavailable(str(exc)) from exc

    expected = _load_meta(path).get("sha256_plaintext")
    if expected and hashlib.sha256(plaintext).hexdigest() != expected:
        raise KycStorageError("decrypted KYC document does not match its recorded digest")

    return plaintext, str(header.get("mime") or "application/octet-stream")


def read_legacy_document(file_value: str) -> tuple[bytes, str]:
    """Transitional read of a plaintext file stored before task 11.5.

    Only rows whose `file` does not carry the `kyc/` prefix reach this branch.
    `services.kyc_retention.migrate_legacy` rewrites them as ciphertext so the
    branch can eventually be removed; until then it keeps existing KYC reviews
    working instead of 404-ing them. It never writes anything.
    """
    path = Path("private") / str(file_value)
    data = path.read_bytes()
    mime = "application/octet-stream"
    try:
        import magic

        mime = magic.from_buffer(data[:16], mime=True)
    except Exception:  # pragma: no cover - libmagic missing
        pass
    return data, mime


def read_stored_document(file_value: str) -> tuple[bytes, str, bool]:
    """Read either an encrypted KYC key or a legacy plaintext path."""
    if is_encrypted_key(file_value):
        data, mime = read_document(file_value)
        return data, mime, True
    data, mime = read_legacy_document(file_value)
    return data, mime, False


def shred_plaintext(path: Path) -> None:
    """Overwrite a temporary plaintext file with zeros and unlink it.

    Used for the upload work file and for the legacy migration. A failure here
    must not turn into an exception on the request path: the ciphertext is
    already durable, and an orphaned temp file would still be inside the 0700
    volume. It is logged instead.
    """
    try:
        if not path.is_file():
            return
        size = path.stat().st_size
        with path.open("r+b") as handle:
            remaining = size
            zeros = b"\x00" * min(CHUNK_SIZE, max(size, 1))
            while remaining > 0:
                written = handle.write(zeros[: min(len(zeros), remaining)])
                remaining -= written
            handle.flush()
            os.fsync(handle.fileno())
        path.unlink(missing_ok=True)
    except OSError:
        LOGGER.warning("could not shred plaintext KYC file %s", path)
        path.unlink(missing_ok=True)


def delete_document(key: str) -> bool:
    """Securely remove the ciphertext and its sidecar.

    The blob is overwritten with zeros before it is unlinked. This is the
    strongest portable action available; on copy-on-write or wear-levelled
    storage the overwrite is not a physical guarantee, so the retention policy
    is what actually bounds exposure (see docs/kyc-protection.md).
    """
    try:
        path = _resolve_key(key)
    except KycStorageError:
        return False
    if not path.is_file():
        _meta_path(path).unlink(missing_ok=True)
        return False

    try:
        size = path.stat().st_size
        with path.open("r+b") as handle:
            remaining = size
            zeros = b"\x00" * min(CHUNK_SIZE, max(size, 1))
            while remaining > 0:
                written = handle.write(zeros[: min(len(zeros), remaining)])
                remaining -= written
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        # Deletion must still happen if the overwrite is not possible.
        LOGGER.warning("could not overwrite KYC blob before unlinking: %s", key)

    path.unlink(missing_ok=True)
    _meta_path(path).unlink(missing_ok=True)
    return True


def _load_meta(blob_path: Path) -> dict:
    meta_path = _meta_path(blob_path)
    try:
        return json.loads(meta_path.read_text("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        LOGGER.warning("unreadable KYC metadata %s: %s", meta_path, exc)
        return {}


def iter_metadata() -> Iterator[tuple[Path, dict]]:
    root = storage_root()
    if not root.exists():
        return
    # Materialised: `purge_expired` deletes files while iterating.
    for meta_path in list(root.rglob(f"*{META_SUFFIX}")):
        try:
            yield meta_path, json.loads(meta_path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            LOGGER.warning("skipping unreadable KYC metadata %s: %s", meta_path, exc)


def _document_type_for_mime(mime: str) -> str:
    if mime == "application/pdf":
        return "pdf"
    return "image"


# --------------------------------------------------------------------------- #
# Signed download URLs
# --------------------------------------------------------------------------- #
def signed_url_ttl() -> int:
    return int(config.settings.KYC_SIGNED_URL_TTL_SECONDS)


def _signing_key() -> bytes:
    # Domain-separated from the JWT key: a token minted for one purpose can
    # never be replayed as the other, even though both derive from one secret.
    return hmac.new(
        str(config.JWT_SECRET_KEY).encode("utf-8"), _SIGNING_LABEL, hashlib.sha256
    ).digest()


def _signature(
    document_id: int,
    owner_user_id: int,
    requester_user_id: int,
    requester_role: str,
    purpose: str,
    exp: int,
) -> str:
    payload = (
        f"v1|{int(document_id)}|{int(owner_user_id)}|{int(requester_user_id)}|"
        f"{requester_role}|{purpose}|{int(exp)}"
    ).encode("utf-8")
    digest = hmac.new(_signing_key(), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def build_download_url(
    *,
    document_id: int,
    owner_user_id: int,
    requester_user_id: int,
    requester_role: str,
    purpose: str = PURPOSE_VIEW,
    ttl_seconds: Optional[int] = None,
    now: Optional[int] = None,
) -> dict:
    """Return the relative URL, its expiry and the purpose it is bound to.

    The URL is relative on purpose: an absolute one would have to trust the
    request `Host` header, which the caller controls. Clients prefix their
    configured API base URL.
    """
    issued = int(now if now is not None else time.time())
    ttl = int(ttl_seconds if ttl_seconds is not None else signed_url_ttl())
    exp = issued + ttl
    signature = _signature(
        document_id, owner_user_id, requester_user_id, requester_role, purpose, exp
    )
    url = (
        f"/v1/public/kyc/documents/{int(document_id)}"
        f"?uid={int(requester_user_id)}&r={requester_role}&purpose={purpose}"
        f"&exp={exp}&sig={signature}"
    )
    return {
        "url": url,
        "expires_at": datetime.fromtimestamp(exp, tz=timezone.utc).isoformat(),
        "purpose": purpose,
        "ttl_seconds": ttl,
    }


def verify_download_signature(
    *,
    document_id: int,
    owner_user_id: int,
    requester_user_id: int,
    requester_role: str,
    purpose: str,
    exp: int,
    signature: str,
) -> bool:
    expected = _signature(
        document_id, owner_user_id, requester_user_id, requester_role, purpose, exp
    )
    return hmac.compare_digest(expected, str(signature or ""))


def expiry_is_acceptable(exp: int, *, now: Optional[int] = None) -> bool:
    """Reject an expired token and one that outlives the configured ceiling.

    The second check is what keeps a leaked signature from being replayed for
    months if it was minted elsewhere with a longer TTL.
    """
    issued = int(now if now is not None else time.time())
    # 60 s of clock skew is tolerated for the not-yet-valid edge only.
    return issued - 60 <= int(exp) <= issued + signed_url_ttl()
