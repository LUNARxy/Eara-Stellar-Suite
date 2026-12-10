"""Deployment script secret hygiene (OpenSpec `security-hardening`, task 12.8).

Covers DS-15, DS-16 and DS-17 in `docs/security-test-matrix.md`. The checks are
behavioural: the scripts are executed against PATH shims for `openssl`,
`python3`, `xxd` and `stellar` that record their argv, so a run needs no Stellar
network, no funded account and no real key.

What is proven:

* a secret seed never reaches a child process argument (DS-15), stdout or stderr;
* `bash -x` around the key-handling script does not print the seed (DS-16);
* the private temp workspace is removed on success and on failure (DS-17), and
  an explicit secret file is written with mode 600.

These tests never deploy, never rotate a key and never touch the repository's
`deployed/` state: every run happens in a throwaway copy.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import stat
import struct
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = REPO_ROOT / "stellar_contracts" / "scripts"

# A valid-looking secret seed shape (S + 55 base32 chars). Used to prove the
# inline-secret guard rejects it; it is not a real key.
FAKE_SEED = "S" + "A" * 55
FAKE_ADDRESS = "G" + "A" * 55
# The constructor takes the Compliant-ID registry, the mint signer key and the
# payment-token allowlist, so deploy.sh requires them on the command line.
FAKE_REGISTRY = "C" + "B" * 55
FAKE_SIGNER_KEY = "a" * 64


def _constructor_args() -> list[str]:
    """Flags the current 8-argument constructor requires, with dummy values."""
    return [
        "--compliance-registry", FAKE_REGISTRY,
        "--signer-key", FAKE_SIGNER_KEY,
    ]


# ---------------------------------------------------------------------------
# Strkey helpers (no stellar_sdk dependency)
# ---------------------------------------------------------------------------


def _crc16_xmodem(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def _to_strkey(version_byte: int, payload: bytes) -> str:
    body = bytes([version_byte]) + payload
    checksum = struct.pack("<H", _crc16_xmodem(body))
    return base64.b32encode(body + checksum).decode("ascii").rstrip("=")


def _seed_and_public(pem: Path) -> tuple[str, str]:
    """Return (raw seed hex, raw public hex) for an Ed25519 PEM."""
    der = subprocess.run(
        ["openssl", "pkey", "-in", str(pem), "-outform", "DER"],
        check=True,
        capture_output=True,
    ).stdout
    pub_der = subprocess.run(
        ["openssl", "pkey", "-in", str(pem), "-pubout", "-outform", "DER"],
        check=True,
        capture_output=True,
    ).stdout
    return der[-32:].hex(), pub_der[-32:].hex()


# ---------------------------------------------------------------------------
# Environment fixtures
# ---------------------------------------------------------------------------


def _write_shim(directory: Path, name: str, target: str, log: Path) -> None:
    """Record argv and delegate to the real binary."""
    shim = directory / name
    shim.write_text(
        "#!/usr/bin/env bash\n"
        'printf \'%s\\0\' "${0##*/}" "$@" >> "$ARGV_LOG"\n'
        'printf \'\\n\' >> "$ARGV_LOG"\n'
        f'exec "{target}" "$@"\n'
    )
    shim.chmod(0o755)


def _write_stellar_stub(directory: Path, log: Path, *, deploy_ok: bool = True) -> None:
    """Minimal `stellar` CLI: build/upload/deploy/keys address.

    Every invocation is recorded so the test can assert no argument carries a
    secret. Nothing touches a network.
    """
    stub = directory / "stellar"
    stub.write_text(
        "#!/usr/bin/env bash\n"
        'printf \'%s\\0\' "${0##*/}" "$@" >> "$ARGV_LOG"\n'
        'printf \'\\n\' >> "$ARGV_LOG"\n'
        "set -euo pipefail\n"
        'if [[ "$1" == "contract" && "$2" == "build" ]]; then\n'
        '  mkdir -p "$PWD/target/wasm32v1-none/release"\n'
        '  printf "wasm" > "$PWD/target/wasm32v1-none/release/lunarxy_token.wasm"\n'
        '  exit 0\n'
        "fi\n"
        'if [[ "$1" == "contract" && "$2" == "upload" ]]; then\n'
        f'  printf "%s\\n" "{64 * "b"}"\n'
        "  exit 0\n"
        "fi\n"
        'if [[ "$1" == "contract" && "$2" == "deploy" ]]; then\n'
        + (
            f'  printf "%s\\n" "C{55 * "B"}"\n'
            "  exit 0\n"
            if deploy_ok
            else '  echo "deploy failed" >&2\n  exit 1\n'
        )
        + "fi\n"
        'if [[ "$1" == "keys" && "$2" == "address" ]]; then\n'
        f'  printf "%s\\n" "{FAKE_ADDRESS}"\n'
        "  exit 0\n"
        "fi\n"
        'echo "unexpected stellar invocation: $*" >&2\n'
        "exit 1\n"
    )
    stub.chmod(0o755)


@pytest.fixture()
def sandbox(tmp_path: Path):
    """PATH shims plus a private TMPDIR probe, shared by every run."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    argv_log = tmp_path / "argv.log"
    argv_log.touch()

    for tool in ("openssl", "python3", "xxd"):
        real = shutil.which(tool)
        if real is None:
            pytest.skip(f"{tool} is required for the deployment script harness")
        _write_shim(bin_dir, tool, real, argv_log)

    tmpdir_probe = tmp_path / "tmp"
    tmpdir_probe.mkdir()

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    env["TMPDIR"] = str(tmpdir_probe)
    env["ARGV_LOG"] = str(argv_log)

    return {
        "bin": bin_dir,
        "argv_log": argv_log,
        "tmpdir": tmpdir_probe,
        "env": env,
    }


