#!/usr/bin/env python3

"""
apt install python3-pip
pip install fastapi
pip install "uvicorn[standard]"
pip install sqlalchemy
pip install email_validator
pip install sqlalchemy
pip install python-jose[cryptography]
pip install passlib[bcrypt]
pip install python-multipart
pip install mysql-connector
pip install mysql-connector-python
pip install mysqlclient
pip install python-magic
pip install python-slugify
//para amazon aws
pip install mangum

para dejar el servidor uvicron corriendo en background
nos vamos a la carpeta donde esta el fichero main.py y ponemos
    nohup uvicorn main:app &
netstat -tulpn podemos ver si el proceso esta activo
tcp        0      0 127.0.0.1:8000          0.0.0.0:*               LISTEN      67474/python3
con el comando ps -A vemos los procesos, entre ellos el de uvicorn
67474 pts/0    00:00:01 uvicorn
y lo podemos matar con kill -9 PID
"""
import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette import status
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.staticfiles import StaticFiles

import config
from api.v1.db_revision import assert_database_is_current
from api.v1.error_envelope import (
    GENERIC_MESSAGE,
    VALIDATION_MESSAGE,
    error_code_from_detail,
    error_response,
    field_name,
    redact,
    safe_message,
    submitted_strings,
)
from api.v1.logging_config import configure_logging
from api.v1.router import api_router
from api.v1.services.uploads import BodySizeLimitMiddleware

# Schema is owned by Alembic migrations (compose job `api-migrate`); importing
# the app must not create tables, and a stale revision must stop startup.
assert_database_is_current()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Configure application logging before the first request.

    uvicorn configures only its own loggers, so without this the application
    loggers stay at the root logger's WARNING and the allowlisted access log
    (`eara.request`) never reaches the container output. `configure_logging`
    is idempotent, so a reload or a test client can call it again safely.
    """
    configure_logging()
    yield


app = FastAPI(lifespan=lifespan)

# Exact per-environment allowlist (task 8.4). No wildcard: credentials are only
# approved for the origins listed in `CORS_ALLOWED_ORIGINS`, and an empty list
# means no cross-origin access at all. Methods and headers are the minimum this
# API and the shared client actually use.
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(config.settings.CORS_ALLOWED_ORIGINS),
    allow_credentials=bool(config.settings.CORS_ALLOWED_ORIGINS),
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-CSRF-Token",
        "X-Request-ID",
        "white-label-access-key",
    ],
    expose_headers=["X-Request-ID", "Retry-After"],
    max_age=600,
)

app.include_router(api_router)

# Public uploads (project cover/top images, gallery, news, team): the endpoints
# store them under `public/upload_files/...` and return that *relative* path, and
# each frontend prepends the storage origin it was built with (its `PUBLIC_URL`,
# derived from VUE_APP_ASSETS_URL / VUE_APP_BASEURL). In production an external
# static host rooted at `public/` serves them (public.desa.lunarxy.com); this
# mount gives the local stack the same URL shape, so pointing that origin at the
# API is enough to load the images without a second server. Only the
# `upload_files` subtree is exposed — never `private/`, never all of `public/` —
# and StaticFiles does not list directories. The path is CWD-relative on purpose:
# `base_files._create_file_in_folder` writes through the same relative root, so
# the reader cannot drift from the writer. `check_dir` stays off because the
# runtime image creates `public/` empty: a missing directory means "no uploads
# yet", not a startup failure.
app.mount(
    "/upload_files",
    StaticFiles(directory="public/upload_files", check_dir=False),
    name="public-uploads",
)

# Body-size admission (task 11.4). Declared `Content-Length` over the limit is
# answered with 413 before any `receive()` call, so the multipart parser never
# buffers the body. It is added after CORS, which puts it inside the access log
# (so a rejection is still recorded) and outside every route. The proxy enforces
# the same bound one hop earlier — see docs/uploads.md.
app.add_middleware(BodySizeLimitMiddleware)


REQUEST_LOGGER = logging.getLogger("eara.request")

#: A client-supplied correlation id is echoed into every log line and response
#: header, so it must not carry anything but id characters. Anything else (a
#: newline, a quote, a JSON fragment, an oversized value) is replaced by a
#: server-generated id rather than trusted or truncated.
REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{8,64}")


def request_id_from(header_value) -> str:
    """The client's id when it is well formed, otherwise a fresh one."""
    value = str(header_value or "").strip()
    if REQUEST_ID_PATTERN.fullmatch(value):
        return value
    return uuid.uuid4().hex


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Uniform envelope for every deliberate error (task 12.5).

    `detail` is preserved because the two frontends read
    `error.response.data.detail`; it carries the same fixed translation key as
    `message` and never a submitted value.
    """
    code = error_code_from_detail(exc.detail)
    request.state.error_code = code
    message = safe_message(exc.detail)
    return error_response(
        request,
        status_code=exc.status_code,
        error_code=code,
        message=message,
        detail=message,
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Name the field and reason without replaying the submitted value."""
    request.state.error_code = "validation_error"
    submitted = submitted_strings(exc.body)
    safe_errors = []
    fields = []
    for error in exc.errors():
        submitted.extend(submitted_strings(error.get("input")))
        reason = redact(str(error.get("msg", "")), submitted)
        loc = list(error.get("loc", []))
        safe_errors.append(
            {"loc": loc, "msg": reason, "type": str(error.get("type", ""))}
        )
        fields.append({"field": field_name(loc), "reason": reason})
    # The legacy `data`/`status_code` keys stay for the current frontends; the
    # envelope keys are what new clients read.
    return error_response(
        request,
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        error_code="validation_error",
        message=VALIDATION_MESSAGE,
        fields=fields,
        extra={"status_code": 10422, "data": safe_errors},
    )


@app.exception_handler(SQLAlchemyError)
async def database_exception_handler(request: Request, exc: SQLAlchemyError):
    """A database failure is a generic 503: no SQL, no parameters, no trace."""
    request.state.error_code = "database_error"
    return error_response(
        request,
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        error_code="database_error",
        message=GENERIC_MESSAGE,
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Last resort: generic 500 with a correlation id, never the exception.

    The traceback is written by `access_log` (which re-raises into Starlette's
    server-error middleware); this handler only builds the client response.
    """
    request.state.error_code = "internal_error"
    return error_response(
        request,
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        error_code="internal_error",
        message=GENERIC_MESSAGE,
    )


@app.middleware("http")
async def access_log(request: Request, call_next):
    """Allowlisted request log: no headers, no query string, no body."""
    request_id = request_id_from(request.headers.get("x-request-id"))
    request.state.request_id = request_id
    started = time.perf_counter()

    try:
        response = await call_next(request)
    except Exception:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        user = getattr(request.state, "user", None)
        REQUEST_LOGGER.exception(
            json.dumps(
                {
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status": 500,
                    "latency_ms": latency_ms,
                    "user_id": getattr(user, "id", None) if user else None,
                    "error_code": "unhandled",
                },
                separators=(",", ":"),
            )
        )
        raise

    latency_ms = round((time.perf_counter() - started) * 1000, 2)
    user = getattr(request.state, "user", None)
    REQUEST_LOGGER.info(
        json.dumps(
            {
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "latency_ms": latency_ms,
                "user_id": getattr(user, "id", None) if user else None,
                "error_code": getattr(request.state, "error_code", None),
            },
            separators=(",", ":"),
        )
    )
    response.headers["X-Request-ID"] = request_id
    return response
