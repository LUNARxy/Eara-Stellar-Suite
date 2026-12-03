#!/usr/bin/env bash
# =============================================================================
# set-signer-key.sh — Rotate the Ed25519 signer key of lunarxy-token
#
# The signer key authorizes every user_mint / user_mint_with_token signature, so
# it is not a single-admin setting. The contract exposes a timelocked M-of-N
# rotation instead of the removed `set_signer_key` entry point:
#
#   propose_signer_rotation(proposer, new_signer)
#   approve_signer_rotation(approver, proposal_hash)
#   execute_signer_rotation(caller, proposal_hash)   after the timelock
#   cancel_signer_rotation(caller)                   only the proposer
#
# This script drives that flow. The proposal digest is always read back from the
# contract (`get_signer_rotation_hash`), never recomputed here, so the value the
# administrator approves is the value the contract stores.
#
# Usage:
#   ./scripts/set-signer-key.sh <subcommand> [flags]
#
# Subcommands:
#   propose   Open a rotation with a new Ed25519 public key
#   approve   Approve the active proposal with its on-chain digest
#   execute   Execute the active proposal after the timelock
#   status    Print the active proposal, its digest and the stored key
#
# Flags:
#   --network <testnet|mainnet|local>   Target network (default: testnet)
#   --source <profile>                  stellar keys profile of the acting admin
#                                       (default: admin1)
#   --signer-key <64-hex>               New Ed25519 public key, hex (propose only)
#   --pem <path>                        Ed25519 private key PEM, mode 600
#                                       (propose only; mutually exclusive with
#                                       --signer-key)
#   --contract-id <C...>                Contract address (auto-loaded from
#                                       deployed/<network>.env)
#
# Examples:
#   ./scripts/set-signer-key.sh propose --signer-key <64-hex> --source admin1
#   ./scripts/set-signer-key.sh approve --source admin2
#   ./scripts/set-signer-key.sh execute --source admin1
#   ./scripts/set-signer-key.sh status
#
# The private-key PEM path is only used to derive the public half for a
# proposal; it never leaves this process.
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
DEPLOYED_DIR="${REPO_ROOT}/deployed"
# shellcheck source=lib/secret-safety.sh
. "${SCRIPT_DIR}/lib/secret-safety.sh"
# shellcheck source=lib/production-contracts.sh
. "${SCRIPT_DIR}/lib/production-contracts.sh"

# The PEM path reads a private key; never let tracing print its contents.
disable_xtrace

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------
NETWORK="testnet"
SOURCE="admin1"
PEM=""
SIGNER_KEY=""
CONTRACT_ID=""
SUBCOMMAND=""

# ---------------------------------------------------------------------------
# Read-only contract invoke helper; prints the last substantive line
#   _invoke_view <fn> [args...]
# ---------------------------------------------------------------------------
_invoke_view() {
  local out
  out=$(stellar contract invoke \
    --id "${CONTRACT_ID}" \
    --source "${SOURCE}" \
    --network "${NETWORK}" \
    -- "$@" 2>&1) || {
      log_error "Contract view failed: $*"
      printf '%s\n' "$out" >&2
      return 1
    }
  printf '%s\n' "$out" \
    | grep -v '^$' \
    | grep -v $'^ℹ' \
    | grep -v '^[[:space:]]*$' \
    | tail -1
}

# Strip the quotes the CLI may put around a string value.
_unquote() {
  local value="$1"
  value="${value%\"}"
  value="${value#\"}"
  printf '%s' "$value"
}

# ---------------------------------------------------------------------------
# Arg parsing
# ---------------------------------------------------------------------------
[[ $# -gt 0 ]] || die "A subcommand is required: propose | approve | execute | status. Use --help."

case "$1" in
  propose|approve|execute|status) SUBCOMMAND="$1"; shift ;;
  --help|-h)
    sed -n '/^# Usage:/,/^# ====/p' "$0" | grep '^#' | sed 's/^# \?//'
    exit 0 ;;
  *) die "Unknown subcommand '$1'. Use: propose | approve | execute | status" ;;
esac

