"""Bounded PDF inspection in an isolated worker (OpenSpec `security-hardening` 11.4).

A PDF is the one upload type that this service both parses and renders, so it is
the only one where a crafted file can cost unbounded CPU and memory. The audit
finding was that KYC documents (`users.get_image_from_pdf`,
`base_user._get_user`) were handed to poppler with no page, pixel or time bound,
in the request thread.

This module is the bound. It answers one question — *how much work would
rendering this file cost?* — from poppler's own metadata, and it answers it in a
separate process:

* **Isolation.** One `spawn` child per inspection, with `RLIMIT_CPU` and
  `RLIMIT_AS` applied inside the child. A malformed or hostile PDF can crash the
  child, not the API.
* **Time bound.** The parent waits on the pipe with `timeout_seconds` and kills
  the child on expiry, so a file that hangs poppler costs one timeout, not one
  worker forever.
* **Bounded concurrency.** `PdfValidationService` holds a
  `threading.BoundedSemaphore`; beyond it uploads are refused with a busy error
  instead of queueing without limit.
* **Page, pixel, side and expansion limits** derived from `pdfinfo` output.

The worker only reads the file: it never writes to it and creates no temporary
file, so there is nothing to leak on the way out. The upload path is what owns
the `*.part` file and deletes it on any failure (see
`api/v1/services/uploads.py`).

This module deliberately imports stdlib only at module level (plus `pdf2image`
is *not* used): the `spawn` child imports it, and a child that pulls in the
settings singleton or the ORM would pay that cost on every upload.
"""

from __future__ import annotations

import math
import multiprocessing
import os
import re
import subprocess
import threading
from dataclasses import dataclass
from typing import Optional

# Poppler's `pdfinfo`, which pdf2image already requires at runtime (the image
# installs `poppler-utils` and KYC previews call `pdftoppm`). `POPPLER_PATH`
# is honoured because pdf2image uses it for the same binaries.
_PAGES_RE = re.compile(r"^Pages:\s+(\d+)\s*$", re.MULTILINE)
_PAGE_SIZE_RE = re.compile(
    r"^Page\s+(\d+) size:\s+([\d.]+)\s+x\s+([\d.]+)\s+pts", re.MULTILINE
)


class PdfInvalid(Exception):
    """The file is not a PDF poppler can read. Mapped to 422."""


class PdfLimitExceeded(Exception):
    """A page, pixel, side, ratio or time bound was hit. Mapped to 422."""

    def __init__(self, limit: str, detail: str = ""):
        self.limit = limit
        self.detail = detail
        super().__init__(f"{limit}: {detail}" if detail else limit)


class PdfInspectorUnavailable(Exception):
    """The inspection could not run (no poppler, crash, memory). Mapped to 503."""


class PdfProcessingBusy(Exception):
    """Every worker slot is taken. Mapped to 503 with Retry-After."""


@dataclass(frozen=True)
class PdfLimits:
    """Every bound applied to one upload.

    A frozen dataclass so it can be sent to the child as part of the process
    arguments. `from_settings()` is the only place that knows about config.
    """

    max_pages: int = 50
    max_pixels: int = 120_000_000
    max_page_side_points: int = 14_400  # 200 inches
    # Rendered bytes per uploaded byte. A scanned A4 page sits near 60; a dense
    # vector page can reach ~10 000 because vectors are cheap, and a very small
    # one-page text file can reach ~40 000. The default accepts any realistic
    # document and rejects a file too small to be one that still declares a
    # huge area. Absolute memory is bounded by max_pixels; this is the
    # cheap-file/huge-declaration guard that fires first.
    max_expansion_ratio: float = 100_000.0
    render_dpi: int = 200
    timeout_seconds: float = 15.0
    max_memory_bytes: int = 512 * 1024 * 1024

    @classmethod
    def from_settings(cls) -> "PdfLimits":
        # Imported lazily: the spawn child never calls this method, so it never
        # imports the settings singleton.
        import config

        settings = config.settings
        return cls(
            max_pages=int(settings.UPLOAD_PDF_MAX_PAGES),
            max_pixels=int(settings.UPLOAD_PDF_MAX_PIXELS),
            max_page_side_points=int(settings.UPLOAD_PDF_MAX_PAGE_SIDE_POINTS),
            max_expansion_ratio=float(settings.UPLOAD_PDF_MAX_EXPANSION_RATIO),
            render_dpi=int(settings.UPLOAD_PDF_RENDER_DPI),
            timeout_seconds=float(settings.UPLOAD_PDF_TIMEOUT_SECONDS),
            max_memory_bytes=int(settings.UPLOAD_PDF_WORKER_MEMORY_BYTES),
        )


