"""Upload admission: body-size limits, streaming to disk and magic bytes.

OpenSpec `security-hardening` task 11.4, and the upload half of the
`data-protection` spec ("Uploads and PDF processing are bounded").

Three separate controls, in the order they fire:

1. **Before the body is read.** `BodySizeLimitMiddleware` sits outside every
   route (only the access log is outside it, so a rejection is still logged).
   A declared `Content-Length` over the limit is answered with `413` without
   ever calling `receive()`, so the body is never buffered. For a chunked upload
   (no `Content-Length`) the `receive` callable is wrapped and the request is
   aborted as soon as the running total crosses the limit, which still bounds
   what is read to `limit + one chunk`.
2. **While writing to disk.** `stream_upload_to_path` copies in fixed chunks
   with a hard byte cap and deletes the partial file when the cap is crossed or
   anything else fails. The previous code used `shutil.copyfileobj`, which
   copies whatever it is given.
3. **Before parsing.** `validate_magic_bytes` reads a 16-byte header and checks
   it against the signatures of the four allowed types, then confirms with
   libmagic. Magic bytes are the cheap check that runs before any parser sees
   the file; libmagic stays because it already decided the stored extension and
   the MIME set the frontends rely on is unchanged.

The streaming copy is the only place that touches `UploadFile.file`, so the
limit also covers the base64-in-a-form path (`_save_upload_files_user` builds an
`UploadFile` from `BytesIO`, whose `.size` is `None`).

What is *not* here: PDF inspection (`pdf_inspector.py`) and the antivirus hook
(`antivirus.py`). Both are invoked by `base_files._create_file_in_folder` after
this module has produced a validated `*.part` file, so each concern stays
testable on its own.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Dict, Optional, Tuple

import magic
from fastapi import HTTPException, UploadFile
from starlette import status

from api.v1.error_envelope import envelope

CHUNK_SIZE = 64 * 1024
HEADER_BYTES = 16

PDF = "application/pdf"
JPEG = "image/jpeg"
PNG = "image/png"
GIF = "image/gif"

# Signature per allowed type. `magic` already reports these MIMEs today, so the
# allowlist below is exactly the one the API accepted before this change.
MAGIC_SIGNATURES: Tuple[Tuple[str, Tuple[bytes, ...]], ...] = (
    (PDF, (b"%PDF-",)),
    (JPEG, (b"\xff\xd8\xff",)),
    (PNG, (b"\x89PNG\r\n\x1a\n",)),
    (GIF, (b"GIF87a", b"GIF89a")),
)

ALLOWED_BY_MODE: Dict[str, Tuple[str, ...]] = {
    "image": (JPEG, PNG, GIF),
    "document": (PDF,),
    "both": (JPEG, PNG, GIF, PDF),
}

ALLOWED_DESCRIPTION = {
    "image": "image/jpeg, gif or png",
    "document": "application/pdf",
    "both": "image/jpeg, gif, png or application/pdf",
}

TOO_LARGE_DETAIL = "server.File is too large"


def max_upload_bytes() -> int:
    """The application limit, mirroring `client_max_body_size` in the proxy.

    Read from settings per call, not at import: the proxy and the application
    are configured together (see `docs/uploads.md`) and a test needs to shrink
    the bound without restarting the app.
    """
    import config

    return max(1, int(config.settings.MAX_UPLOAD_BYTES))


class RequestBodyTooLarge(HTTPException):
    """The streamed body crossed the limit. Raised from `receive`.

    It subclasses `HTTPException` for one reason: FastAPI's form-parsing wrapper
    turns *any* exception raised while reading a multipart body into a generic
    `400 "There was an error parsing the body"`, but it re-raises
    `HTTPException` untouched. Subclassing keeps the correct `413` on the
    chunked path, where the limit can only be discovered mid-stream.
    """

    def __init__(self, detail: str = TOO_LARGE_DETAIL):
        super().__init__(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=detail
        )


async def _send_too_large(send, detail: str, request_id: Optional[str] = None) -> None:
    # Same envelope as every other error (task 12.5). This path runs before a
    # route exists, so the id comes from the access log's scope state.
    payload = envelope(
        error_code="request_too_large",
        message=detail,
        request_id=request_id or uuid.uuid4().hex,
    )
    body = json.dumps(payload).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class BodySizeLimitMiddleware:
    """Reject an oversized request body before it is buffered.

    Deliberately a raw ASGI middleware rather than `BaseHTTPMiddleware`: the
    whole point is to answer before the body is consumed, and
    `BaseHTTPMiddleware` owns its own receive channel, which would defeat it.
    """

    def __init__(self, app, max_bytes: Optional[int] = None):
        self.app = app
        self._max_bytes = max_bytes

    def _limit(self) -> int:
        return int(self._max_bytes) if self._max_bytes is not None else max_upload_bytes()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = self._limit()
        request_id = (scope.get("state") or {}).get("request_id")
        declared = _declared_content_length(scope)
        if declared is not None and declared > limit:
            await _send_too_large(send, TOO_LARGE_DETAIL, request_id)
            return

        received = 0
        response_started = False

        async def _send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        async def _receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise RequestBodyTooLarge()
            return message

        try:
            await self.app(scope, _receive, _send)
        except RequestBodyTooLarge:
            if response_started:
                # Too late to change the status; dropping the connection is the
                # only honest outcome, and it is what the client sees.
                raise
            await _send_too_large(send, TOO_LARGE_DETAIL, request_id)


def _declared_content_length(scope) -> Optional[int]:
    for name, value in scope.get("headers", []):
        if name == b"content-length":
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
    return None


def sniff_mime(header: bytes) -> Optional[str]:
    """Return the MIME type whose signature starts the file, or `None`."""
    for mime, signatures in MAGIC_SIGNATURES:
        if any(header.startswith(signature) for signature in signatures):
            return mime
    return None


def stream_upload_to_path(
    uploaded_file: UploadFile, destination: Path, limit: Optional[int] = None
) -> int:
    """Copy an upload to `destination` in chunks, never exceeding `limit` bytes.

    The partial file is removed on any failure, including the size breach, so a
    rejected upload leaves nothing behind. `uploaded_file.file` is closed on the
    way out, which is what the previous `copyfileobj` path did.
    """
    cap = int(limit) if limit is not None else max_upload_bytes()

    declared = getattr(uploaded_file, "size", None)
    if declared is not None and declared > cap:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=TOO_LARGE_DETAIL,
        )

    written = 0
    source = uploaded_file.file
    try:
        with destination.open("wb") as buffer:
            while True:
                chunk = source.read(CHUNK_SIZE)
                if not chunk:
                    break
                written += len(chunk)
                if written > cap:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=TOO_LARGE_DETAIL,
                    )
                buffer.write(chunk)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    finally:
        # Closing here mirrors the old `copyfileobj` path. The attribute is left
        # in place: Starlette closes every UploadFile when the form context
        # exits, and it would raise on a `None`.
        source.close()

    return written


def validate_magic_bytes(path: Path, valid_file_type: str) -> str:
    """Check the file signature, then confirm the MIME with libmagic.

    Returns the sniffed MIME. The error messages keep the wording the frontends
    already display, and the accepted MIME set is unchanged.
    """
    allowed = ALLOWED_BY_MODE[valid_file_type]
    with path.open("rb") as handle:
        header = handle.read(HEADER_BYTES)

    sniffed = sniff_mime(header)
    if sniffed not in allowed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=_not_allowed_detail(sniffed or "application/octet-stream", valid_file_type),
        )

    detected = magic.from_file(str(path), mime=True)
    if detected not in allowed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=_not_allowed_detail(detected, valid_file_type),
        )
    return sniffed


def _not_allowed_detail(file_type: str, valid_file_type: str) -> str:
    return (
        f"File type {file_type} not allowed. "
        f"It is allowed ({ALLOWED_DESCRIPTION[valid_file_type]})"
    )
