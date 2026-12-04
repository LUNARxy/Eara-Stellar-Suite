#!/usr/bin/env bash
# Test scripts/verify-log-encryption.sh with PATH shims for docker, findmnt and lsblk.
#
# The script must not be validated against the host it happens to run on: this test fabricates
# a LUKS host, a plaintext host, an LVM-on-LUKS stack and an absent daemon, and asserts the
# verdict and exit code for each. It needs bash and python3 (for JSON validation); it does not
# need Docker, root or a real encrypted volume, and it leaves nothing behind.
#
# Usage: docker/tests/verify_log_encryption_test.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$REPO_ROOT/scripts/verify-log-encryption.sh"
WORK="$(mktemp -d)"
BIN="$WORK/bin"
mkdir -p "$BIN"
trap 'rm -rf "$WORK"' EXIT

if [ ! -x "$SCRIPT" ]; then
    printf 'FAIL script is missing or not executable: %s\n' "$SCRIPT" >&2
    exit 1
fi

failures=0
pass() { printf 'ok   %s\n' "$1"; }
fail() { printf 'FAIL %s\n' "$1"; failures=$((failures + 1)); }

# ── Shims ────────────────────────────────────────────────────────────────────
# The shims answer only the exact invocations the script makes; anything else fails loudly so a
# future change to the script cannot silently pass against a stale fake.

cat > "$BIN/docker" <<'SHIM'
#!/usr/bin/env bash
if [ "${FAKE_DOCKER_MISSING:-0}" = "1" ]; then
    echo "Cannot connect to the Docker daemon at unix:///var/run/docker.sock." >&2
    exit 1
fi
case "$*" in
    *'{{.DockerRootDir}}'*) printf '%s\n' "${FAKE_DOCKER_ROOT:-/home/docker_data/docker}" ;;
    *)
        echo "docker shim: unsupported invocation: $*" >&2
        exit 1
        ;;
esac
SHIM

cat > "$BIN/findmnt" <<'SHIM'
#!/usr/bin/env bash
if [ "${FAKE_FINDMNT_MISSING:-0}" = "1" ]; then
    exit 1
fi
field=""
while [ $# -gt 0 ]; do
    case "$1" in
        -o) field="$2"; shift 2 ;;
        -T) shift 2 ;;
        *) shift ;;
    esac
done
case "$field" in
    SOURCE)  printf '%s\n' "${FAKE_SOURCE:-}" ;;
    TARGET)  printf '%s\n' "${FAKE_TARGET:-}" ;;
    FSTYPE)  printf '%s\n' "${FAKE_FSTYPE:-}" ;;
    *)
        echo "findmnt shim: unsupported field: $field" >&2
        exit 1
        ;;
esac
SHIM

cat > "$BIN/lsblk" <<'SHIM'
#!/usr/bin/env bash
# `-sno TYPE` prints the parent stack; `-no TYPE` prints the device's own type.
stack=0
for arg in "$@"; do
    case "$arg" in
        -s*) stack=1 ;;
    esac
done
if [ "$stack" -eq 1 ]; then
    printf '%s\n' ${FAKE_LSBLK_STACK:-part}
else
    printf '%s\n' ${FAKE_LSBLK_TYPE:-part}
fi
SHIM

chmod +x "$BIN/docker" "$BIN/findmnt" "$BIN/lsblk"

# ── Harness ──────────────────────────────────────────────────────────────────
RUN_OUT=""
RUN_CODE=0

# run <VAR=value>... <args to the script>
# Variable assignments are passed to `env`; anything else is passed to the script.
run() {
    local envs=() args=() arg
    for arg in "$@"; do
        case "$arg" in
            [A-Za-z_][A-Za-z0-9_]*=*) envs+=("$arg") ;;
            *) args+=("$arg") ;;
        esac
    done
    RUN_OUT=""
    RUN_CODE=0
    RUN_OUT="$(env PATH="$BIN:$PATH" "${envs[@]}" "$SCRIPT" "${args[@]}" 2>&1)" || RUN_CODE=$?
}

expect_exit() {
    local expected="$1" label="$2"
    if [ "$RUN_CODE" -eq "$expected" ]; then
        pass "$label (exit $expected)"
    else
        fail "$label (expected exit $expected, got $RUN_CODE)"
        printf '     output: %s\n' "$RUN_OUT"
    fi
}

expect_contains() {
    local needle="$1" label="$2"
    case "$RUN_OUT" in
        *"$needle"*) pass "$label" ;;
        *)
            fail "$label (output does not contain '$needle')"
            printf '     output: %s\n' "$RUN_OUT"
            ;;
    esac
}

# json_field <path expression> — json.load then dotted lookup, so a malformed object fails loudly.
json_field() {
    python3 -c '
import json, sys
doc = json.load(sys.stdin)
for key in sys.argv[1].split("."):
    doc = doc[key]
print(doc if not isinstance(doc, bool) else str(doc).lower())
' "$1"
}

# ── Cases ────────────────────────────────────────────────────────────────────
LUKS_DEV="/dev/mapper/luks-4f8ee294-e284-4565-9dfc-359f1e9a21c6"

run FAKE_SOURCE="$LUKS_DEV" FAKE_FSTYPE=ext4 FAKE_TARGET=/home \
    FAKE_LSBLK_TYPE=crypt FAKE_LSBLK_STACK=$'crypt\npart\ndisk' 
