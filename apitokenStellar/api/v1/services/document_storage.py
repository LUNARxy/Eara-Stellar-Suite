"""Encrypted, audited storage for non-KYC investor documents.

The `data-protection` requirement covers every investor-supplied file, not only
the KYC set. This module is the equivalent of `services/kyc_storage.py` for the
two remaining plaintext stores identified in D-05:

* fiat payment proofs (`invest_order.proof_file`);
* supporting documents (`users_documents_others`).

## On-disk format

    MAGIC (8 bytes, b"EARADOC1")
    header_len (4 bytes, big-endian)
    header     (JSON, authenticated as AES-GCM additional data)
    nonce      (12 bytes)
    ciphertext (same length as the plaintext)
    tag        (16 bytes, AES-256-GCM)

The header carries `alg`, `key_name`, the Transit-wrapped data key, the MIME
type, the document kind, the owner, the optional binding (the order id for a
payment proof) and the storage key itself. The header is the GCM additional
authenticated data, and `read_document` re-checks the storage key, kind, owner
and binding after decryption. Copying a blob to a different key path, editing
the header or pointing one order's row at another order's file therefore fails
closed instead of silently serving the wrong document.

The sidecar `<file>.meta` holds the digest and display metadata. It contains no
document content and no key material.

## Invariants

* Nothing is written under `public/`. The root defaults to `private/documents`
  and every directory is `0700`, every file `0600`.
* A plaintext byte exists on disk only inside the upload work directory, and it
  is shredded before the request returns. The bytes that remain are ciphertext.
* When Vault cannot answer, the upload fails and the read fails. There is no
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
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

import config
from vault.transit import TransitClient, TransitUnavailable

LOGGER = logging.getLogger("eara.documents")

MAGIC = b"EARADOC1"
FORMAT_VERSION = 1
HEADER_LEN_BYTES = 4
NONCE_BYTES = 12
TAG_BYTES = 16
CHUNK_SIZE = 1024 * 1024
MAX_DOCUMENT_BYTES = 64 * 1024 * 1024

STORAGE_PREFIX = "documents"
BLOB_SUFFIX = ".doc"
META_SUFFIX = ".meta"

KIND_PAYMENT_PROOF = "payment_proof"
KIND_USER_DOCUMENT = "user_document"
KINDS = (KIND_PAYMENT_PROOF, KIND_USER_DOCUMENT)

PURPOSE_USER_VIEW = "user_document_view"
_SIGNING_LABEL = b"eara-user-document-download-v1"

_DATA_URI = re.compile(r"^data:[^,]*;base64,(?P<payload>.+)$", re.IGNORECASE | re.DOTALL)
_BASE64_ALPHABET = re.compile(r"^[A-Za-z0-9+/=]+$")


class DocumentStorageError(Exception):
    """Storage-layer failure that is not a Vault outage (bad key, tampering)."""


class DocumentStorageUnavailable(Exception):
    """Vault Transit could not protect or unwrap the document."""


class DocumentTooLarge(DocumentStorageError):
    pass


@dataclass(frozen=True)
class StoredDocument:
    key: str
    mime: str
    kind: str
    owner_id: int
    binding_id: Optional[str]
    plaintext_bytes: int
    sha256: str
    encrypted: bool = True


# --------------------------------------------------------------------------- #
# Transit
# --------------------------------------------------------------------------- #
_client: Optional[TransitClient] = None


def get_transit_client() -> TransitClient:
    """Client for the document Transit key.

    Kept separate from `kyc_storage.get_transit_client` so a test or a future
    key rotation can point the two stores at different keys without changing
    the other one. The default is the KYC key because that is the only key the
    API Vault policy is allowed to use (see `docker/vault/policies/api.hcl`).
    """
    global _client
    if _client is None:
        _client = TransitClient(key_name=config.settings.DOCUMENT_TRANSIT_KEY_NAME)
    return _client


def reset_transit_client() -> None:
    global _client
    _client = None


# --------------------------------------------------------------------------- #
# Paths and permissions
# --------------------------------------------------------------------------- #
def storage_root() -> Path:
    return Path(config.settings.DOCUMENT_STORAGE_ROOT)


def _ensure_private_dir(path: Path) -> Path:
    try:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path, 0o700)
    except OSError as exc:
        raise DocumentStorageError(
            f"cannot create or restrict document directory '{path}'"
        ) from exc
    return path


def _open_private_file(path: Path, flags: int):
    fd = os.open(path, flags, 0o600)
    return os.fdopen(fd, "wb")


def ensure_layout() -> Path:
    root = _ensure_private_dir(storage_root())
    _ensure_private_dir(root / ".tmp")
    return root


def is_encrypted_key(file_value: Optional[str]) -> bool:
    return bool(file_value) and str(file_value).startswith(f"{STORAGE_PREFIX}/")


def _resolve_key(
    key: str,
    *,
    expected_kind: Optional[str] = None,
    expected_owner_id: Optional[int] = None,
) -> Path:
    """Map `documents/<kind>/<owner>/<uuid>.doc` to an absolute path.

    The key comes from the database, so it is validated rather than trusted:
    no absolute paths, no `..`, a known kind and the resolved path must stay
    under the root.
    """
    if not is_encrypted_key(key):
        raise DocumentStorageError("not an encrypted document storage key")

    parts = Path(str(key)).parts
    if len(parts) != 4 or parts[0] != STORAGE_PREFIX:
        raise DocumentStorageError("invalid document storage key")
    kind, owner_part, name = parts[1], parts[2], parts[3]
    if kind not in KINDS:
        raise DocumentStorageError("unknown document kind")
    try:
        owner_id = int(owner_part)
    except (TypeError, ValueError) as exc:
        raise DocumentStorageError("invalid document owner in storage key") from exc
    if owner_id < 1 or not name.endswith(BLOB_SUFFIX):
        raise DocumentStorageError("invalid document storage key")
    if expected_kind is not None and kind != expected_kind:
        raise DocumentStorageError("document kind does not match the request")
    if expected_owner_id is not None and owner_id != int(expected_owner_id):
        raise DocumentStorageError("document owner does not match the request")

    root = storage_root().resolve()
    candidate = (root / kind / owner_part / name).resolve()
    if root not in candidate.parents:
        raise DocumentStorageError("document storage key escapes the storage root")
    return candidate


def _meta_path(blob_path: Path) -> Path:
    return blob_path.with_name(blob_path.name + META_SUFFIX)


# --------------------------------------------------------------------------- #
# Encryption primitives
# --------------------------------------------------------------------------- #
def wipe_key_material(buffer: bytearray) -> None:
    for index in range(len(buffer)):
        buffer[index] = 0


def _header_bytes(header: dict) -> bytes:
    return json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _encrypt_stream(
    source: Path, destination: Path, header: dict, data_key: bytes
) -> tuple[str, int]:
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
        raise DocumentStorageError("not an encrypted document (bad magic)")
    raw_length = handle.read(HEADER_LEN_BYTES)
    if len(raw_length) != HEADER_LEN_BYTES:
        raise DocumentStorageError("truncated document header")
    header_length = int.from_bytes(raw_length, "big")
    if header_length <= 0 or header_length > 64 * 1024:
        raise DocumentStorageError("invalid document header length")
    header_blob = handle.read(header_length)
    if len(header_blob) != header_length:
        raise DocumentStorageError("truncated document header")
    nonce = handle.read(NONCE_BYTES)
    if len(nonce) != NONCE_BYTES:
        raise DocumentStorageError("truncated document nonce")
    try:
        header = json.loads(header_blob)
    except json.JSONDecodeError as exc:
        raise DocumentStorageError("invalid document header") from exc
    if header.get("v") != FORMAT_VERSION or header.get("alg") != "AES-256-GCM":
        raise DocumentStorageError("unsupported document format")
    return header, header_blob, nonce


def _decrypt_blob(path: Path) -> tuple[bytes, dict]:
    size = path.stat().st_size
    if size > MAX_DOCUMENT_BYTES:
        raise DocumentTooLarge("encrypted document exceeds the read limit")

    with path.open("rb") as handle:
        header, header_blob, nonce = _read_header(handle)
        payload = handle.read()

    if len(payload) <= TAG_BYTES:
        raise DocumentStorageError("truncated document body")
    ciphertext, tag = payload[:-TAG_BYTES], payload[-TAG_BYTES:]

    try:
        data_key = bytearray(get_transit_client().decrypt_data_key(header["wrapped_key"]))
    except TransitUnavailable as exc:
        raise DocumentStorageUnavailable(str(exc)) from exc
    except KeyError as exc:
        raise DocumentStorageError("document header has no wrapped key") from exc

    try:
        decryptor = Cipher(algorithms.AES(bytes(data_key)), modes.GCM(nonce, tag)).decryptor()
        decryptor.authenticate_additional_data(header_blob)
        plaintext = decryptor.update(ciphertext) + decryptor.finalize()
    except Exception as exc:
        raise DocumentStorageError("document failed authentication") from exc
    finally:
        wipe_key_material(data_key)

    return plaintext, header


# --------------------------------------------------------------------------- #
# Store / read / delete
# --------------------------------------------------------------------------- #
def store_document(
    *,
    kind: str,
    owner_id: int,
    source: Path,
    mime: str,
    binding_id: Optional[str] = None,
) -> StoredDocument:
    """Encrypt one validated upload under the document root.

    `source` is the plaintext produced by the upload pipeline. It is only read
    here; the caller shreds it. A failure stores nothing: the partial ciphertext
    is removed before the exception propagates.
    """
    if kind not in KINDS:
        raise DocumentStorageError("unknown document kind")
    owner = int(owner_id)
    if owner < 1:
        raise DocumentStorageError("invalid owner id for a document")
    binding = str(binding_id) if binding_id is not None else None
    if binding is not None and (len(binding) > 100 or "/" in binding or "\\" in binding):
        raise DocumentStorageError("invalid document binding id")

    root = ensure_layout()
    kind_dir = _ensure_private_dir(root / kind)
    owner_dir = _ensure_private_dir(kind_dir / str(owner))

    key = f"{STORAGE_PREFIX}/{kind}/{owner}/{secrets.token_hex(16)}{BLOB_SUFFIX}"
    blob_path = owner_dir / Path(key).name
    partial_path = blob_path.with_name(blob_path.name + ".part")

    try:
        data_key, wrapped_key = get_transit_client().generate_data_key()
    except TransitUnavailable as exc:
        raise DocumentStorageUnavailable(str(exc)) from exc

    data_key = bytearray(data_key)
    header = {
        "v": FORMAT_VERSION,
        "alg": "AES-256-GCM",
        "key_name": config.settings.DOCUMENT_TRANSIT_KEY_NAME,
        "wrapped_key": wrapped_key,
        "mime": mime,
        "kind": kind,
        "owner_id": owner,
        "binding_id": binding,
        "storage_key": key,
    }

    try:
        digest, plaintext_bytes = _encrypt_stream(
            source, partial_path, header, bytes(data_key)
        )
        os.replace(partial_path, blob_path)
    except BaseException:
        partial_path.unlink(missing_ok=True)
        raise
    finally:
        wipe_key_material(data_key)

    meta = {
        "version": 1,
        "storage_key": key,
        "kind": kind,
        "owner_id": owner,
        "binding_id": binding,
        "mime": mime,
        "plaintext_bytes": plaintext_bytes,
        "sha256_plaintext": digest,
        "key_name": config.settings.DOCUMENT_TRANSIT_KEY_NAME,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        _write_meta(blob_path, meta)
    except BaseException:
        blob_path.unlink(missing_ok=True)
        raise

    return StoredDocument(
        key=key,
        mime=mime,
        kind=kind,
        owner_id=owner,
        binding_id=binding,
        plaintext_bytes=plaintext_bytes,
        sha256=digest,
    )


def _write_meta(blob_path: Path, meta: dict) -> None:
    meta_path = _meta_path(blob_path)
    temporary = meta_path.with_name(meta_path.name + ".part")
    try:
        with _open_private_file(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        ) as handle:
            handle.write(
                json.dumps(meta, separators=(",", ":"), sort_keys=True).encode("utf-8")
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, meta_path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def read_document(
    key: str,
    *,
    expected_kind: Optional[str] = None,
    expected_owner_id: Optional[int] = None,
    expected_binding_id: Optional[str] = None,
) -> tuple[bytes, str, dict]:
    """Decrypt one document and verify its authenticated metadata."""
    path = _resolve_key(
        key, expected_kind=expected_kind, expected_owner_id=expected_owner_id
    )
    if not path.is_file():
        raise FileNotFoundError(key)

    plaintext, header = _decrypt_blob(path)

    # The header is authenticated, so these comparisons cannot be influenced by
    # an attacker who edits the file; they catch a row that points at the wrong
    # document (a copied blob, a swapped order id) before it is served.
    if str(header.get("storage_key") or "") != str(key):
        raise DocumentStorageError("document does not belong to this storage key")
    if expected_kind is not None and header.get("kind") != expected_kind:
        raise DocumentStorageError("document kind does not match the request")
    if expected_owner_id is not None and int(header.get("owner_id") or 0) != int(
        expected_owner_id
    ):
        raise DocumentStorageError("document owner does not match the request")
    if expected_binding_id is not None and str(header.get("binding_id") or "") != str(
        expected_binding_id
    ):
        raise DocumentStorageError("document binding does not match the request")

    meta = _load_meta(path)
    expected_digest = meta.get("sha256_plaintext")
    if expected_digest and hashlib.sha256(plaintext).hexdigest() != expected_digest:
        raise DocumentStorageError(
            "decrypted document does not match its recorded digest"
        )

    return plaintext, str(header.get("mime") or "application/octet-stream"), meta


def _load_meta(blob_path: Path) -> dict:
    meta_path = _meta_path(blob_path)
    try:
        return json.loads(meta_path.read_text("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        LOGGER.warning("unreadable document metadata %s: %s", meta_path, exc)
        return {}


def shred_plaintext(path: Path) -> None:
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
        LOGGER.warning("could not shred plaintext document %s", path)
        path.unlink(missing_ok=True)


def delete_document(key: str) -> bool:
    try:
        path = _resolve_key(key)
    except DocumentStorageError:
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
        LOGGER.warning("could not overwrite document blob before unlinking: %s", key)

    path.unlink(missing_ok=True)
    _meta_path(path).unlink(missing_ok=True)
    return True


# --------------------------------------------------------------------------- #
# Legacy plaintext support
# --------------------------------------------------------------------------- #
def _legacy_path(file_value: str) -> Path:
    raw = str(file_value or "").lstrip("/")
    if raw.startswith("private/"):
        raw = raw[len("private/") :]
    root = Path("private").resolve()
    candidate = (root / raw).resolve()
    if root not in candidate.parents:
        raise DocumentStorageError("legacy document path escapes the private root")
    return candidate


def decode_legacy_base64(file_value: Optional[str]) -> Optional[bytes]:
    """Decode a legacy row that stored the document inline instead of a path.

    Returns `None` when the value is not base64 (a relative path, an empty
    value, a malformed blob). Both the raw form and a `data:` URI are accepted.
    """
    text = str(file_value or "").strip()
    if not text:
        return None

    match = _DATA_URI.match(text)
    if match:
        text = match.group("payload").strip()
    elif "/" in text and "." in text:
        # A filesystem path has an extension and a separator; base64 has no dot.
        return None

    compact = "".join(text.split())
    if len(compact) < 32:
        return None
    remainder = len(compact) % 4
    if remainder == 2:
        compact += "=="
    elif remainder == 3:
        compact += "="
    elif remainder != 0:
        return None
    if not _BASE64_ALPHABET.match(compact):
        return None

    try:
        data = base64.b64decode(compact, validate=True)
    except Exception:
        return None
    return data or None


def mime_for_bytes(data: bytes, fallback: str = "application/octet-stream") -> str:
    try:
        import magic

        detected = magic.from_buffer(data[:4096], mime=True)
        if detected:
            return str(detected)
    except Exception:  # pragma: no cover - libmagic missing
        pass
    return fallback


def read_legacy_file(file_value: str) -> bytes:
    return _legacy_path(file_value).read_bytes()


def legacy_source_path(file_value: str) -> Path:
    """Path of a legacy plaintext file, validated against the `private/` root."""
    return _legacy_path(file_value)


def read_user_document(
    file_value: str, *, expected_owner_id: Optional[int] = None
) -> tuple[bytes, str, str]:
    """Read a supporting document, encrypted or legacy.

    The third element is `encrypted`, `legacy_file` or `legacy_base64` and is
    what the audit row records, so a reviewer can see which storage form was
    used for a given access.
    """
    if is_encrypted_key(file_value):
        data, mime, _meta = read_document(
            file_value,
            expected_kind=KIND_USER_DOCUMENT,
            expected_owner_id=expected_owner_id,
        )
        return data, mime, "encrypted"

    decoded = decode_legacy_base64(file_value)
    if decoded is not None:
        return decoded, mime_for_bytes(decoded), "legacy_base64"

    data = read_legacy_file(file_value)
    return data, mime_for_bytes(data), "legacy_file"


def read_payment_proof(
    file_value: str, *, owner_id: int, order_id: str
) -> tuple[bytes, str, str]:
    """Read a fiat payment proof, encrypted or legacy plaintext."""
    if is_encrypted_key(file_value):
        data, mime, _meta = read_document(
            file_value,
            expected_kind=KIND_PAYMENT_PROOF,
            expected_owner_id=owner_id,
            expected_binding_id=order_id,
        )
        return data, mime, "encrypted"

    data = read_legacy_file(file_value)
    return data, mime_for_bytes(data), "legacy_file"


# --------------------------------------------------------------------------- #
# Signed download URLs (supporting documents)
# --------------------------------------------------------------------------- #
def signed_url_ttl() -> int:
    return int(config.settings.DOCUMENT_SIGNED_URL_TTL_SECONDS)


def _signing_key() -> bytes:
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
    purpose: str = PURPOSE_USER_VIEW,
    ttl_seconds: Optional[int] = None,
    now: Optional[int] = None,
) -> dict:
    issued = int(now if now is not None else time.time())
    ttl = int(ttl_seconds if ttl_seconds is not None else signed_url_ttl())
    exp = issued + ttl
    signature = _signature(
        document_id, owner_user_id, requester_user_id, requester_role, purpose, exp
    )
    url = (
        f"/v1/public/documents/others/{int(document_id)}"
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
    issued = int(now if now is not None else time.time())
    return issued - 60 <= int(exp) <= issued + signed_url_ttl()
