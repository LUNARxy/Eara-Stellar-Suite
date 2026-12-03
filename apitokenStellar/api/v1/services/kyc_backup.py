"""Encrypted backups of the KYC volume (OpenSpec task 11.5).

A backup is a tar stream of `KYC_STORAGE_ROOT`, encrypted with a fresh AES-256
key that Vault Transit wraps and stores in the archive header. Copying the
archive off the host therefore yields nothing usable: the data key is only
recoverable through Vault, exactly like the live files. There is no plaintext
backup path.

    uv run python -m api.v1.services.kyc_backup create /backups/kyc-2026-12-02.kycbak
    uv run python -m api.v1.services.kyc_backup restore /backups/kyc-2026-12-02.kycbak

The retention story is a pair of operations, not one: an archive is immutable,
so the purge cannot rewrite it. Backups expire on their own schedule and a
restore is followed by `kyc_retention purge`, which removes documents already
past retention. Both steps are in docs/kyc-protection.md.

Format:

    MAGIC (8 bytes, b"EARAKYCB1")
    header_len (4 bytes, big-endian)
    header     (JSON, authenticated as AES-GCM additional data)
    nonce      (12 bytes)
    ciphertext (tar stream)
    tag        (16 bytes, AES-256-GCM)
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Optional

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

import config
from api.v1.services import kyc_storage
from vault.transit import TransitUnavailable, get_transit_client

LOGGER = logging.getLogger("eara.kyc.backup")

MAGIC = b"EARAKYCB1"
FORMAT_VERSION = 1
NONCE_BYTES = 12
TAG_BYTES = 16
CHUNK_SIZE = 1024 * 1024


class BackupError(Exception):
    pass


class _EncryptingWriter:
    """Minimal file-like sink so tarfile can stream into AES-GCM."""

    def __init__(self, handle, data_key: bytes, nonce: bytes, aad: bytes):
        self._handle = handle
        self._encryptor = Cipher(algorithms.AES(data_key), modes.GCM(nonce)).encryptor()
        self._encryptor.authenticate_additional_data(aad)

    def write(self, data: bytes) -> int:
        self._handle.write(self._encryptor.update(data))
        return len(data)

    def finalize(self) -> None:
        self._handle.write(self._encryptor.finalize())
        self._handle.write(self._encryptor.tag)


def create_backup(destination: Path) -> dict:
    root = kyc_storage.storage_root()
    if not root.is_dir():
        raise BackupError(f"KYC storage root '{root}' does not exist")

    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")

    try:
        data_key, wrapped_key = get_transit_client().generate_data_key()
    except TransitUnavailable as exc:
        raise BackupError(str(exc)) from exc

    data_key = bytearray(data_key)
    nonce = os.urandom(NONCE_BYTES)
    header = {
        "v": FORMAT_VERSION,
        "alg": "AES-256-GCM",
        "key_name": config.settings.KYC_TRANSIT_KEY_NAME,
        "wrapped_key": wrapped_key,
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": str(root),
    }
    header_blob = json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")

    files = 0
    try:
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(MAGIC)
            handle.write(len(header_blob).to_bytes(4, "big"))
            handle.write(header_blob)
            handle.write(nonce)

            writer = _EncryptingWriter(handle, bytes(data_key), nonce, header_blob)
            with tarfile.open(fileobj=writer, mode="w|") as archive:
                for path in sorted(root.rglob("*")):
                    if not path.is_file():
                        continue
                    archive.add(path, arcname=str(path.relative_to(root)), recursive=False)
                    files += 1
            writer.finalize()
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(partial, target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    finally:
        kyc_storage.wipe_key_material(data_key)

    return {
        "path": str(target),
        "files": files,
        "bytes": target.stat().st_size,
        "created_at": header["created_at"],
    }


def restore_backup(archive_path: Path, destination: Path, *, overwrite: bool = False) -> dict:
    source = Path(archive_path)
    target = kyc_storage._ensure_private_dir(Path(destination))

    with source.open("rb") as handle:
        if handle.read(len(MAGIC)) != MAGIC:
            raise BackupError("not a KYC backup (bad magic)")
        raw_length = handle.read(4)
        header_length = int.from_bytes(raw_length, "big")
        if header_length <= 0 or header_length > 64 * 1024:
            raise BackupError("invalid backup header length")
        header_blob = handle.read(header_length)
        if len(header_blob) != header_length:
            raise BackupError("truncated backup header")
        header = json.loads(header_blob)
        nonce = base64.b64decode(header.get("nonce", ""))
        if len(nonce) != NONCE_BYTES:
            raise BackupError("invalid backup nonce")
        # The nonce is also stored inline (duplicated in the header so the
        # header is self-describing); skip the inline copy before the payload.
        if handle.read(NONCE_BYTES) != nonce:
            raise BackupError("backup nonce does not match its header")
        payload = handle.read()

    if len(payload) <= TAG_BYTES:
        raise BackupError("truncated backup body")
    ciphertext, tag = payload[:-TAG_BYTES], payload[-TAG_BYTES:]

    try:
        data_key = bytearray(get_transit_client().decrypt_data_key(header["wrapped_key"]))
    except TransitUnavailable as exc:
        raise BackupError(str(exc)) from exc
    except KeyError as exc:
        raise BackupError("backup header has no wrapped key") from exc

    try:
        decryptor = Cipher(algorithms.AES(bytes(data_key)), modes.GCM(nonce, tag)).decryptor()
        decryptor.authenticate_additional_data(header_blob)
        plaintext = decryptor.update(ciphertext) + decryptor.finalize()
    except Exception as exc:
        raise BackupError("backup failed authentication") from exc
    finally:
        kyc_storage.wipe_key_material(data_key)

    restored = 0
    fd, temporary_name = tempfile.mkstemp(prefix="eara-kyc-restore-", suffix=".tar")
    try:
        with os.fdopen(fd, "wb") as temporary:
            temporary.write(plaintext)
            os.fchmod(temporary.fileno(), 0o600)

        with tarfile.open(temporary_name, "r:") as archive:
            for member in archive.getmembers():
                restored += _extract_member(archive, member, target, overwrite)
    finally:
        Path(temporary_name).unlink(missing_ok=True)

    return {"path": str(target), "files": restored}


def _extract_member(archive: tarfile.TarFile, member: tarfile.TarInfo, target: Path, overwrite: bool) -> int:
    name = member.name
    if member.isdir():
        return 0
    if not member.isfile():
        raise BackupError(f"backup contains unsupported member type: {name}")

    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        raise BackupError(f"backup member escapes the destination: {name}")

    destination = (target / relative).resolve()
    if target.resolve() not in destination.parents:
        raise BackupError(f"backup member escapes the destination: {name}")
    if destination.exists() and not overwrite:
        raise BackupError(f"refusing to overwrite restored file: {name}")

    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(destination.parent, 0o700)
    source = archive.extractfile(member)
    if source is None:
        raise BackupError(f"backup member has no content: {name}")

    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        while True:
            chunk = source.read(CHUNK_SIZE)
            if not chunk:
                break
            handle.write(chunk)
    return 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Encrypted KYC backups")
    subparsers = parser.add_subparsers(dest="command", required=True)

    create = subparsers.add_parser("create")
    create.add_argument("destination")
    create.add_argument("--json", action="store_true", dest="as_json")

    restore = subparsers.add_parser("restore")
    restore.add_argument("archive")
    restore.add_argument("destination")
    restore.add_argument("--overwrite", action="store_true")
    restore.add_argument("--json", action="store_true", dest="as_json")

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if args.command == "create":
        result = create_backup(Path(args.destination))
    else:
        result = restore_backup(
            Path(args.archive), Path(args.destination), overwrite=args.overwrite
        )

    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        print(" ".join(f"{key}={value}" for key, value in result.items()))
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI
    sys.exit(main())
