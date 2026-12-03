"""Upload and PDF bounds (OpenSpec `security-hardening` 11.4, DP-11..14).

No test writes a genuinely huge file: the limits are the thing under test, so
each case shrinks the limit (settings for the application path, an explicit
`PdfLimits` for the worker) and keeps the fixture a few kilobytes. The worker
tests that do start a process use a three-page, 3.4 KB PDF.

Scenario mapping:
  DP-11 oversized upload rejected before reading -> test_oversized_upload_*
  DP-12 magic bytes                              -> test_magic_bytes_*
  DP-13 pathological PDF                         -> test_pathological_pdf_*
  DP-14 worker exhaustion                        -> test_bounded_concurrency_*
"""

from __future__ import annotations

import asyncio
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image

import config
from api.v1.base import base_files
from api.v1.services import pdf_inspector, uploads


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _upload(data: bytes, filename: str = "file.bin") -> UploadFile:
    return UploadFile(filename=filename, file=BytesIO(data), size=len(data))


@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    """Run the upload helper inside a throwaway cwd (it writes relative paths)."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def three_page_pdf(tmp_path) -> Path:
    """A small, real, multi-page PDF produced the same way the app makes them."""
    from weasyprint import HTML

    path = tmp_path / "three-pages.pdf"
    HTML(
        string=(
            "<p>page one</p><div style='page-break-after: always'></div>"
            "<p>page two</p><div style='page-break-after: always'></div>"
            "<p>page three</p>"
        )
    ).write_pdf(str(path))
    return path


def _png(size=(10, 10)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, (255, 0, 0)).save(buffer, "PNG")
    return buffer.getvalue()


def _run(coroutine):
    return asyncio.new_event_loop().run_until_complete(coroutine)


# --------------------------------------------------------------------------- #
# DP-11 — oversized upload is rejected before the body is read
# --------------------------------------------------------------------------- #
def test_oversized_upload_rejected_before_body_read(monkeypatch):
    """A declared Content-Length over the limit is answered without `receive`."""
    monkeypatch.setattr(config.settings, "MAX_UPLOAD_BYTES", 1024)

    read = {"called": False}

    async def receive():  # pragma: no cover - the assertion is that this is unused
        read["called"] = True
        return {"type": "http.request", "body": b"x" * 2048, "more_body": False}

    async def app(scope, receive, send):  # pragma: no cover - must not run
        raise AssertionError("the application must not see an oversized request")

    messages = []

    async def send(message):
        messages.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/private/users/documents_others/1",
        "headers": [(b"content-length", b"2048"), (b"content-type", b"multipart/form-data")],
    }

    _run(uploads.BodySizeLimitMiddleware(app=app)(scope, receive, send))

    assert messages[0]["type"] == "http.response.start"
    assert messages[0]["status"] == 413
    assert read["called"] is False, "the body was read before the limit was applied"


def test_oversized_chunked_upload_aborts_midstream(monkeypatch):
    """Without Content-Length the running total stops the read, not the buffer."""
    monkeypatch.setattr(config.settings, "MAX_UPLOAD_BYTES", 1024)
    chunks = [b"x" * 800, b"x" * 800, b"x" * 800]
    delivered = []

    async def receive():
        if not chunks:
            return {"type": "http.request", "body": b"", "more_body": False}
        chunk = chunks.pop(0)
        delivered.append(len(chunk))
        return {"type": "http.request", "body": chunk, "more_body": bool(chunks)}

    async def app(scope, receive, send):
        while True:
            message = await receive()
            if not message.get("more_body"):
                break

    messages = []

    async def send(message):
        messages.append(message)

    scope = {"type": "http", "method": "POST", "path": "/upload", "headers": []}

    _run(uploads.BodySizeLimitMiddleware(app=app)(scope, receive, send))

    assert messages[0]["status"] == 413
    # 800 + 800 crosses 1024; the third chunk is never pulled off the wire.
    assert delivered == [800, 800]


def test_oversized_multipart_request_is_413_end_to_end(client, monkeypatch):
    """The middleware is wired into the app, not just unit-tested."""
    monkeypatch.setattr(config.settings, "MAX_UPLOAD_BYTES", 1024)

    response = client.post(
        "/v1/private/users/documents_others/1",
        files={"file": ("proof.pdf", b"%PDF-" + b"x" * 4096, "application/pdf")},
    )

    assert response.status_code == 413
    assert response.json()["detail"] == uploads.TOO_LARGE_DETAIL


def test_oversized_chunked_multipart_is_413_end_to_end(client, monkeypatch):
    """A chunked upload keeps the correct status through FastAPI's form parser.

    Without `RequestBodyTooLarge` subclassing `HTTPException`, FastAPI rewrites
    any parse error to a generic 400; this pins the 413 on the real path.
    """
    monkeypatch.setattr(config.settings, "MAX_UPLOAD_BYTES", 1024)

    def chunks():
        for _ in range(5):
            yield b"x" * 400

    response = client.post(
        "/v1/private/users/documents_others/1",
        content=chunks(),
        headers={"content-type": "multipart/form-data; boundary=xxx"},
    )

    assert response.status_code == 413
    assert response.json()["detail"] == uploads.TOO_LARGE_DETAIL


def test_stream_upload_stops_at_the_cap(upload_dir, monkeypatch):
    """The copy itself is bounded, and the partial file is removed."""
    monkeypatch.setattr(config.settings, "MAX_UPLOAD_BYTES", 10)
    destination = upload_dir / "out.part"

    with pytest.raises(HTTPException) as error:
        uploads.stream_upload_to_path(_upload(b"x" * 100), destination)

    assert error.value.status_code == 413
    assert not destination.exists(), "a rejected upload must not leave a partial file"


def test_stream_upload_rejects_declared_size_without_writing(upload_dir):
    destination = upload_dir / "out.part"
    upload = UploadFile(filename="big.bin", file=BytesIO(b"x" * 10), size=10 * 1024 * 1024)

    with pytest.raises(HTTPException) as error:
        uploads.stream_upload_to_path(upload, destination, limit=1024)

    assert error.value.status_code == 413
    assert not destination.exists()


# --------------------------------------------------------------------------- #
# DP-12 — magic bytes are checked before anything parses the file
# --------------------------------------------------------------------------- #
def test_magic_bytes_mismatch_rejected(upload_dir, monkeypatch):
    """A ZIP renamed to .pdf is refused, and nothing is left on disk."""
    monkeypatch.setattr(pdf_inspector, "validate_pdf_path", lambda path: None)

    zip_bytes = b"PK\x03\x04" + b"\x00" * 64
    with pytest.raises(HTTPException) as error:
        base_files._create_file_in_folder(
            uploaded_file=_upload(zip_bytes, "invoice.pdf"),
            my_folder="upload_files/tests",
            valid_file_type="document",
            is_private=True,
            name="document",
        )

    assert error.value.status_code == 422
    assert "not allowed" in error.value.detail
    leftovers = list((upload_dir / "private").rglob("*"))
    assert [path for path in leftovers if path.is_file()] == []


def test_magic_bytes_reject_text_file_for_images(upload_dir):
    with pytest.raises(HTTPException) as error:
        base_files._create_file_in_folder(
            uploaded_file=_upload(b"just some text, no signature", "photo.png"),
            my_folder="upload_files/tests",
            valid_file_type="image",
            name="profile",
        )

    assert error.value.status_code == 422
    assert not list((upload_dir / "public").rglob("*.part"))


def test_magic_bytes_accept_pdf_and_image(upload_dir, monkeypatch):
    monkeypatch.setattr(pdf_inspector, "validate_pdf_path", lambda path: None)

    pdf_name = base_files._create_file_in_folder(
        uploaded_file=_upload(b"%PDF-1.7\n%fake but signed\n", "d.pdf"),
        my_folder="upload_files/tests",
        valid_file_type="document",
        is_private=True,
        name="document",
    )
    assert pdf_name.endswith(".pdf")
    assert (upload_dir / "private" / "upload_files" / "tests" / pdf_name).is_file()

    image_name = base_files._create_file_in_folder(
        uploaded_file=_upload(_png(), "p.png"),
        my_folder="upload_files/tests",
        valid_file_type="image",
        name="profile",
    )
    assert image_name.endswith(".png")
    assert (upload_dir / "public" / "upload_files" / "tests" / image_name).is_file()


def test_image_pixel_limit_rejects_before_decode(upload_dir, monkeypatch):
    monkeypatch.setattr(config.settings, "UPLOAD_IMAGE_MAX_PIXELS", 16)

    with pytest.raises(HTTPException) as error:
        base_files._create_file_in_folder(
            uploaded_file=_upload(_png((64, 64)), "big.png"),
            my_folder="upload_files/tests",
            valid_file_type="image",
            name="profile",
        )

    assert error.value.status_code == 422
    assert "dimensions" in error.value.detail
    assert not list((upload_dir / "public").rglob("*.*"))


# --------------------------------------------------------------------------- #
# DP-13 — pathological PDF is bounded and leaves no temporaries
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "limits, limit_name",
    [
        ({"max_pages": 1}, "pages"),
        ({"max_pixels": 1_000}, "pixels"),
        ({"max_page_side_points": 100}, "page_side"),
        ({"max_expansion_ratio": 1}, "expansion_ratio"),
    ],
)
def test_pathological_pdf_limits_and_temp_cleanup(
    upload_dir, three_page_pdf, limits, limit_name
):
    """Each bound rejects a real PDF without touching the process."""
    with pytest.raises(pdf_inspector.PdfLimitExceeded) as error:
        pdf_inspector.inspect_pdf(str(three_page_pdf), pdf_inspector.PdfLimits(**limits))

    assert error.value.limit == limit_name


def test_pathological_pdf_is_removed_from_disk(upload_dir, monkeypatch, three_page_pdf):
    """The upload path turns a breached bound into a 422 and cleans up."""
    monkeypatch.setattr(
        pdf_inspector,
        "validate_pdf_path",
        lambda path: (_ for _ in ()).throw(
            pdf_inspector.PdfLimitExceeded("pages", "9999 pages")
        ),
    )

    with pytest.raises(HTTPException) as error:
        base_files._create_file_in_folder(
            uploaded_file=_upload(three_page_pdf.read_bytes(), "kyc.pdf"),
            my_folder="upload_files/tests",
            valid_file_type="document",
            is_private=True,
            name="document",
        )

    assert error.value.status_code == 422
    assert list((upload_dir / "private").rglob("*.part")) == []
    assert list((upload_dir / "private").rglob("*.pdf")) == []


def test_pdf_worker_runs_isolated_and_returns_stats(three_page_pdf):
    """The real spawn worker path, once, with a real file."""
    stats = pdf_inspector.inspect_pdf_isolated(
        str(three_page_pdf), pdf_inspector.PdfLimits()
    )

    assert stats.pages == 3
    assert stats.total_pixels > 0
    assert stats.expansion_ratio > 0


def test_pdf_worker_timeout_kills_the_worker(three_page_pdf):
    with pytest.raises(pdf_inspector.PdfLimitExceeded) as error:
        pdf_inspector.inspect_pdf_isolated(
            str(three_page_pdf), pdf_inspector.PdfLimits(timeout_seconds=0.001)
        )

    assert error.value.limit == "time"


def test_unreadable_pdf_is_rejected(upload_dir):
    garbage = upload_dir / "garbage.pdf"
    garbage.write_bytes(b"%PDF-1.4\nthis is not a pdf body\n")

    with pytest.raises((pdf_inspector.PdfInvalid, pdf_inspector.PdfLimitExceeded)):
        pdf_inspector.inspect_pdf(str(garbage), pdf_inspector.PdfLimits())


# --------------------------------------------------------------------------- #
# DP-14 — worker exhaustion is contained
# --------------------------------------------------------------------------- #
def test_bounded_concurrency_rejects_when_slots_are_full(three_page_pdf):
    service = pdf_inspector.PdfValidationService(
        limits=pdf_inspector.PdfLimits(), concurrency=1, queue_timeout=0.01
    )
    assert service._semaphore.acquire(timeout=0.1)  # occupy the only slot
    try:
        with pytest.raises(pdf_inspector.PdfProcessingBusy):
            service.validate(three_page_pdf)
    finally:
        service._semaphore.release()


def test_bounded_concurrency_runs_when_a_slot_is_free(three_page_pdf):
    service = pdf_inspector.PdfValidationService(
        limits=pdf_inspector.PdfLimits(), concurrency=1, queue_timeout=0.01
    )

    assert service.validate(three_page_pdf).pages == 3


def test_sniff_mime_recognises_only_the_allowed_types():
    assert uploads.sniff_mime(b"%PDF-1.7") == "application/pdf"
    assert uploads.sniff_mime(b"\xff\xd8\xff\xe0") == "image/jpeg"
    assert uploads.sniff_mime(b"\x89PNG\r\n\x1a\n") == "image/png"
    assert uploads.sniff_mime(b"GIF89a") == "image/gif"
    assert uploads.sniff_mime(b"PK\x03\x04") is None
    assert uploads.sniff_mime(b"<html>") is None


# --------------------------------------------------------------------------- #
# The pdf-to-image endpoint is bounded too
# --------------------------------------------------------------------------- #
@pytest.fixture
def admin_headers(migrated_database):
    import uuid
    from datetime import datetime, timedelta

    from api.v1 import roles
    from api.v1.base.base_login import _create_access_token
    from api.v1.database import SessionLocal
    from api.v1.models import models_user

    session = SessionLocal()
    admin = models_user.UserAdmin(
        user=f"upload-{uuid.uuid4().hex}",
        hashed_password="not-a-real-hash",
        date_created=datetime.utcnow(),
    )
    session.add(admin)
    session.commit()
    admin_id = admin.id
    session.close()

    token = _create_access_token(
        {"id": str(admin_id), "role": roles.ROLE_ADMIN, "username": "admin"},
        timedelta(minutes=10),
    )
    yield {"Authorization": f"Bearer {token}"}

    cleanup = SessionLocal()
    cleanup.query(models_user.UserAdmin).filter(
        models_user.UserAdmin.id == admin_id
    ).delete(synchronize_session=False)
    cleanup.commit()
    cleanup.close()


def test_get_image_from_pdf_rejects_a_non_pdf(client, admin_headers):
    """The render endpoint applies the same magic-byte gate as stored uploads."""
    response = client.post(
        "/v1/private/users/get_image_from_pdf",
        headers=admin_headers,
        files={"proof_bank_pdf": ("invoice.pdf", b"PK\x03\x04" + b"\x00" * 64)},
    )

    assert response.status_code == 422
    assert "not allowed" in response.json()["detail"]


def test_get_image_from_pdf_rejects_an_oversized_body(client, admin_headers, monkeypatch):
    monkeypatch.setattr(config.settings, "MAX_UPLOAD_BYTES", 1024)

    response = client.post(
        "/v1/private/users/get_image_from_pdf",
        headers=admin_headers,
        files={"proof_bank_pdf": ("invoice.pdf", b"%PDF-" + b"x" * 4096)},
    )

    assert response.status_code == 413
