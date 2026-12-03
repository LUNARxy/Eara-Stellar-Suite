#!/usr/bin/env bash
# =============================================================================
# set-issuer.sh — Govern trusted issuers of the Compliant-ID registry
#
# Adding or removing a trusted issuer is an M-of-N, timelocked decision. The
# former single-administrator entry points no longer exist; the contract
# exposes one shared proposal slot instead:
#
#   propose_issuer_change(proposer, action, issuer)   action: Add | Remove
#   approve_issuer_change(approver, proposal_hash)
#   execute_issuer_change(caller, proposal_hash)      after the timelock
#   cancel_issuer_change(caller)                      only the proposer
#
# This script drives that flow. The proposal digest is always read back from the
# contract (`get_issuer_proposal_hash`), never recomputed here, so the value the
# administrator approves is the value the contract stores.
#
# Usage:
#   ./scripts/set-issuer.sh <subcommand> [flags]
#
# Subcommands:
#   propose   Open an add or remove proposal for one issuer
#   approve   Approve the active proposal with its on-chain digest
#   execute   Execute the active proposal after the timelock
#   status    Print the active proposal, its digest and the trusted set
#
# Flags:
#   --network <testnet|mainnet|local|futurenet>  Target network (default: testnet)
#   --source <profile>                           stellar keys profile of the acting
#                                                administrator (default: admin1)
#   --issuer <G...>                              Issuer address (propose only)
#   --action <add|remove>                        Change to propose (propose only)
#   --contract-id <C...>                         Contract address (auto-loaded from
#                                                deployed/<network>-compliant-id.env)
#
# Examples:
#   ./scripts/set-issuer.sh propose --action add --issuer G... --source admin1
#   ./scripts/set-issuer.sh approve --source admin2
#   ./scripts/set-issuer.sh execute --source admin1
#   ./scripts/set-issuer.sh status
#
# No secret is ever passed on the command line: the acting administrator is a
# `stellar keys` profile, exactly as required by lib/secret-safety.sh.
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

disable_xtrace

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------
NETWORK="testnet"
SOURCE="admin1"
ISSUER=""
ACTION=""
CONTRACT_ID=""
SUBCOMMAND=""

# ---------------------------------------------------------------------------
# Read-only contract invoke helper; prints the last substantive line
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
    --issuer)      ISSUER="$2";      shift 2 ;;
    --action)      ACTION="$2";      shift 2 ;;
    --contract-id) CONTRACT_ID="$2"; shift 2 ;;
    --help|-h)
      sed -n '/^# Usage:/,/^# ====/p' "$0" | grep '^#' | sed 's/^# \?//'
      exit 0 ;;
    *) die "Unknown flag: $1. Use --help for usage." ;;
  esac
done

reject_inline_secret "--source" "$SOURCE"

if [[ "$SUBCOMMAND" != "propose" && ( -n "$ISSUER" || -n "$ACTION" ) ]]; then
  die "--issuer/--action only apply to 'propose'; approve and execute use the on-chain digest."
fi
if [[ "$SUBCOMMAND" == "propose" ]]; then
  [[ -n "$ISSUER" ]] || die "propose requires --issuer <G...>."
  [[ -n "$ACTION" ]] || die "propose requires --action <add|remove>."
fi

# ---------------------------------------------------------------------------
# Validate inputs
# ---------------------------------------------------------------------------
command -v stellar &>/dev/null || die "'stellar' CLI not found."

case "$NETWORK" in
  testnet|mainnet|local|futurenet) ;;
  *) die "Unknown network '${NETWORK}'. Valid: testnet, mainnet, local, futurenet" ;;
esac

ACTION_CAP=""
if [[ "$SUBCOMMAND" == "propose" ]]; then
  shopt -s nocasematch
  case "$ACTION" in
    add)    ACTION_CAP="Add" ;;
    remove) ACTION_CAP="Remove" ;;
    *) die "--action must be 'add' or 'remove' (got '${ACTION}')." ;;
  esac
  shopt -u nocasematch

  [[ "$ISSUER" =~ ^G[A-Z2-7]{55}$ ]] \
    || die "--issuer must be a Stellar G... StrKey address."
fi

# ---------------------------------------------------------------------------
# Auto-load contract ID from deployed/<network>-compliant-id.env
# ---------------------------------------------------------------------------
if [[ -z "$CONTRACT_ID" ]]; then
  ENV_FILE="${DEPLOYED_DIR}/${NETWORK}-compliant-id.env"
  if [[ -f "$ENV_FILE" ]]; then
    CONTRACT_ID=$(grep '^CONTRACT_ID=' "$ENV_FILE" | cut -d= -f2 || true)
    [[ -n "$CONTRACT_ID" ]] \
      && log_warn "No --contract-id provided. Using saved value from ${ENV_FILE}: ${CONTRACT_ID}"
  fi