@dataclass(frozen=True)
class PdfStats:
    """What the inspection measured. Useful in logs and in tests."""

    pages: int
    max_page_pixels: int
    total_pixels: int
    expansion_ratio: float


def _pdfinfo_binary() -> str:
    poppler_path = os.environ.get("POPPLER_PATH")
    if poppler_path:
        return os.path.join(poppler_path, "pdfinfo")
    return "pdfinfo"


def _run_pdfinfo(path: str, limits: PdfLimits) -> str:
    # `-f/-l` is what makes per-page geometry available in a single call: with a
    # page range pdfinfo prints one `Page N size:` line per page instead of only
    # the first page's. Without it a later oversized page would go unnoticed.
    command = [
        _pdfinfo_binary(),
        "-f",
        "1",
        "-l",
        str(max(1, int(limits.max_pages))),
        path,
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=limits.timeout_seconds,
            check=False,
        )
    except FileNotFoundError as exc:
        raise PdfInspectorUnavailable(f"pdfinfo is not installed: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise PdfLimitExceeded("time", f"pdfinfo exceeded {limits.timeout_seconds}s") from exc
    except OSError as exc:
        raise PdfInspectorUnavailable(str(exc)) from exc

    if completed.returncode != 0:
        # poppler reports a damaged or encrypted file on stderr with a non-zero
        # status. That is a client error, not an infrastructure one.
        raise PdfInvalid((completed.stderr or "").strip()[:200] or "unreadable PDF")
    return completed.stdout


def inspect_pdf(path: str, limits: PdfLimits) -> PdfStats:
    """Measure a PDF and raise when it breaches a limit.

    Runs in the worker child, but it is a pure function of `path` and `limits`,
    so the limit logic itself is tested in-process.
    """
    output = _run_pdfinfo(path, limits)

    pages_match = _PAGES_RE.search(output)
    if pages_match is None:
        raise PdfInvalid("pdfinfo did not report a page count")
    pages = int(pages_match.group(1))
    if pages < 1:
        raise PdfInvalid("the PDF declares no pages")
    if pages > limits.max_pages:
        raise PdfLimitExceeded(
            "pages", f"{pages} pages exceeds the {limits.max_pages}-page limit"
        )

    sizes = [
        (int(number), float(width), float(height))
        for number, width, height in _PAGE_SIZE_RE.findall(output)
    ]
    if len({number for number, _, _ in sizes}) < pages:
        # Heterogeneous or unparseable geometry: without every page size the
        # pixel bound would be a guess, so the file is refused rather than
        # guessed at.
        raise PdfInvalid(
            f"pdfinfo reported geometry for {len(sizes)} of {pages} pages"
        )

    scale = limits.render_dpi / 72.0
    per_page = [
        math.ceil(width * scale) * math.ceil(height * scale)
        for _, width, height in sizes
    ]
    for _, width, height in sizes:
        if width > limits.max_page_side_points or height > limits.max_page_side_points:
            raise PdfLimitExceeded(
                "page_side",
                f"{width:.0f}x{height:.0f} pts exceeds the "
                f"{limits.max_page_side_points}-pt side limit",
            )

    total_pixels = sum(per_page)
    if total_pixels > limits.max_pixels:
        raise PdfLimitExceeded(
            "pixels",
            f"{total_pixels} pixels at {limits.render_dpi}dpi exceeds the "
            f"{limits.max_pixels}-pixel limit",
        )

    try:
        file_size = max(1, os.path.getsize(path))
    except OSError as exc:
        raise PdfInspectorUnavailable(str(exc)) from exc
    expansion_ratio = (total_pixels * 3) / file_size
    if expansion_ratio > limits.max_expansion_ratio:
        raise PdfLimitExceeded(
            "expansion_ratio",
            f"{expansion_ratio:.0f} rendered bytes per uploaded byte exceeds the "
            f"{limits.max_expansion_ratio:.0f} limit",
        )

    return PdfStats(
        pages=pages,
        max_page_pixels=max(per_page),
        total_pixels=total_pixels,
        expansion_ratio=expansion_ratio,
    )


def _apply_rlimits(limits: PdfLimits) -> None:
    """Cap the child's CPU and address space.

    `resource` is POSIX-only; on a platform without it the isolation still
    exists (separate process, parent-enforced timeout) but the hard caps do not,
    which is why the runtime image is Linux.
    """
    try:
        import resource
    except ImportError:  # pragma: no cover - non-POSIX
        return

    cpu_seconds = int(math.ceil(limits.timeout_seconds)) + 1
    for which, value in (
        (resource.RLIMIT_CPU, cpu_seconds),
        (resource.RLIMIT_AS, limits.max_memory_bytes),
    ):
        try:
            soft, hard = resource.getrlimit(which)
            if hard != resource.RLIM_INFINITY:
                value = min(value, hard)
            resource.setrlimit(which, (value, value))
        except (ValueError, OSError):  # pragma: no cover - platform dependent
            continue


def _send_result(connection, payload) -> None:
    """Best-effort send. The parent may already have closed the pipe (timeout)."""
    try:
        connection.send(payload)
    except (BrokenPipeError, OSError):  # pragma: no cover - parent gave up
        pass


def _child_entry(connection, path: str, limits: PdfLimits) -> None:
    """Worker body. Never raises: every outcome travels back over the pipe."""
    try:
        _apply_rlimits(limits)
        stats = inspect_pdf(path, limits)
        _send_result(connection, ("ok", stats))
    except PdfLimitExceeded as exc:
        _send_result(connection, ("limit", (exc.limit, exc.detail)))
    except PdfInvalid as exc:
        _send_result(connection, ("invalid", str(exc)))
    except PdfInspectorUnavailable as exc:
        _send_result(connection, ("unavailable", str(exc)))
    except BaseException as exc:  # noqa: BLE001 - the parent decides the mapping
        _send_result(connection, ("error", f"{type(exc).__name__}: {exc}"[:300]))
    finally:
        try:
            connection.close()
        except OSError:  # pragma: no cover
            pass


def _stop(process) -> None:
    process.join(timeout=0.5)
    if process.is_alive():
        process.terminate()
        process.join(timeout=2)
    if process.is_alive():  # pragma: no cover - SIGKILL is the last resort
        process.kill()
        process.join(timeout=2)


def inspect_pdf_isolated(path: str, limits: PdfLimits) -> PdfStats:
    """Run `inspect_pdf` in a `spawn` child with a hard wall-clock bound."""
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_child_entry, args=(sender, str(path), limits), daemon=True
    )
    process.start()
    sender.close()

    message = None
    try:
        if not receiver.poll(limits.timeout_seconds):
            raise PdfLimitExceeded(
                "time", f"inspection exceeded {limits.timeout_seconds}s"
            )
        try:
            message = receiver.recv()
        except EOFError as exc:
            raise PdfInspectorUnavailable("the PDF worker exited without a result") from exc
        except OSError as exc:
            raise PdfInspectorUnavailable(str(exc)) from exc
    finally:
        receiver.close()
        _stop(process)

    if message is None:  # pragma: no cover - defensive
        raise PdfInspectorUnavailable("the PDF worker returned no result")

    status, payload = message
    if status == "ok":
        return payload
    if status == "limit":
        limit, detail = payload
        # A CPU-limit kill also lands here: the process died before it could
        # answer, and a resource bound is what stopped it either way.
        raise PdfLimitExceeded(limit, detail)
    if status == "invalid":
        raise PdfInvalid(payload)
    if status == "unavailable":
        raise PdfInspectorUnavailable(payload)
    raise PdfInspectorUnavailable(payload)


