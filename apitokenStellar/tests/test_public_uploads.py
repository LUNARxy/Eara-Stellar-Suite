"""Public uploads are served at the path the API stores them under.

Every project image reaches the browser as `<public host>/<file>`, where `file`
is the relative `upload_files/...` key the API returns
(`base_files._create_file_in_folder`). Production resolves that key from a static
host rooted at `public/` (public.desa.lunarxy.com); `main.app` mounts the same
subtree at `/upload_files`, so a local stack needs no second server and the
database never holds an absolute URL.

What these tests pin:

  * a file under the mounted `upload_files` tree is served with its image type;
  * the mount exposes that subtree only — a path inside `private/` still 404s;
  * `..` cannot climb out of the mounted directory.

The mount is pointed at `tmp_path` for the duration of each test: the checkout's
`public/upload_files` is written by the API container (root-owned), and a test
must not need write access to it.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

# A real 1x1 PNG: the bytes matter, an empty file would not prove the body was
# copied.
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQ"
    "DwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture
def uploads_root(app, tmp_path, monkeypatch):
    """Redirect the `/upload_files` mount at an empty directory for this test."""
    mount = next(
        route
        for route in app.routes
        if getattr(route, "name", None) == "public-uploads"
    )
    root = tmp_path / "upload_files"
    (root / "tests").mkdir(parents=True)
    # Starlette resolves `all_directories` in `__init__`, so the mount has to be
    # repointed there; changing `directory` alone would be ignored.
    monkeypatch.setattr(mount.app, "all_directories", [str(root)])
    # `check_config` stats `directory` on the first request and raises when it is
    # missing (a clean checkout has no `public/upload_files`), so point it too.
    monkeypatch.setattr(mount.app, "directory", str(root))
    return root


def test_public_upload_is_served_with_its_image_type(client, uploads_root):
    (uploads_root / "tests" / "serving-check.png").write_bytes(PNG_BYTES)

    response = client.get("/upload_files/tests/serving-check.png")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == PNG_BYTES


def test_missing_public_upload_is_404(client, uploads_root):
    assert client.get("/upload_files/tests/does-not-exist.png").status_code == 404


def test_private_tree_is_not_exposed(client, uploads_root, tmp_path):
    """The mount is the public subtree, not the storage root."""
    (tmp_path / "private").mkdir(exist_ok=True)
    (tmp_path / "private" / "index.html").write_text("secret")

    assert client.get("/upload_files/../private/index.html").status_code == 404
    assert client.get("/upload_files/%2e%2e/private/index.html").status_code == 404


def test_parent_segments_cannot_escape_the_mounted_directory(client, uploads_root):
    assert client.get("/upload_files/..%2f..%2fmain.py").status_code == 404
