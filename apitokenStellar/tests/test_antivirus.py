"""Antivirus hook for uploads (OpenSpec `security-hardening` 11.6).

The hook has to be *invoked* when configured and *fail closed* when it cannot
produce a verdict. Both are asserted through the real upload path
(`base_files._create_file_in_folder`), not just against the module, because the
finding was that no scanner was wired in at all.

The `CommandScanner` tests use `sys.executable` with `sys.exit(N)` as a stand-in
for `clamscan`'s exit contract (0 clean, 1 infected, anything else broken); no
antivirus binary is required for the suite.
"""

from __future__ import annotations

import shlex
import sys
from io import BytesIO

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image

import config
from api.v1.base import base_files
from api.v1.services import antivirus, pdf_inspector


def _png(size=(12, 12)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, (0, 128, 0)).save(buffer, "PNG")
    return buffer.getvalue()


def _upload(data: bytes, filename: str = "photo.png") -> UploadFile:
    return UploadFile(filename=filename, file=BytesIO(data), size=len(data))


@pytest.fixture(autouse=True)
def _clean_scanner(monkeypatch):
    """Every test starts and ends with no scanner and no command configured."""
    monkeypatch.setattr(config.settings, "ANTIVIRUS_COMMAND", "")
    monkeypatch.setattr(config.settings, "ANTIVIRUS_REQUIRED", False)
    antivirus.reset_scanner()
    yield
    antivirus.reset_scanner()


@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _store(upload_dir):
    return base_files._create_file_in_folder(
        uploaded_file=_upload(_png()),
        my_folder="upload_files/tests",
        valid_file_type="image",
        name="profile",
    )


def _stored_files(upload_dir):
    return [path for path in (upload_dir / "public").rglob("*") if path.is_file()]


# --------------------------------------------------------------------------- #
# Invocation
# --------------------------------------------------------------------------- #
def test_hook_is_invoked_on_upload_when_configured(upload_dir):
    seen = []

    def scanner(path):
        seen.append(str(path))
        return antivirus.ScanResult(clean=True)

    antivirus.register_scanner(scanner)

    name = _store(upload_dir)

    assert len(seen) == 1, "the configured scanner must run exactly once"
    assert seen[0].endswith(".part"), "the scan must happen before the file is published"
    assert (upload_dir / "public" / "upload_files" / "tests" / name).is_file()


def test_hook_does_not_run_when_not_configured(upload_dir):
    name = _store(upload_dir)

    assert (upload_dir / "public" / "upload_files" / "tests" / name).is_file()


# --------------------------------------------------------------------------- #
# Fail closed
# --------------------------------------------------------------------------- #
def test_infected_file_is_blocked_and_removed(upload_dir):
    def scanner(path):
        raise antivirus.ScanRejected("Eicar-Test-Signature")

    antivirus.register_scanner(scanner)

    with pytest.raises(HTTPException) as error:
        _store(upload_dir)

    assert error.value.status_code == 422
    assert error.value.detail == antivirus.REJECTED_DETAIL
    assert _stored_files(upload_dir) == []


def test_scanner_failure_blocks_the_file(upload_dir):
    def scanner(path):
        raise antivirus.ScanUnavailable("daemon unreachable")

    antivirus.register_scanner(scanner)

    with pytest.raises(HTTPException) as error:
        _store(upload_dir)

    assert error.value.status_code == 503
    assert error.value.detail == antivirus.UNAVAILABLE_DETAIL
    assert _stored_files(upload_dir) == []


def test_unexpected_scanner_error_blocks_the_file(upload_dir):
    def scanner(path):
        raise RuntimeError("a bug in a plugin must not pass a file")

    antivirus.register_scanner(scanner)

    with pytest.raises(HTTPException) as error:
        _store(upload_dir)

    assert error.value.status_code == 503
    assert _stored_files(upload_dir) == []


def test_scan_result_without_verdict_blocks_the_file(upload_dir):
    antivirus.register_scanner(lambda path: antivirus.ScanResult(clean=False))

    with pytest.raises(HTTPException) as error:
        _store(upload_dir)

    assert error.value.status_code == 422
    assert _stored_files(upload_dir) == []


def test_required_without_scanner_blocks_the_file(upload_dir, monkeypatch):
    monkeypatch.setattr(config.settings, "ANTIVIRUS_REQUIRED", True)

    with pytest.raises(HTTPException) as error:
        _store(upload_dir)

    assert error.value.status_code == 503
    assert error.value.detail == antivirus.NOT_CONFIGURED_DETAIL
    assert _stored_files(upload_dir) == []


# --------------------------------------------------------------------------- #
# Command scanner exit contract
# --------------------------------------------------------------------------- #
def _command_scanner(exit_code: int) -> antivirus.CommandScanner:
    command = shlex.split(f"{sys.executable} -c 'import sys; sys.exit({exit_code})'")
    return antivirus.CommandScanner(command=command, timeout_seconds=10)


def test_command_scanner_clean_exit(tmp_path):
    path = tmp_path / "file.bin"
    path.write_bytes(b"clean")

    assert _command_scanner(0)(path).clean is True


def test_command_scanner_infected_exit(tmp_path):
    path = tmp_path / "file.bin"
    path.write_bytes(b"clean")

    with pytest.raises(antivirus.ScanRejected):
        _command_scanner(1)(path)


def test_command_scanner_error_exit_is_unavailable(tmp_path):
    path = tmp_path / "file.bin"
    path.write_bytes(b"clean")

    with pytest.raises(antivirus.ScanUnavailable):
        _command_scanner(9)(path)


def test_command_scanner_missing_binary_is_unavailable(tmp_path):
    path = tmp_path / "file.bin"
    path.write_bytes(b"clean")
    scanner = antivirus.CommandScanner(
        command=["/definitely/not/a/scanner"], timeout_seconds=10
    )

    with pytest.raises(antivirus.ScanUnavailable):
        scanner(path)


def test_command_from_settings_is_used(upload_dir, monkeypatch):
    monkeypatch.setattr(
        config.settings,
        "ANTIVIRUS_COMMAND",
        f"{sys.executable} -c 'import sys; sys.exit(1)'",
    )

    with pytest.raises(HTTPException) as error:
        _store(upload_dir)

    assert error.value.status_code == 422
    assert _stored_files(upload_dir) == []


def test_pdf_is_scanned_before_it_reaches_the_inspector(upload_dir, monkeypatch):
    """Order matters: a malicious file must not be handed to poppler."""
    calls = []

    def scanner(path):
        calls.append("scan")
        raise antivirus.ScanRejected("Eicar-Test-Signature")

    def inspector(path):  # pragma: no cover - must not be reached
        calls.append("inspect")
        return None

    antivirus.register_scanner(scanner)
    monkeypatch.setattr(pdf_inspector, "validate_pdf_path", inspector)

    with pytest.raises(HTTPException):
        base_files._create_file_in_folder(
            uploaded_file=_upload(b"%PDF-1.7\n%fake\n", "kyc.pdf"),
            my_folder="upload_files/tests",
            valid_file_type="document",
            is_private=True,
            name="document",
        )

    assert calls == ["scan"]