while [[ $# -gt 0 ]]; do
  case "$1" in
    --network)     NETWORK="$2";     shift 2 ;;
    --source)      SOURCE="$2";      shift 2 ;;
    --pem)         PEM="$2";         shift 2 ;;
    --signer-key)  SIGNER_KEY="$2";  shift 2 ;;
    --contract-id) CONTRACT_ID="$2"; shift 2 ;;
    --help|-h)
      sed -n '/^# Usage:/,/^# ====/p' "$0" | grep '^#' | sed 's/^# \?//'
      exit 0 ;;
    *) die "Unknown flag: $1. Use --help for usage." ;;
  esac
done

reject_inline_secret "--source" "$SOURCE"

if [[ -n "$PEM" && -n "$SIGNER_KEY" ]]; then
  die "Specify either --signer-key or --pem, not both."
fi
if [[ "$SUBCOMMAND" != "propose" && ( -n "$PEM" || -n "$SIGNER_KEY" ) ]]; then
  die "--signer-key/--pem only apply to 'propose'; approve and execute use the on-chain digest."
fi
if [[ "$SUBCOMMAND" == "propose" && -z "$PEM" && -z "$SIGNER_KEY" ]]; then
  die "propose requires --signer-key <64-hex> or --pem <path>."
fi

# ---------------------------------------------------------------------------
# Prerequisite checks
# ---------------------------------------------------------------------------
command -v stellar &>/dev/null || die "'stellar' CLI not found."

# ---------------------------------------------------------------------------
# Validate network
# ---------------------------------------------------------------------------
case "$NETWORK" in
  testnet|mainnet|local|futurenet) ;;
  *) die "Unknown network '${NETWORK}'. Valid: testnet, mainnet, local" ;;
esac

