#!/usr/bin/env bash
# Verify that Docker's log storage sits on an encrypted (LUKS/dm-crypt) filesystem.
#
# The json-file driver writes plaintext lines under DockerRootDir, so "encryption at rest" for
# container logs is a property of the filesystem, not of this repository. This script resolves
# DockerRootDir, resolves the block device that backs it (findmnt) and decides whether that
# device, or anything below it in the stack, is a dm-crypt mapping (LUKS).
#
# Decision 15 / deviation D-06: docs/security-traceability.md, docs/log-retention.md §5.
#
# Read-only: it runs `docker info`, `findmnt` and `lsblk` and prints a verdict. It creates or
# modifies nothing. It does not need root: the Docker socket plus /proc/self/mountinfo and
# /sys/class/block are enough.
#
# Exit codes:
#   0  PASS  DockerRootDir is on (or under) dm-crypt/LUKS
#   2  FAIL  the filesystem is not encrypted, or the answer cannot be established
#            (fail-closed: "unknown" never passes)
#   3  Docker is unavailable: no CLI, or the daemon cannot be reached
#  64  usage error
#
# Usage: scripts/verify-log-encryption.sh [--json] [--quiet]

set -euo pipefail

PROG="$(basename "$0")"
JSON=0
QUIET=0

usage() {
    cat <<'EOF'
Usage: scripts/verify-log-encryption.sh [--json] [--quiet]

Verify that Docker's log storage (DockerRootDir) is backed by a LUKS/dm-crypt device.

Options:
  --json    print one machine-readable JSON object instead of prose
  --quiet   print nothing; use the exit code only
  -h, --help  show this help

Exit codes:
  0   PASS   DockerRootDir is on (or under) dm-crypt/LUKS
  2   FAIL   not encrypted, or the backing device cannot be established (fail-closed)
  3   Docker is unavailable (no CLI or daemon unreachable)
  64  usage error

Read-only. Does not need root. See docs/log-retention.md §5.
EOF
}

# ── JSON helpers ─────────────────────────────────────────────────────────────
# Only paths, device names and short sentences are emitted; no secret is read or printed.
json_str() {
    local s="$1"
    s="${s//\\/\\\\}"
    s="${s//\"/\\\"}"
    s="${s//$'\t'/\\t}"
    s="${s//$'\n'/\\n}"
    printf '"%s"' "$s"
}

# report <status> <detail> <remediation>
# status: pass | fail | unavailable ; empty remediation is emitted as null.
report() {
    local status="$1" detail="$2" remediation="$3" crypt="false"
    [ "$status" = "pass" ] && crypt="true"

    if [ "$QUIET" -eq 1 ]; then
        return 0
    fi

    if [ "$JSON" -eq 1 ]; then
        local rem_json="null" rem_text
        if [ -n "$remediation" ]; then
            # One line, so the JSON stays compact for automation; the prose form keeps the layout.
            rem_text="$(printf '%s' "$remediation" | tr '\n' ' ' | sed 's/[[:space:]]\{1,\}/ /g; s/^ //; s/ $//')"
            rem_json="$(json_str "$rem_text")"
        fi
        printf '{"check":"log-encryption","status":%s,"docker_root_dir":%s,"device":%s,"filesystem":%s,"mountpoint":%s,"crypt":%s,"detail":%s,"remediation":%s}\n' \
            "$(json_str "$status")" \
            "$(json_str "${DOCKER_ROOT_DIR:-}")" \
            "$(json_str "${DEVICE:-}")" \
            "$(json_str "${FSTYPE:-}")" \
            "$(json_str "${MOUNTPOINT:-}")" \
            "$crypt" \
            "$(json_str "$detail")" \
            "$rem_json"
        return 0
    fi

    case "$status" in
        pass)
            printf 'PASS  %s is on %s (%s, mounted at %s), backed by dm-crypt/LUKS.\n' \
                "${DOCKER_ROOT_DIR:-?}" "${DEVICE:-?}" "${FSTYPE:-?}" "${MOUNTPOINT:-?}"
            ;;
        unavailable)
            printf 'UNAVAILABLE  %s\n' "$detail" >&2
            ;;
        *)
            printf 'FAIL  %s\n' "$detail" >&2
            if [ -n "$remediation" ]; then
                printf '%s\n' "$remediation" >&2
            fi
            ;;
    esac
}

REMEDIATION="$(cat <<'EOF'
      Container logs are written as plaintext by the json-file driver.
      Remediation (on the Docker host, not from this repository):
        1. Put a LUKS/dm-crypt volume under DockerRootDir, or move DockerRootDir onto one.
        2. Open it at boot (key file or TPM) so the mount is transparent to the daemon.
        3. Re-run this check; a production stack must not start until it exits 0.
      See docs/log-retention.md §5 for the model and the migration outline.
