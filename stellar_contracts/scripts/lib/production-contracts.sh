#!/usr/bin/env bash
# =============================================================================
# production-contracts.sh — the production deployment allowlist
#
# This file is sourced, never executed. The caller must already run
# `set -euo pipefail` and define `die` (every script in scripts/ does).
#
# The list itself lives in ../production-contracts.txt so it is readable, diffable
# and testable without executing a shell script. A deploy wrapper must call
# require_production_contract before it builds or uploads anything: `stellar
# contract build` compiles every workspace member, so the build alone is not a
# production control.
#
# `simple-token` is deliberately absent. It is a test fixture (see
# contracts/simple-token/README.md), and contracts/simple-token/src/test.rs
# asserts that this list never gains it.
# =============================================================================

PRODUCTION_CONTRACTS_FILE="${SCRIPT_DIR}/production-contracts.txt"

# production_contracts — echo the package names, one per line.
production_contracts() {
  [[ -f "${PRODUCTION_CONTRACTS_FILE}" ]] \
    || die "Production contract list not found: ${PRODUCTION_CONTRACTS_FILE}"
  sed -e 's/#.*//' -e 's/[[:space:]]//g' "${PRODUCTION_CONTRACTS_FILE}" | grep -v '^$' || true
}

# require_production_contract <package-name>
require_production_contract() {
  local name="$1"
  if ! production_contracts | grep -qx -- "${name}"; then
    die "'${name}' is not on the production deployment allowlist
       (${PRODUCTION_CONTRACTS_FILE}). Test-only contracts must not be deployed
       with a production script."
  fi
}
