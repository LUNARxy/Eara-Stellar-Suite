"""Image hygiene checks (OpenSpec `security-hardening`, task 7.4).

These tests are deliberately static: they read the root `.dockerignore` and
`docker/backend.Dockerfile`, so `make verify` does not need a Docker daemon.
The image inspection scenario (DS-20 in docs/security-test-matrix.md) needs a
built image; it is skipped unless `EARA_IMAGE` names one:

    docker build -f docker/backend.Dockerfile -t eara-backend:hygiene .
    EARA_IMAGE=eara-backend:hygiene uv run pytest tests/test_image_hygiene.py
"""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERIGNORE = REPO_ROOT / ".dockerignore"
BACKEND_DOCKERFILE = REPO_ROOT / "docker" / "backend.Dockerfile"

# Directories and files the image is allowed to copy from. Anything else in a
# COPY source means a new path was added without a hygiene review.
ALLOWED_COPY_PREFIXES = (
    "apitokenStellar/pyproject.toml",
    "apitokenStellar/uv.lock",
    "apitokenStellar/alembic.ini",
    "apitokenStellar/alembic/",
    "apitokenStellar/api/",
    "apitokenStellar/blockchain/",
    "apitokenStellar/process/",
    "apitokenStellar/vault/",
    "apitokenStellar/config.py",
    "apitokenStellar/main.py",
    "apitokenStellar/gunicorn.conf.py",
    "apitokenStellar/docker/*.py",
    # Contract build stage: only the manifests and the contract sources.
    "stellar_contracts/rust-toolchain.toml",
    "stellar_contracts/Cargo.toml",
    "stellar_contracts/Cargo.lock",
    "stellar_contracts/contracts/",
)

# Patterns that must stay out of the build context. Each entry is a path that a
# careless `COPY apitokenStellar/ ./` would have shipped (and did, before 7.4).
MUST_BE_IGNORED = (
    "apitokenStellar/.env",
    "apitokenStellar/log.txt",
    "apitokenStellar/public/upload_files/investor-kyc.pdf",
    "apitokenStellar/private/upload_files/proof.png",
    "docker/vault/root-token",
    "stellar_contracts/deployed/testnet.env",
    ".git/config",
    "superWebAdminStellar/node_modules/left-pad/index.js",
    "apitokenStellar/.venv/pyvenv.cfg",
    "apitokenStellar/__pycache__/main.cpython-310.pyc",
    "apitokenStellar/tests/test_smoke.py",
)


def _pattern_matches(pattern: str, path: str) -> bool:
    """Approximate Docker's `.dockerignore` matching for the patterns we use.

    `fnmatch` treats `*` as crossing `/`, which is more permissive than Docker,
    but the ignore list only uses `**` where depth is intended, so the result is
    correct for every pattern in the file. Excluding a directory also excludes
    everything below it, hence the ancestor check.
    """
    pattern = pattern.rstrip("/")
    if not pattern:
        return False
    candidates = [path]
    parts = path.split("/")
    candidates.extend("/".join(parts[:index]) for index in range(1, len(parts)))
    return any(fnmatch.fnmatch(candidate, pattern) for candidate in candidates)


def _ignore_patterns() -> list[str]:
    patterns = []
    for raw in DOCKERIGNORE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        assert not line.startswith("!"), (
            "the ignore list must not re-include secrets, logs or uploads: "
            f"{line}"
        )
        patterns.append(line)
    return patterns


def test_dockerignore_excludes_secrets_logs_uploads() -> None:
    assert DOCKERIGNORE.is_file(), "a root .dockerignore is required (task 7.4)"
    patterns = _ignore_patterns()

    for path in MUST_BE_IGNORED:
        matched = [pattern for pattern in patterns if _pattern_matches(pattern, path)]
        assert matched, f"{path} is not excluded by the root .dockerignore"


def _copy_sources(dockerfile: Path) -> list[str]:
    """Return COPY sources, skipping `COPY --from=` stage copies."""
    sources: list[str] = []
    for raw in dockerfile.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line.upper().startswith("COPY "):
            continue
        arguments = line.split()[1:]
        if arguments[0].startswith("--from"):
            continue
        arguments = [argument for argument in arguments if not argument.startswith("--")]
        assert len(arguments) >= 2, f"unparseable COPY line: {raw}"
        sources.extend(arguments[:-1])
    return sources


def _is_allowed(source: str) -> bool:
    if source in {"*.py", "."}:
        return False
    if source.startswith("apitokenStellar/docker/"):
        return bool(re.fullmatch(r"apitokenStellar/docker/\*\.py", source))
    return any(
        source == prefix.rstrip("/") or source.startswith(prefix)
        for prefix in ALLOWED_COPY_PREFIXES
    )


def test_dockerfile_copies_an_explicit_allowlist() -> None:
    instructions = [
        line.strip()
        for line in BACKEND_DOCKERFILE.read_text(encoding="utf-8").splitlines()
        if line.strip().upper().startswith("COPY ")
    ]
    assert "COPY apitokenStellar/ ./" not in instructions, (
        "the backend image must not copy the whole apitokenStellar/ directory"
    )

    sources = _copy_sources(BACKEND_DOCKERFILE)
    assert sources, "expected explicit COPY sources in docker/backend.Dockerfile"

    for source in sources:
        assert _is_allowed(source), (
            f"COPY source {source!r} is outside the image allowlist; add it to "
            "ALLOWED_COPY_PREFIXES and to the root .dockerignore review"
        )
        lowered = source.lower()
        for forbidden in (".env", "/tests", "public", "private", "log.txt", "venv"):
            assert forbidden not in lowered, (
                f"COPY source {source!r} matches forbidden fragment {forbidden!r}"
            )


@pytest.mark.skipif(
    not os.environ.get("EARA_IMAGE"),
    reason="set EARA_IMAGE=<built backend image> to inspect the image contents",
)
def test_image_contains_no_development_material() -> None:
    if shutil.which("docker") is None:
        pytest.skip("docker is not installed")

    image = os.environ["EARA_IMAGE"]
    probe = (
        "set -eu; "
        "if [ -e /app/.env ] || [ -e /app/.env.example ]; then echo ENV_FILE; fi; "
        "find /app -maxdepth 4 \\( -name '*.log' -o -name 'upload_files' "
        "-o -name '.venv' -o -name '__pycache__' -o -name '.pytest_cache' "
        "-o -name '*.pem' -o -name '*.key' -o -name 'root-token' "
        "-o -name 'unseal*' \\) -print"
    )
    result = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "sh", image, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "", (
        "the image contains development material:\n" + result.stdout
    )
