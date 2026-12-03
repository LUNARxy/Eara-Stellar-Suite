#!/usr/bin/env bash
# =============================================================================
# upgrade-lunarxy-token.sh — Upload a new lunarxy-token WASM
#
# Thin, safe wrapper: build, upload, and print the new hash. The upgrade itself
# still needs the multisig flow (propose_upgrade / approve_upgrade /
# execute_upgrade) because a single key must not be able to replace the code.
# Use ./scripts/deploy.sh upgrade for the propose step.
#
# Usage:
#   ./scripts/upgrade-lunarxy-token.sh [--network testnet|mainnet|local] [--source <profile>]
#
# Secrets are never accepted: --source is a `stellar keys` profile name.
# =============================================================================

set -euo pipefail

# ---------------------------------------------------------------------------
# Colour helpers — all log output goes to stderr
# ---------------------------------------------------------------------------
if [ -t 2 ]; then
  RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
  CYAN='\033[0;36m'; BOLD='\033[1m'; RESET='\033[0m'
else
  RED=''; GREEN=''; YELLOW=''; CYAN=''; BOLD=''; RESET=''
fi

info()    { echo -e "${CYAN}[INFO]${RESET}  $*" >&2; }
success() { echo -e "${GREEN}[OK]${RESET}    $*" >&2; }
error()   { echo -e "${RED}[ERROR]${RESET} $*" >&2; }
die()     { error "$*"; exit 1; }
header()  { echo -e "\n${BOLD}==> $*${RESET}" >&2; }

# ---------------------------------------------------------------------------
# Paths and shared secret-safety helpers
# ---------------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
WASM_PATH="${REPO_ROOT}/target/wasm32v1-none/release/lunarxy_token.wasm"
# shellcheck source=lib/secret-safety.sh
. "${SCRIPT_DIR}/lib/secret-safety.sh"

# ---------------------------------------------------------------------------
# Flags
# ---------------------------------------------------------------------------
NETWORK=""
SOURCE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --network) NETWORK="$2"; shift 2 ;;
    --source)  SOURCE="$2";  shift 2 ;;
    --help|-h)
      sed -n '/^# Usage:/,/^# ====/p' "$0" | grep '^#' | sed 's/^# \?//'
      exit 0 ;;
    *) die "Unknown flag: $1. Use --help for usage." ;;
  esac
done

[[ -z "$NETWORK" ]] && die "--network is required (testnet | mainnet | local)"
[[ -z "$SOURCE"  ]] && die "--source is required (stellar keys profile name)"
reject_inline_secret "--source" "$SOURCE"

case "$NETWORK" in
  testnet|mainnet|local|futurenet) ;;
  *) die "Unknown network '${NETWORK}'. Valid: testnet, mainnet, local" ;;
esac

command -v stellar &>/dev/null || die "'stellar' CLI not found."

# ---------------------------------------------------------------------------
# Build + upload
# ---------------------------------------------------------------------------
header "Building lunarxy-token contract"
( cd "${REPO_ROOT}" && stellar contract build ) >&2
[[ -f "$WASM_PATH" ]] || die "WASM not found at ${WASM_PATH} after build."

header "Uploading WASM to ${NETWORK}"
raw=$(stellar contract upload \
  --wasm "${WASM_PATH}" \
  --source "${SOURCE}" \
  --network "${NETWORK}" \
  2>&1)

wasm_hash=$(printf '%s\n' "$raw" | grep -E '^[0-9a-f]{64}$' | tail -1 || true)
if [[ -z "$wasm_hash" ]]; then
  error "Could not parse wasm_hash from upload output:"
  printf '%s\n' "$raw" >&2
  die "Upload failed."
fi

success "WASM uploaded. Hash: ${wasm_hash}"

ENV_FILE="${REPO_ROOT}/deployed/${NETWORK}.env"
if [[ -f "$ENV_FILE" ]]; then
  sed -i "s/^WASM_HASH=.*/WASM_HASH=${wasm_hash}/" "$ENV_FILE"
  info "Updated WASM_HASH in ${ENV_FILE}"
fi

info "Next: ./scripts/deploy.sh upgrade --network ${NETWORK} --source ${SOURCE}"

# Only the hash goes to stdout for scripting.
echo "$wasm_hash"