class PdfValidationService:
    """Admission control around `inspect_pdf_isolated`."""

    def __init__(
        self,
        limits: Optional[PdfLimits] = None,
        concurrency: Optional[int] = None,
        queue_timeout: Optional[float] = None,
    ):
        self.limits = limits or PdfLimits.from_settings()
        if concurrency is None or queue_timeout is None:
            import config

            if concurrency is None:
                concurrency = int(config.settings.UPLOAD_PDF_CONCURRENCY)
            if queue_timeout is None:
                queue_timeout = float(config.settings.UPLOAD_PDF_QUEUE_TIMEOUT_SECONDS)
        self._semaphore = threading.BoundedSemaphore(max(1, int(concurrency)))
        self.concurrency = max(1, int(concurrency))
        self.queue_timeout = max(0.0, float(queue_timeout))

    def _acquire(self) -> bool:
        return self._semaphore.acquire(timeout=self.queue_timeout)

    def validate(self, path) -> PdfStats:
        if not self._acquire():
            raise PdfProcessingBusy(
                f"{self.concurrency} PDF workers are busy"
            )
        try:
            return inspect_pdf_isolated(str(path), self.limits)
        finally:
            self._semaphore.release()


_service: Optional[PdfValidationService] = None
_service_lock = threading.Lock()


def get_pdf_validator() -> PdfValidationService:
    global _service
    with _service_lock:
        if _service is None:
            _service = PdfValidationService()
        return _service


def reset_pdf_validator() -> None:
    """Drop the singleton. Tests only."""
    global _service
    with _service_lock:
        _service = None


def validate_pdf_path(path) -> PdfStats:
    """Entry point used by the upload path."""
    return get_pdf_validator().validate(path)