def _run(script: Path, args: list[str], env: dict, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(script), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        **kwargs,
    )


def _argv_entries(log: Path) -> list[list[str]]:
    entries = []
    for line in log.read_bytes().split(b"\n"):
        if not line:
            continue
        fields = [f.decode("utf-8", "replace") for f in line.split(b"\0")]
        entries.append([f for f in fields if f != ""])
    return entries


@pytest.fixture()
def ed25519_pem(tmp_path: Path) -> Path:
    if shutil.which("openssl") is None:
        pytest.skip("openssl is required to synthesise a test key")
    pem = tmp_path / "signer.pem"
    subprocess.run(
        ["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(pem)],
        check=True,
        capture_output=True,
    )
    pem.chmod(0o600)
    return pem


def _throwaway_contracts(tmp_path: Path) -> Path:
    """Copy scripts/ and an empty deployed/ into a temp project root."""
    root = tmp_path / "contracts"
    shutil.copytree(SCRIPTS, root / "scripts")
    (root / "deployed").mkdir()
    return root


# ---------------------------------------------------------------------------
# DS-15 — no secret in process arguments
# ---------------------------------------------------------------------------


def test_no_secret_in_process_arguments(sandbox, ed25519_pem, tmp_path):
    """The seed travels on stdin; no child process sees it in argv."""
    seed_hex, _ = _seed_and_public(ed25519_pem)
    seed_strkey = _to_strkey(18 << 3, bytes.fromhex(seed_hex))

    out = tmp_path / "seed.txt"
    result = _run(
        SCRIPTS / "pem-to-strkey.sh",
        ["--pem", str(ed25519_pem), "--out", str(out)],
        sandbox["env"],
    )
    assert result.returncode == 0, result.stderr

    entries = _argv_entries(sandbox["argv_log"])
    assert entries, "no shimmed command ran; the harness did not exercise the script"
    assert any(entry[0] == "openssl" for entry in entries)
    assert any(entry[0] == "python3" for entry in entries)

    flat = [arg for entry in entries for arg in entry]
    assert seed_hex not in flat
    assert seed_strkey not in flat
    assert all("S" + "A" * 55 != arg for arg in flat)

    # The recorded argv must never contain the seed's base32 body either.
    seed_body = seed_strkey[1:]
    assert all(seed_body not in arg for arg in flat)


def test_secret_is_not_written_to_stdout_or_stderr(sandbox, ed25519_pem, tmp_path):
    """Neither stream ever carries the seed, and stdout is only the public key."""
    seed_hex, pub_hex = _seed_and_public(ed25519_pem)
    seed_strkey = _to_strkey(18 << 3, bytes.fromhex(seed_hex))
    public_strkey = _to_strkey(6 << 3, bytes.fromhex(pub_hex))

    result = _run(
        SCRIPTS / "pem-to-strkey.sh",
        ["--pem", str(ed25519_pem), "--out", str(tmp_path / "seed.txt")],
        sandbox["env"],
    )
    assert result.returncode == 0, result.stderr

    assert seed_strkey not in result.stdout
    assert seed_strkey not in result.stderr
    assert seed_hex not in result.stdout
    assert seed_hex not in result.stderr
    assert seed_strkey[1:] not in result.stdout + result.stderr

    # The machine-readable contract is the public key only.
    assert result.stdout.strip() == public_strkey

    # And the seed did land in the requested file, so the conversion is real.
    assert (tmp_path / "seed.txt").read_text().strip() == seed_strkey


# ---------------------------------------------------------------------------
# DS-16 — tracing is disabled around secret use
# ---------------------------------------------------------------------------


def test_xtrace_disabled_around_secret_use(sandbox, ed25519_pem, tmp_path):
    """`bash -x script` must not print the seed at any point."""
    seed_hex, _ = _seed_and_public(ed25519_pem)
    seed_strkey = _to_strkey(18 << 3, bytes.fromhex(seed_hex))

    result = subprocess.run(
        ["bash", "-x", str(SCRIPTS / "pem-to-strkey.sh"),
         "--pem", str(ed25519_pem), "--out", str(tmp_path / "seed.txt")],
        env=sandbox["env"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr

    # Proof the guard ran rather than the trace simply missing the value.
    assert "tracing disabled" in result.stderr
    assert seed_strkey not in result.stdout + result.stderr
    assert seed_hex not in result.stdout + result.stderr


def test_no_script_enables_xtrace():
    """A script must opt into tracing, never ship with it, when keys are handled."""
    offenders = [
        path.name
        for path in sorted(SCRIPTS.glob("*.sh"))
        if "set -x" in path.read_text().splitlines()
    ]
    assert offenders == []


# ---------------------------------------------------------------------------
# DS-17 — temporary secret material is removed
# ---------------------------------------------------------------------------


def test_temp_secret_files_removed_on_exit_and_failure(sandbox, tmp_path):
    """The private workspace is gone after a successful and a failed deploy."""
    root = _throwaway_contracts(tmp_path)
    _write_stellar_stub(sandbox["bin"], sandbox["argv_log"], deploy_ok=True)

    args = [
        "deploy",
        "--network", "testnet",
        "--source", "dev_account",
        "--admins", ",".join([FAKE_ADDRESS] * 3),
        "--threshold", "2",
        "--name", "LUNARXY",
        "--symbol", "LUNARXY",
        *_constructor_args(),
    ]
    ok = _run(root / "scripts" / "deploy.sh", args, sandbox["env"])
    assert ok.returncode == 0, ok.stderr
    assert ok.stdout.strip() == "C" + "B" * 55
    assert (root / "deployed" / "testnet.env").is_file()

    # Nothing survived in the temp workspace.
    assert list(sandbox["tmpdir"].iterdir()) == []

    # A failing deploy must clean up too (the trap, not the happy path).
    _write_stellar_stub(sandbox["bin"], sandbox["argv_log"], deploy_ok=False)
    failed = _run(root / "scripts" / "deploy.sh", args, sandbox["env"])
    assert failed.returncode != 0
    assert "deploy failed" in failed.stderr
    assert list(sandbox["tmpdir"].iterdir()) == []


def test_no_predictable_temp_paths():
    """A `$$`-based /tmp name can be pre-created by another local user."""
    offenders = []
    for path in sorted(SCRIPTS.glob("*.sh")):
        text = path.read_text()
        if "/tmp/" in text and "$$" in text:
            offenders.append(path.name)
    assert offenders == []


def test_secret_output_file_is_owner_only(sandbox, ed25519_pem, tmp_path):
    out = tmp_path / "seed.txt"
    result = _run(
        SCRIPTS / "pem-to-strkey.sh",
        ["--pem", str(ed25519_pem), "--out", str(out)],
        sandbox["env"],
    )
    assert result.returncode == 0, result.stderr
    assert stat.S_IMODE(out.stat().st_mode) == 0o600

    # Existing file is not silently overwritten.
    again = _run(
        SCRIPTS / "pem-to-strkey.sh",
        ["--pem", str(ed25519_pem), "--out", str(out)],
        sandbox["env"],
    )
    assert again.returncode != 0
    assert "--force" in again.stderr


# ---------------------------------------------------------------------------
# Entry points accept no secret, and mask what CI would print
# ---------------------------------------------------------------------------


def test_inline_secret_seed_is_rejected(sandbox, tmp_path):
    """A seed passed as --source is refused before any external call."""
    root = _throwaway_contracts(tmp_path)
    _write_stellar_stub(sandbox["bin"], sandbox["argv_log"], deploy_ok=True)

    cases = [
        (root / "scripts" / "deploy.sh",
         ["deploy", "--network", "testnet", "--source", FAKE_SEED,
          "--admins", ",".join([FAKE_ADDRESS] * 3), "--threshold", "2",
          "--name", "L", "--symbol", "L"]),
        (root / "scripts" / "mint.sh",
         ["mint", "--contract-id", "C" + "B" * 55, "--source", FAKE_SEED,
          "--to", FAKE_ADDRESS, "--amount", "1"]),
        (root / "scripts" / "upgrade-lunarxy-token.sh",
         ["--network", "testnet", "--source", FAKE_SEED]),
    ]

    for script, args in cases:
        result = _run(script, args, sandbox["env"])
        assert result.returncode != 0, f"{script.name} accepted an inline secret"
        assert "secret seed" in result.stderr, script.name
        assert FAKE_SEED not in result.stdout + result.stderr

    # The seed was never handed to a child process.
    flat = [arg for entry in _argv_entries(sandbox["argv_log"]) for arg in entry]
    assert FAKE_SEED not in flat


def test_ci_masking_emits_github_redaction(sandbox):
    """GITHUB_ACTIONS=true makes the library mask values on stderr only."""
    lib = SCRIPTS / "lib" / "secret-safety.sh"
    env = {**sandbox["env"], "GITHUB_ACTIONS": "true"}
    result = subprocess.run(
        ["bash", "-c", f'. "{lib}"; ci_mask "{FAKE_SEED}"'],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert f"::add-mask::{FAKE_SEED}" in result.stderr
    assert result.stdout == ""

    # Outside GitHub Actions nothing is emitted (no accidental leak elsewhere).
    plain = subprocess.run(
        ["bash", "-c", f'. "{lib}"; ci_mask "{FAKE_SEED}"'],
        env={**sandbox["env"], "GITHUB_ACTIONS": ""},
        capture_output=True,
        text=True,
    )
    assert plain.stdout == "" and plain.stderr == ""


def test_deploy_scripts_use_the_shared_convention():
    """Every key-handling script sources lib/secret-safety.sh."""
    for name in ("pem-to-strkey.sh", "set-signer-key.sh", "deploy.sh",
                 "deploy-compliant-id.sh", "mint.sh", "upgrade-lunarxy-token.sh"):
        text = (SCRIPTS / name).read_text()
        assert "lib/secret-safety.sh" in text, name
