"""The one error envelope (OpenSpec security-hardening 12.5).

Every error response the API produces carries the same four keys:

    error_code  stable, log-safe machine identifier (`invest_not_found`)
    message     safe human-readable text. For a raised `HTTPException` this is
                the existing translation key (`server.Invest not found`), so the
                current UI contract keeps working.
    request_id  correlation id, identical to the `X-Request-ID` header.
    fields      optional list of `{"field", "reason"}` for a validation failure.
                Only the field name and a generic reason; never the value.

`detail` is kept alongside `message` because both frontends read
`error.response.data.detail` today. It is safe by construction: for an
`HTTPException` it is the same fixed key as `message`, never a submitted value.

Nothing else is returned: no stack trace, no SQL, no request body, no secret.
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Iterable, Mapping, Optional

from fastapi import Request
from starlette.responses import JSONResponse

# Long enough for a real message, short enough that a pathological string
# cannot turn one log line into a payload dump.
_MAX_TEXT = 300

# Anything a log consumer can index on: lower-case words joined by `_`.
_NON_SLUG = re.compile(r"[^a-z0-9]+")

GENERIC_MESSAGE = "server.Se ha producido un error inesperado"
VALIDATION_MESSAGE = "server.Validation error"

# The first `loc` element that names where the value came from. It is dropped
# so `fields` is `password`, not `body.password`.
_LOCATIONS = {"body", "query", "path", "header", "cookie"}


def request_id_of(request: Request) -> str:
    """The id the access log assigned, or a new one if this ran outside it."""
    value = getattr(request.state, "request_id", None)
    if not value:
        value = uuid.uuid4().hex
        request.state.request_id = value
    return value


def _truncate(text: str) -> str:
    return text[: _MAX_TEXT]


def error_code_from_detail(detail: Any) -> str:
    """A stable code from the detail string the handler was raised with.

    `server.Invest not found` becomes `invest_not_found`; a plain code such as
    `rate_limited` is preserved. Non-string details never contribute text, so an
    arbitrary object cannot leak through the code either.
    """
    text = detail if isinstance(detail, str) else ""
    if text.startswith("server."):
        text = text[len("server.") :]
    slug = _NON_SLUG.sub("_", text.lower()).strip("_")
    return (slug or "http_error")[:64]


def safe_message(detail: Any, default: str = GENERIC_MESSAGE) -> str:
    """The display text: the existing key if the detail is a usable string."""
    if isinstance(detail, str) and detail.strip():
        return _truncate(detail.strip())
    return default


def submitted_strings(value: Any, depth: int = 0) -> list[str]:
    """Every string in a submitted body, bounded in depth and count.

    Used only to scrub pydantic's messages, which a custom validator may have
    built from the input. The values themselves never enter the response.
    """
    if depth > 4:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        out: list[str] = []
        for item in value.values():
            out.extend(submitted_strings(item, depth + 1))
        return out[:200]
    if isinstance(value, (list, tuple)):
        out = []
        for item in value[:50]:
            out.extend(submitted_strings(item, depth + 1))
        return out[:200]
    return []


def redact(text: str, secrets: Iterable[str]) -> str:
    """Replace submitted values that a message might have echoed.

    Short values are skipped: replacing a one-character input would mangle the
    reason (`at least 8 characters`) without protecting anything.
    """
    for secret in secrets:
        if len(secret) >= 4:
            text = text.replace(secret, "[redacted]")
    return text


def field_name(loc: Iterable[Any]) -> str:
    parts = [str(part) for part in loc]
    if parts and parts[0] in _LOCATIONS:
        parts = parts[1:]
    return ".".join(parts) or "body"


def envelope(
    *,
    error_code: str,
    message: str,
    request_id: str,
    detail: Optional[str] = None,
    fields: Optional[list] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> dict:
    """Build the response body. The only place the key set is decided."""
    payload: dict[str, Any] = {
        "error_code": error_code,
        "message": message,
        "request_id": request_id,
        "detail": message if detail is None else detail,
    }
    if fields:
        payload["fields"] = fields
    if extra:
        payload.update(extra)
    return payload


def error_response(
    request: Request,
    *,
    status_code: int,
    error_code: str,
    message: str,
    detail: Optional[str] = None,
    fields: Optional[list] = None,
    headers: Optional[Mapping[str, str]] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> JSONResponse:
    request_id = request_id_of(request)
    payload = envelope(
        error_code=error_code,
        message=message,
        request_id=request_id,
        detail=detail,
        fields=fields,
        extra=extra,
    )
    merged = {"X-Request-ID": request_id}
    if headers:
        merged.update(headers)
    return JSONResponse(payload, status_code=status_code, headers=merged)
