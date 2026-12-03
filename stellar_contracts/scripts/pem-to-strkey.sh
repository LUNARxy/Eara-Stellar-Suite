#!/usr/bin/env bash
# =============================================================================
# pem-to-strkey.sh — Convert an Ed25519 PEM private key to a Stellar Strkey seed
#
# Extracts the raw 32-byte Ed25519 seed from an OpenSSL PEM file and writes the
# Stellar-compatible Strkey secret (S...) to a 600-permission file. The seed is
# never printed and never passed as a process argument.
#
# Usage:
#   ./scripts/pem-to-strkey.sh --out <path> [--pem path/to/private.pem] [--force]
#
# Flags:
#   --pem <path>    Ed25519 private key PEM file (default: ./private.pem).
#                   Must not be readable by group/other (chmod 600).
#   --out <path>    Where to write the S... seed (created with mode 600).
#                   Refuses to overwrite unless --force is given.
#   --force         Overwrite an existing --out file.
#
# Output:
#   stdout: the public key (G...), safe to log and to copy into the console.
#   stderr: the public key, the raw public hex and a reminder to delete --out.
#
# The preferred path for a signing key is the `stellar keys` keyring, not a PEM:
#   stellar keys add <profile>          # prompts for the secret without echo
# A PEM only needs converting when a key was generated outside the keyring.
# =============================================================================

set -euo pipefail

# ---------------------------------------------------------------------------
# Colour helpers
# ---------------------------------------------------------------------------
if [ -t 2 ]; then
  RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
  CYAN='\033[0;36m'; BOLD='\033[1m'; RESET='\033[0m'
else
  RED=''; GREEN=''; YELLOW=''; CYAN=''; BOLD=''; RESET=''
fi

log_info()    { echo -e "${CYAN}[INFO]${RESET}  $*" >&2; }
log_success() { echo -e "${GREEN}[OK]${RESET}    $*" >&2; }
log_warn()    { echo -e "${YELLOW}[WARN]${RESET}  $*" >&2; }
log_error()   { echo -e "${RED}[ERROR]${RESET} $*" >&2; }
die()         { log_error "$*"; exit 1; }
header()      { echo -e "\n${BOLD}==> $*${RESET}" >&2; }

# ---------------------------------------------------------------------------
# Paths and shared secret-safety helpers
# ---------------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
# shellcheck source=lib/secret-safety.sh
. "${SCRIPT_DIR}/lib/secret-safety.sh"

# This script reads a private key; tracing would print every intermediate value.
disable_xtrace

PEM="${REPO_ROOT}/private.pem"
OUT=""
FORCE=0

# ---------------------------------------------------------------------------
# Arg parsing
# ---------------------------------------------------------------------------
while [[ $# -gt 0 ]]; do
  case "$1" in
    --pem)     PEM="$2";  shift 2 ;;
    --out)     OUT="$2";  shift 2 ;;
    --force)   FORCE=1;   shift ;;
    --help|-h)
      sed -n '/^# Usage:/,/^# ====/p' "$0" | grep '^#' | sed 's/^# \?//'
      exit 0 ;;
    *) die "Unknown flag: $1. Use --help for usage." ;;
  esac
done

# ---------------------------------------------------------------------------
# Prerequisite checks
# ---------------------------------------------------------------------------
command -v openssl &>/dev/null || die "'openssl' not found."
command -v xxd     &>/dev/null || die "'xxd' not found."
command -v python3 &>/dev/null || die "'python3' not found."

# ---------------------------------------------------------------------------
# Validate the key file: it holds a private key, so it must be private.
# ---------------------------------------------------------------------------
require_private_file "$PEM"

KEY_TYPE=$(openssl pkey -in "$PEM" -text -noout 2>/dev/null | grep 'ED25519' || true)
[[ -n "$KEY_TYPE" ]] || die "The PEM file does not appear to be an Ed25519 key: ${PEM}"