expect_exit 0 "LUKS/dm-crypt host passes"
expect_contains "PASS" "LUKS host prints PASS"
expect_contains "$LUKS_DEV" "LUKS host names the mapped device"

# Same filesystem, device named /dev/dm-0 with the crypt type only in sysfs-free lsblk output.
run FAKE_SOURCE=/dev/dm-0 FAKE_FSTYPE=ext4 FAKE_TARGET=/home \
    FAKE_LSBLK_TYPE=empty FAKE_LSBLK_STACK=$'crypt\npart\ndisk' 
expect_exit 0 "dm-crypt detected through the device stack (/dev/dm-N naming)"

# LVM logical volume on top of LUKS: the volume itself is 'lvm', crypt is its parent.
run FAKE_SOURCE=/dev/mapper/vg-eralogs FAKE_FSTYPE=ext4 FAKE_TARGET=/home \
    FAKE_LSBLK_TYPE=lvm FAKE_LSBLK_STACK=$'lvm\ncrypt\npart\ndisk' 
expect_exit 0 "LVM-on-LUKS passes"

run FAKE_SOURCE=/dev/sda1 FAKE_FSTYPE=ext4 FAKE_TARGET=/ \
    FAKE_LSBLK_TYPE=part FAKE_LSBLK_STACK=$'part\ndisk' 
expect_exit 2 "plain ext4 fails"
expect_contains "FAIL" "plain ext4 prints FAIL"
expect_contains "Remediation" "plain ext4 prints remediation"
expect_contains "/dev/sda1" "plain ext4 names the device"

run FAKE_SOURCE=nfs-server:/exports/docker FAKE_FSTYPE=nfs4 FAKE_TARGET=/var/lib/docker \
    FAKE_LSBLK_TYPE=part FAKE_LSBLK_STACK=part 
expect_exit 2 "network storage fails (not a block device)"

run FAKE_DOCKER_MISSING=1 
expect_exit 3 "absent Docker daemon exits 3"
expect_contains "UNAVAILABLE" "absent Docker daemon says why"

run FAKE_FINDMNT_MISSING=1 
expect_exit 2 "missing findmnt fails closed"

# ── JSON ─────────────────────────────────────────────────────────────────────
run FAKE_SOURCE="$LUKS_DEV" FAKE_FSTYPE=ext4 FAKE_TARGET=/home \
    FAKE_LSBLK_TYPE=crypt FAKE_LSBLK_STACK=crypt --json
expect_exit 0 "JSON pass exits 0"
if [ "$RUN_CODE" -eq 0 ] && [ "$(printf '%s' "$RUN_OUT" | json_field status)" = "pass" ]; then
    pass "JSON pass has status=pass"
else
    fail "JSON pass has status=pass"
    printf '     output: %s\n' "$RUN_OUT"
fi
if printf '%s' "$RUN_OUT" | json_field crypt | grep -qx true; then
    pass "JSON pass has crypt=true"
else
    fail "JSON pass has crypt=true"
fi
if printf '%s' "$RUN_OUT" | json_field device | grep -qx "$LUKS_DEV"; then
    pass "JSON pass reports the device"
else
    fail "JSON pass reports the device"
fi

run FAKE_SOURCE=/dev/sda1 FAKE_FSTYPE=ext4 FAKE_TARGET=/ \
    FAKE_LSBLK_TYPE=part FAKE_LSBLK_STACK=part --json
expect_exit 2 "JSON fail exits 2"
if [ "$RUN_CODE" -eq 2 ] && [ "$(printf '%s' "$RUN_OUT" | json_field status)" = "fail" ]; then
    pass "JSON fail has status=fail"
else
    fail "JSON fail has status=fail"
    printf '     output: %s\n' "$RUN_OUT"
fi
if [ "$(printf '%s' "$RUN_OUT" | json_field remediation)" != "None" ]; then
    pass "JSON fail carries a remediation"
else
    fail "JSON fail carries a remediation"
fi

run FAKE_DOCKER_MISSING=1 --json
expect_exit 3 "JSON unavailable exits 3"
if [ "$RUN_CODE" -eq 3 ] && [ "$(printf '%s' "$RUN_OUT" | json_field status)" = "unavailable" ]; then
    pass "JSON unavailable is still valid JSON with status=unavailable"
else
    fail "JSON unavailable is still valid JSON with status=unavailable"
    printf '     output: %s\n' "$RUN_OUT"
fi

# ── Quiet and usage ──────────────────────────────────────────────────────────
run FAKE_SOURCE="$LUKS_DEV" FAKE_FSTYPE=ext4 FAKE_TARGET=/home \
    FAKE_LSBLK_TYPE=crypt FAKE_LSBLK_STACK=crypt --quiet
expect_exit 0 "quiet pass exits 0"
if [ -z "$RUN_OUT" ]; then
    pass "quiet prints nothing"
else
    fail "quiet prints nothing"
    printf '     output: %s\n' "$RUN_OUT"
fi

run --help
expect_exit 0 "--help exits 0"
expect_contains "verify-log-encryption.sh" "--help documents the script"

run --bogus
expect_exit 64 "unknown argument exits 64"

# ── Result ───────────────────────────────────────────────────────────────────
echo
if [ "$failures" -eq 0 ]; then
    echo "log-encryption verification: all checks passed"
    exit 0
fi
printf 'log-encryption verification: %d check(s) failed\n' "$failures"
exit 1
