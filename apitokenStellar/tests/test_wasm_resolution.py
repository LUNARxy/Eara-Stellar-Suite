"""The deploy service finds the LunarXY wasm where the images put it.

`stellar_deploy.load_lunarxy_wasm` is the only reader of the compiled contract,
and a miss surfaces as `Token contract wasm not found` on the first "Deploy contract"
click. These tests pin the paths against the Dockerfiles that create them, so a
move of either side fails here and not in front of an operator.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from blockchain.stellar import stellar_deploy

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILES = ("docker/backend.Dockerfile", "docker/backend.prod.Dockerfile")


@pytest.fixture(autouse=True)
def _fresh_cache():
    stellar_deploy.load_lunarxy_wasm.cache_clear()
    yield
    stellar_deploy.load_lunarxy_wasm.cache_clear()


def test_image_path_is_next_to_the_code_under_app():
    # In the image the code is /app/blockchain/stellar/stellar_deploy.py and the
    # Dockerfiles copy the wasm to ./contracts (WORKDIR /app).
    code = Path(stellar_deploy.__file__).resolve()
    assert stellar_deploy._WASM_ENV_PATH == code.parents[2] / "contracts" / "lunarxy_token.wasm"


@pytest.mark.parametrize("dockerfile", DOCKERFILES)
def test_dockerfiles_copy_the_wasm_to_both_lookup_paths(dockerfile):
    text = (REPO_ROOT / dockerfile).read_text(encoding="utf-8")

    assert "./contracts/lunarxy_token.wasm" in text
    assert stellar_deploy._WASM_IMAGE_PATH.as_posix() in text


def test_the_copy_outside_app_is_found_when_a_bind_mount_hides_app(tmp_path, monkeypatch):
    image_copy = tmp_path / "opt" / "lunarxy_token.wasm"
    image_copy.parent.mkdir()
    image_copy.write_bytes(b"image-wasm")
    monkeypatch.delenv("LUNARXY_WASM_PATH", raising=False)
    monkeypatch.setattr(stellar_deploy, "_WASM_ENV_PATH", tmp_path / "missing" / "a.wasm")
    monkeypatch.setattr(stellar_deploy, "_WASM_IMAGE_PATH", image_copy)
    monkeypatch.setattr(stellar_deploy, "_WASM_MOUNT_PATH", tmp_path / "missing" / "b.wasm")
    monkeypatch.setattr(stellar_deploy, "_WASM_WORKSPACE_PATH", tmp_path / "missing" / "c.wasm")

    assert stellar_deploy.load_lunarxy_wasm() == b"image-wasm"


def test_a_fresh_local_build_mounted_in_development_wins_over_the_image_copy(tmp_path, monkeypatch):
    image_copy = tmp_path / "opt" / "lunarxy_token.wasm"
    mounted = tmp_path / "mount" / "lunarxy_token.wasm"
    for f, data in ((image_copy, b"image-wasm"), (mounted, b"fresh-build")):
        f.parent.mkdir()
        f.write_bytes(data)
    monkeypatch.delenv("LUNARXY_WASM_PATH", raising=False)
    monkeypatch.setattr(stellar_deploy, "_WASM_ENV_PATH", tmp_path / "missing" / "a.wasm")
    monkeypatch.setattr(stellar_deploy, "_WASM_IMAGE_PATH", image_copy)
    monkeypatch.setattr(stellar_deploy, "_WASM_MOUNT_PATH", mounted)
    monkeypatch.setattr(stellar_deploy, "_WASM_WORKSPACE_PATH", tmp_path / "missing" / "c.wasm")

    assert stellar_deploy.load_lunarxy_wasm() == b"fresh-build"


def test_the_explicit_override_wins(tmp_path, monkeypatch):
    override = tmp_path / "override.wasm"
    override.write_bytes(b"override")
    monkeypatch.setenv("LUNARXY_WASM_PATH", str(override))

    assert stellar_deploy.load_lunarxy_wasm() == b"override"


def test_a_missing_wasm_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.delenv("LUNARXY_WASM_PATH", raising=False)
    for name in ("_WASM_ENV_PATH", "_WASM_IMAGE_PATH", "_WASM_MOUNT_PATH", "_WASM_WORKSPACE_PATH"):
        monkeypatch.setattr(stellar_deploy, name, tmp_path / name / "x.wasm")

    with pytest.raises(RuntimeError, match="wasm not found"):
        stellar_deploy.load_lunarxy_wasm()