# ---------------------------------------------------------------------------
# Extract the raw 32-byte seed and public key.
# Both come through a pipe: no temp file and no argv entry ever holds them.
# DER layout: 16-byte ASN.1 header + 32-byte seed (48 bytes total).
# ---------------------------------------------------------------------------
RAW_SEED_HEX=$(openssl pkey -in "$PEM" -outform DER 2>/dev/null | tail -c 32 | xxd -p -c 32)
[[ ${#RAW_SEED_HEX} -eq 64 ]] || die "Failed to extract 32-byte seed (got ${#RAW_SEED_HEX} hex chars, expected 64)."

RAW_PUB_HEX=$(openssl pkey -in "$PEM" -pubout -outform DER 2>/dev/null | tail -c 32 | xxd -p -c 32)
[[ ${#RAW_PUB_HEX} -eq 64 ]] || die "Failed to extract 32-byte public key (got ${#RAW_PUB_HEX} hex chars, expected 64)."

header "Converting PEM to Stellar Strkey"
log_info "PEM file:       ${PEM}"
log_info "Raw pub  (hex): ${RAW_PUB_HEX}"
log_info "Raw seed:       (not printed)"

# ---------------------------------------------------------------------------
# Convert to Strkey. The program is passed with -c (it contains no secret);
# the seed and public hex arrive on stdin, so neither appears in argv.
# The program never prints its inputs, only the derived keys, and reports a
# mismatch with public values only.
# ---------------------------------------------------------------------------
PY_PROG=$(cat <<'PYEOF'
import base64, struct, sys

lines = sys.stdin.read().split()
if len(lines) != 2:
    sys.exit("expected two hex values on stdin")
raw_seed = bytes.fromhex(lines[0])
raw_pub = bytes.fromhex(lines[1])
if len(raw_seed) != 32 or len(raw_pub) != 32:
    sys.exit("expected two 32-byte hex values on stdin")

try:
    from stellar_sdk import Keypair
    kp = Keypair.from_raw_ed25519_seed(raw_seed)
    secret = kp.secret
    public = kp.public_key
except ImportError:
    # Fallback: pure-Python Strkey encoding (no external dependencies)
    def crc16_xmodem(data: bytes) -> int:
        crc = 0x0000
        for byte in data:
            crc ^= byte << 8
            for _ in range(8):
                if crc & 0x8000:
                    crc = (crc << 1) ^ 0x1021
                else:
                    crc <<= 1
                crc &= 0xFFFF
        return crc

    def to_strkey(version_byte: int, payload: bytes) -> str:
        body = bytes([version_byte]) + payload
        checksum = struct.pack('<H', crc16_xmodem(body))
        return base64.b32encode(body + checksum).decode('ascii').rstrip('=')

    # Stellar Strkey version bytes are the type enum left-shifted by 3:
    #   seed (S...)    = 18 << 3 = 144 (0x90)
    #   account (G...) =  6 << 3 =  48 (0x30)
    secret = to_strkey(18 << 3, raw_seed)
    public = to_strkey(6 << 3, raw_pub)

# Verify that the seed derives the public key OpenSSL extracted. Only public
# values are printed on mismatch.
try:
    from stellar_sdk import Keypair as _Kp
    derived = _Kp.from_secret(secret).raw_public_key().hex()
    if derived != raw_pub.hex():
        print("public key mismatch: seed does not match the PEM", file=sys.stderr)
        sys.exit(1)
except ImportError:
    pass

print(secret)
print(public)
PYEOF
)

if ! CONVERTED=$(printf '%s\n%s\n' "$RAW_SEED_HEX" "$RAW_PUB_HEX" | python3 -c "$PY_PROG"); then
  die "Python conversion failed."
fi

SECRET_KEY=$(printf '%s\n' "$CONVERTED" | sed -n '1p')
PUBLIC_KEY=$(printf '%s\n' "$CONVERTED" | sed -n '2p')
CONVERTED=""

[[ -n "$SECRET_KEY" && -n "$PUBLIC_KEY" ]] || die "Python conversion produced an empty key."

# Redact the seed if anything later echoes it inside a GitHub Actions log.
ci_mask "$SECRET_KEY" "$RAW_SEED_HEX"

# ---------------------------------------------------------------------------
# Persist the seed only to an explicitly requested, owner-only file.
# ---------------------------------------------------------------------------
if [[ -n "$OUT" ]]; then
  if [[ -e "$OUT" && "$FORCE" -ne 1 ]]; then
    die "${OUT} already exists. Pass --force to overwrite it."
  fi
  ( umask 077 && printf '%s\n' "$SECRET_KEY" > "$OUT" ) || die "Could not write ${OUT}."
  chmod 600 "$OUT"
  log_success "Secret seed written to ${OUT} (mode 600)."
  log_warn "Delete it as soon as it is imported: rm -f ${OUT}"
else
  log_warn "No --out given: the secret seed was not written anywhere and is not shown."
  log_info  "Re-run with --out <path> to store it in a 600-permission file."
fi

SECRET_KEY=""

# ---------------------------------------------------------------------------
# Summary — public values only
# ---------------------------------------------------------------------------
echo >&2
log_success "Public key (G...): ${PUBLIC_KEY}"
echo >&2
log_info "Preferred: import the seed into the keyring instead of a file:"
echo -e "  stellar keys add <profile>            # prompts for the S... seed" >&2
echo -e "  stellar keys address <profile>        # must print ${PUBLIC_KEY}" >&2
echo >&2
log_info "Propose the rotation with the governance console or:"
echo -e "  ./scripts/set-signer-key.sh propose --network testnet --source <admin> --signer-key ${RAW_PUB_HEX}" >&2

# Print only the public key to stdout for scripting.
echo "$PUBLIC_KEY"
