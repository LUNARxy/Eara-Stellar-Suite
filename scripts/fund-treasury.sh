#!/usr/bin/env bash
# Fund one invest's treasury (relayer) account on Stellar TESTNET.
#
#   scripts/fund-treasury.sh <invest_id> [--dry-run] [--min-xlm XLM]
#
# The command runs inside the local `eara-api` container: that is where the
# Vault address and the API's scoped Vault token live, and the backend module
# prints only the public address, the spendable balance, the transaction hash
# and the ledger. No secret, token or credential is printed, and the treasury
# key is never rotated.
#
# Testnet only: the backend module refuses when STELLAR_NETWORK is not testnet,
# and the friendbot it uses exists only on testnet.
#
# Exit status is the backend module's, unchanged: 0 funded / nothing to do,
# 1 Vault or Horizon failure, 2 refused (wrong network or bad usage), 3 account
# exists with a spendable balance below the threshold and needs manual funding.
set -euo pipefail

container="${EARA_API_CONTAINER:-eara-api}"

if [[ $# -eq 0 ]]; then
  echo "usage: $0 <invest_id> [--dry-run] [--min-xlm XLM]" >&2
  exit 2
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "error: docker not found; this wrapper runs the command inside '$container'" >&2
  exit 1
fi

# `docker inspect` is the cheapest liveness check and needs no compose file, so
# this works from any directory and never evaluates the compose environment.
if [[ "$(docker inspect --format '{{.State.Running}}' "$container" 2>/dev/null || true)" != "true" ]]; then
  echo "error: container '$container' is not running; start the stack with 'docker compose up -d'" >&2
  exit 1
fi

exec docker exec "$container" python -m process.fund_treasury "$@"