# ---------------------------------------------------------------------------
# Resolve the new signer public key (propose only)
#   --signer-key  is used as-is (public data, safe to pass as an argument)
#   --pem         must be a mode-600 Ed25519 private key; only its public half
#                 is read out, and it never reaches argv, stdout or a temp file
# ---------------------------------------------------------------------------
if [[ "$SUBCOMMAND" == "propose" && -z "$SIGNER_KEY" ]]; then
  command -v openssl &>/dev/null || die "'openssl' not found."
  command -v xxd     &>/dev/null || die "'xxd' not found."

  require_private_file "$PEM"

  KEY_TYPE=$(openssl pkey -in "$PEM" -text -noout 2>/dev/null | grep 'ED25519' || true)
  [[ -n "$KEY_TYPE" ]] || die "The PEM file does not appear to be an Ed25519 key: ${PEM}"

  # DER encoding of an Ed25519 public key is 44 bytes: 12-byte header + 32 bytes.
  # The value travels through a pipe only.
  SIGNER_KEY=$(openssl pkey -in "$PEM" -pubout -outform DER 2>/dev/null | tail -c 32 | xxd -p -c 32)
  [[ ${#SIGNER_KEY} -eq 64 ]] || die "Failed to extract 32-byte public key from PEM (got ${#SIGNER_KEY} hex chars, expected 64)."
fi

if [[ "$SUBCOMMAND" == "propose" ]] && ! [[ "$SIGNER_KEY" =~ ^[0-9a-f]{64}$ ]]; then
  die "--signer-key must be 64 lowercase hex characters (got ${#SIGNER_KEY})."
fi

# ---------------------------------------------------------------------------
# Auto-load contract ID from deployed/<network>.env
# ---------------------------------------------------------------------------
if [[ -z "$CONTRACT_ID" ]]; then
  ENV_FILE="${DEPLOYED_DIR}/${NETWORK}.env"
  if [[ -f "$ENV_FILE" ]]; then
    CONTRACT_ID=$(grep '^CONTRACT_ID=' "$ENV_FILE" | cut -d= -f2 || true)
    [[ -n "$CONTRACT_ID" ]] && log_warn "No --contract-id provided. Using saved value from ${ENV_FILE}: ${CONTRACT_ID}"
  fi
fi
[[ -z "$CONTRACT_ID" ]] && die "--contract-id is required (or run deploy first to save it automatically)"

# ---------------------------------------------------------------------------
# Resolve the acting admin from the stellar keys profile
# ---------------------------------------------------------------------------
ADMIN=$(stellar keys address "$SOURCE" 2>/dev/null || true)
[[ -z "$ADMIN" ]] && die "Could not resolve address for profile '${SOURCE}'. Is it a valid stellar keys profile?"

# ---------------------------------------------------------------------------
# Mainnet guard
# ---------------------------------------------------------------------------
if [[ "$NETWORK" == "mainnet" ]]; then
  log_warn "You are changing the mint signer key on MAINNET. This will consume real XLM."
  read -r -p "Type 'yes' to continue: " confirm
  [[ "$confirm" == "yes" ]] || die "Aborted."
fi

# The contract is the production token; this is a guard against pointing the
# script at a test-only fixture by mistake.
require_production_contract "lunarxy-token"

# ---------------------------------------------------------------------------
# Read the active proposal digest once; approve/execute must use this value
# ---------------------------------------------------------------------------
read_proposal_hash() {
  local hash
  hash=$(_invoke_view get_signer_rotation_hash) || die "Could not read get_signer_rotation_hash."
  hash=$(_unquote "$hash")
  [[ -n "$hash" ]] || die "There is no active signer rotation proposal."
  [[ "$hash" =~ ^[0-9a-fA-F]{64}$ ]] \
    || die "Unexpected proposal digest from the contract: '${hash}' (expected 64 hex characters)."
  printf '%s' "$hash"
}

case "$SUBCOMMAND" in
  propose)
    header "Proposing signer rotation on ${NETWORK}"
    log_info "Contract:   ${CONTRACT_ID}"
    log_info "Proposer:   ${ADMIN} (${SOURCE})"
    log_info "New signer: ${SIGNER_KEY}"

    stellar contract invoke \
      --id "${CONTRACT_ID}" \
      --source "${SOURCE}" \
      --network "${NETWORK}" \
      -- propose_signer_rotation \
      --proposer "${ADMIN}" \
      --new_signer "${SIGNER_KEY}" \
      >&2

    log_success "Signer rotation proposed."
    log_info "Other admins approve with: ./scripts/set-signer-key.sh approve --network ${NETWORK} --source <profile>"
    log_info "After the timelock, any admin runs: ./scripts/set-signer-key.sh execute --network ${NETWORK} --source <profile>"
    ;;

  approve)
    HASH=$(read_proposal_hash)
    header "Approving signer rotation on ${NETWORK}"
    log_info "Contract:   ${CONTRACT_ID}"
    log_info "Approver:   ${ADMIN} (${SOURCE})"
    log_info "Proposal:   ${HASH}"

    stellar contract invoke \
      --id "${CONTRACT_ID}" \
      --source "${SOURCE}" \
      --network "${NETWORK}" \
      -- approve_signer_rotation \
      --approver "${ADMIN}" \
      --proposal_hash "${HASH}" \
      >&2

    log_success "Approval recorded for ${HASH}."
    ;;

  execute)
    HASH=$(read_proposal_hash)
    header "Executing signer rotation on ${NETWORK}"
    log_info "Contract:   ${CONTRACT_ID}"
    log_info "Caller:     ${ADMIN} (${SOURCE})"
    log_info "Proposal:   ${HASH}"
    log_info "Timelock:   $(_invoke_view get_governance_timelock) seconds from proposal time"

    stellar contract invoke \
      --id "${CONTRACT_ID}" \
      --source "${SOURCE}" \
      --network "${NETWORK}" \
      -- execute_signer_rotation \
      --caller "${ADMIN}" \
      --proposal_hash "${HASH}" \
      >&2

    log_success "Signer rotation executed."

    header "Verifying — calling get_signer_key"
    log_info "Stored signer key: $(_invoke_view get_signer_key | tr -d '"')"
    ;;

  status)
    header "Signer rotation status — ${NETWORK}"
    log_info "Contract:        ${CONTRACT_ID}"
    log_info "Stored signer:   $(_invoke_view get_signer_key | tr -d '"')"
    log_info "Timelock:        $(_invoke_view get_governance_timelock) seconds"
    log_info "Active proposal: $(_invoke_view get_signer_rotation_proposal)"
    log_info "Proposal digest: $(_invoke_view get_signer_rotation_hash | tr -d '"')"
    ;;
esac