fi
[[ -z "$CONTRACT_ID" ]] && die "--contract-id is required (or deploy the registry first)"

# ---------------------------------------------------------------------------
# Resolve the acting administrator from the stellar keys profile
# ---------------------------------------------------------------------------
ADMIN=$(stellar keys address "$SOURCE" 2>/dev/null || true)
[[ -z "$ADMIN" ]] && die "Could not resolve address for profile '${SOURCE}'. Is it a valid stellar keys profile?"

# ---------------------------------------------------------------------------
# Mainnet guard
# ---------------------------------------------------------------------------
if [[ "$NETWORK" == "mainnet" ]]; then
  log_warn "You are changing the trusted issuer set on MAINNET. This consumes real XLM."
  read -r -p "Type 'yes' to continue: " confirm
  [[ "$confirm" == "yes" ]] || die "Aborted."
fi

require_production_contract "compliant-id"

# ---------------------------------------------------------------------------
# Read the active proposal digest once; approve/execute must use this value
# ---------------------------------------------------------------------------
read_proposal_hash() {
  local hash
  hash=$(_invoke_view get_issuer_proposal_hash) || die "Could not read get_issuer_proposal_hash."
  hash=$(_unquote "$hash")
  [[ -n "$hash" ]] || die "There is no active issuer-change proposal."
  [[ "$hash" =~ ^[0-9a-fA-F]{64}$ ]] \
    || die "Unexpected proposal digest from the contract: '${hash}' (expected 64 hex characters)."
  printf '%s' "$hash"
}

case "$SUBCOMMAND" in
  propose)
    header "Proposing issuer change (${ACTION_CAP}) on ${NETWORK}"
    log_info "Contract: ${CONTRACT_ID}"
    log_info "Proposer: ${ADMIN} (${SOURCE})"
    log_info "Issuer:   ${ISSUER}"

    stellar contract invoke \
      --id "${CONTRACT_ID}" \
      --source "${SOURCE}" \
      --network "${NETWORK}" \
      -- propose_issuer_change \
      --proposer "${ADMIN}" \
      --action "${ACTION_CAP}" \
      --issuer "${ISSUER}" \
      >&2

    log_success "Issuer change proposed."
    log_info "Other admins approve with: ./scripts/set-issuer.sh approve --network ${NETWORK} --source <profile>"
    log_info "After the timelock, any admin runs: ./scripts/set-issuer.sh execute --network ${NETWORK} --source <profile>"
    ;;

  approve)
    HASH=$(read_proposal_hash)
    header "Approving issuer change on ${NETWORK}"
    log_info "Contract: ${CONTRACT_ID}"
    log_info "Approver: ${ADMIN} (${SOURCE})"
    log_info "Proposal: ${HASH}"

    stellar contract invoke \
      --id "${CONTRACT_ID}" \
      --source "${SOURCE}" \
      --network "${NETWORK}" \
      -- approve_issuer_change \
      --approver "${ADMIN}" \
      --proposal_hash "${HASH}" \
      >&2

    log_success "Approval recorded for ${HASH}."
    ;;

  execute)
    HASH=$(read_proposal_hash)
    header "Executing issuer change on ${NETWORK}"
    log_info "Contract: ${CONTRACT_ID}"
    log_info "Caller:   ${ADMIN} (${SOURCE})"
    log_info "Proposal: ${HASH}"
    log_info "Timelock: $(_invoke_view get_governance_timelock) seconds from proposal time"

    stellar contract invoke \
      --id "${CONTRACT_ID}" \
      --source "${SOURCE}" \
      --network "${NETWORK}" \
      -- execute_issuer_change \
      --caller "${ADMIN}" \
      --proposal_hash "${HASH}" \
      >&2

    log_success "Issuer change executed."

    header "Verifying — trusted issuers"
    log_info "Trusted issuers: $(_invoke_view get_trusted_issuers)"
    ;;

  status)
    header "Trusted issuer status — ${NETWORK}"
    log_info "Contract:        ${CONTRACT_ID}"
    log_info "Trusted issuers: $(_invoke_view get_trusted_issuers)"
    log_info "Timelock:        $(_invoke_view get_governance_timelock) seconds"
    log_info "Active proposal: $(_invoke_view get_issuer_proposal)"
    log_info "Proposal digest: $(_invoke_view get_issuer_proposal_hash | tr -d '"')"
    ;;
esac
