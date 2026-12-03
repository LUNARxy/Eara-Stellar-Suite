"""Pluggable antivirus hook for uploads (OpenSpec `security-hardening` 11.6).

Signature- and magic-byte checks tell you what a file *claims* to be; they say
nothing about whether its bytes are malicious. This module is the seam where a
real scanner is attached, and it is a seam on purpose: this stack has no scanner
it can assume, so the default is *no scan*, and enabling one is an explicit
deployment decision.

## Configuration

* `ANTIVIRUS_COMMAND` — the scanner command line, e.g.
  `clamdscan --no-summary --infected`. It is split with `shlex` and the path of
  the file is appended as the last argument; no shell is involved. Empty means
  "not configured".
* `ANTIVIRUS_TIMEOUT_SECONDS` — wall clock per file.
* `ANTIVIRUS_REQUIRED` — refuse uploads when no scanner is configured.

Exit codes follow `clamscan`/`clamdscan`: `0` clean, `1` infected, anything else
is a scanner failure. A scanner that is missing, times out, crashes or answers
outside that contract is a **failure, not a pass**: the upload is refused with
`503` rather than stored unscanned.

An alternative scanner can be plugged in code with `register_scanner(...)`: any
callable that takes a path and returns `ScanResult`, raising `ScanRejected` for
an infected file and `ScanUnavailable` when it cannot decide.

## When the hook is mandatory

Scanners are required wherever investor-uploaded documents leave the trust
boundary of the operator's own workstation — that is, every deployment with
`ENVIRONMENT` set to `test` or `production`, and any local stack that is shared
or reachable from another host. There the deployment must set both
`ANTIVIRUS_COMMAND` and `ANTIVIRUS_REQUIRED=true`; with `ANTIVIRUS_REQUIRED=true`
and no command the API refuses uploads instead of silently accepting them.
Production additionally refuses to start without both (see
`config.Settings.require_antivirus_in_production`). Local single-developer work
may leave both empty, because a missing scanner still fails closed when it is
declared required. See `docs/uploads.md`.
"""

from __future__ import annotations

import shlex
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from fastapi import HTTPException
from starlette import status

REJECTED_DETAIL = "server.Upload rejected by the antivirus scan"
UNAVAILABLE_DETAIL = "server.Antivirus scan unavailable"
NOT_CONFIGURED_DETAIL = "server.Antivirus scanning is required but not configured"


@dataclass(frozen=True)
class ScanResult:
    clean: bool
    signature: Optional[str] = None
    reason: Optional[str] = None


class ScanRejected(Exception):
    """The scanner identified the file as malicious."""

    def __init__(self, signature: str = ""):
        self.signature = signature
        super().__init__(signature or "malware detected")


class ScanUnavailable(Exception):
    """The scanner could not produce a verdict."""


@dataclass(frozen=True)
class CommandScanner:
    """Run an external scanner binary over one file.

    The command is a list, never a string with a shell: the configured value is
    split once and the file path is appended, so a filename cannot inject
    arguments and a misconfigured command cannot run shell syntax.
    """

    command: List[str]
    timeout_seconds: float = 60.0

    def __call__(self, path) -> ScanResult:
        if not self.command:
            raise ScanUnavailable("empty antivirus command")
        argv = [*self.command, str(path)]
        try:
            completed = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                check=False,
            )
        except FileNotFoundError as exc:
            raise ScanUnavailable(f"scanner binary not found: {exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise ScanUnavailable(
                f"scanner exceeded {self.timeout_seconds}s"
            ) from exc
        except OSError as exc:
            raise ScanUnavailable(str(exc)) from exc

        output = (completed.stdout or "") + (completed.stderr or "")
        if completed.returncode == 0:
            return ScanResult(clean=True, reason=output.strip()[:200] or None)
        if completed.returncode == 1:
            signature = _infected_name(output)
            raise ScanRejected(signature)
        raise ScanUnavailable(
            f"scanner exited with {completed.returncode}: {output.strip()[:200]}"
        )


def _infected_name(output: str) -> str:
    """Extract the signature from clamscan's `path: Name FOUND` line."""
    for line in output.splitlines():
        line = line.strip()
        if line.endswith("FOUND"):
            body = line[: -len("FOUND")].rstrip()
            if ":" in body:
                body = body.split(":", 1)[1].strip()
            return body or "unknown"
    return "unknown"


_scanner: Optional[Callable[[Path], ScanResult]] = None
_scanner_lock = threading.Lock()


def register_scanner(scanner: Optional[Callable[[Path], ScanResult]]) -> None:
    """Install (or clear, with `None`) the in-process scanner.

    Takes precedence over `ANTIVIRUS_COMMAND`, which keeps the hook pluggable
    for an in-process library scanner and lets tests record invocations.
    """
    global _scanner
    with _scanner_lock:
        _scanner = scanner


def reset_scanner() -> None:
    register_scanner(None)


def configured_scanner() -> Optional[Callable[[Path], ScanResult]]:
    """The active scanner, or `None` when uploading is intentionally unscanned."""
    with _scanner_lock:
        if _scanner is not None:
            return _scanner

    import config

    command = shlex.split(str(config.settings.ANTIVIRUS_COMMAND or ""))
    if not command:
        return None
    return CommandScanner(
        command=command,
        timeout_seconds=float(config.settings.ANTIVIRUS_TIMEOUT_SECONDS),
    )


def scan_upload(path) -> Optional[ScanResult]:
    """Scan one uploaded file. Raises `HTTPException` to block it.

    * no scanner configured, not required -> `None` (nothing scanned)
    * no scanner configured, required     -> `503` (fail closed)
    * infected                            -> `422`
    * scanner failure / timeout / missing -> `503` (fail closed)
    """
    scanner = configured_scanner()
    if scanner is None:
        import config

        if bool(config.settings.ANTIVIRUS_REQUIRED):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=NOT_CONFIGURED_DETAIL,
            )
        return None

    try:
        result = scanner(Path(path))
    except ScanRejected as exc:
        # The signature goes to the caller's log via the audit trail, never to
        # the client: an uploader must not learn which engine or rule caught it.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=REJECTED_DETAIL,
        ) from exc
    except ScanUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=UNAVAILABLE_DETAIL,
        ) from exc
    except Exception as exc:  # noqa: BLE001 - a broken hook must not pass a file
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=UNAVAILABLE_DETAIL,
        ) from exc

    if result is None or not result.clean:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=REJECTED_DETAIL,
        )
    return result