EOF
)"

# ── Argument parsing ─────────────────────────────────────────────────────────
while [ $# -gt 0 ]; do
    case "$1" in
        --json)   JSON=1 ;;
        --quiet)  QUIET=1 ;;
        -h|--help) usage; exit 0 ;;
        *)
            printf '%s: unknown argument: %s\n\n' "$PROG" "$1" >&2
            usage >&2
            exit 64
            ;;
    esac
    shift
done

DOCKER_ROOT_DIR=""
DEVICE=""
FSTYPE=""
MOUNTPOINT=""

# ── Docker ───────────────────────────────────────────────────────────────────
if ! command -v docker >/dev/null 2>&1; then
    report unavailable "the docker CLI is not installed or not on PATH" ""
    exit 3
fi

if ! DOCKER_ROOT_DIR="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null)"; then
    DOCKER_ROOT_DIR=""
    report unavailable "the Docker daemon is not reachable (docker info failed)" ""
    exit 3
fi

DOCKER_ROOT_DIR="${DOCKER_ROOT_DIR%$'\n'}"
if [ -z "$DOCKER_ROOT_DIR" ]; then
    report unavailable "docker info returned an empty DockerRootDir" ""
    exit 3
fi

# ── Resolve the backing filesystem ───────────────────────────────────────────
if ! command -v findmnt >/dev/null 2>&1; then
    report fail "DockerRootDir is $DOCKER_ROOT_DIR but findmnt is not available, so the backing device cannot be established." "$REMEDIATION"
    exit 2
fi

# One field per call: mount points and device names can contain spaces, and SOURCE,TARGET,FSTYPE
# on one line cannot be split reliably.
mnt_field() {
    # `|| true`: findmnt exits non-zero when the path is not mounted. The caller turns an empty
    # value into a FAIL; without this the assignment would abort the script under `set -e`.
    { findmnt -T "$DOCKER_ROOT_DIR" -n -o "$1" 2>/dev/null || true; } |
        head -n 1 | sed 's/^[[:space:]]*//; s/[[:space:]]*$//'
}

DEVICE="$(mnt_field SOURCE)"
FSTYPE="$(mnt_field FSTYPE)"
MOUNTPOINT="$(mnt_field TARGET)"

if [ -z "$DEVICE" ] || [ -z "$FSTYPE" ]; then
    report fail "DockerRootDir ($DOCKER_ROOT_DIR) does not resolve to a mounted filesystem. If the daemon has not created it yet, verify the mount that will hold it." "$REMEDIATION"
    exit 2
fi

# ── Decide whether the device stack contains dm-crypt ────────────────────────
# Three independent sources, cheapest first. Any positive answer is enough; a negative from
# all three is a FAIL. sysfs is authoritative for a device-mapper node and needs no privileges.
is_dm_crypt() {
    local dev="$1" name uuid

    case "$dev" in
        /dev/mapper/luks-*) return 0 ;;
    esac

    if command -v lsblk >/dev/null 2>&1; then
        lsblk -no TYPE "$dev" 2>/dev/null | grep -qx 'crypt' && return 0
        # -s walks the parent stack: catches LVM-on-LUKS and /dev/dm-N naming.
        lsblk -sno TYPE "$dev" 2>/dev/null | grep -qx 'crypt' && return 0
    fi

    name="$(readlink -f "$dev" 2>/dev/null || true)"
    name="$(basename "${name:-}")"
    if [ -n "$name" ] && [ -r "/sys/class/block/$name/dm/uuid" ]; then
        uuid="$(cat "/sys/class/block/$name/dm/uuid" 2>/dev/null || true)"
        case "$uuid" in
            CRYPT-*) return 0 ;;
        esac
    fi

    return 1
}

if is_dm_crypt "$DEVICE"; then
    report pass "DockerRootDir is on a dm-crypt/LUKS-backed filesystem." ""
    exit 0
fi

case "$DEVICE" in
    /dev/*) ;;
    *)
        report fail "DockerRootDir ($DOCKER_ROOT_DIR) is on '$DEVICE' ($FSTYPE), which is not a block device (overlayfs, tmpfs, network storage or similar). Run this check on the Docker host itself." "$REMEDIATION"
        exit 2
        ;;
esac

report fail "DockerRootDir ($DOCKER_ROOT_DIR) is on $DEVICE ($FSTYPE, mounted at $MOUNTPOINT), which is not dm-crypt/LUKS." "$REMEDIATION"
exit 2
