#!/usr/bin/env bash
# Verify the per-workload Vault policies (OpenSpec `security-hardening`, 12.1).
#
# Boots a throwaway Vault with the real docker/vault/entrypoint.sh and the real
# policy files, then proves that each workload token is allowed inside its own
# policy and denied outside it. No token value is ever printed: only pass/fail
# lines and the token's *policy names*.
#
# Usage: docker/tests/verify_vault_policies.sh
# Requires: docker. Leaves nothing behind (container and data dir are removed).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
IMAGE="${EARA_VAULT_IMAGE:-hashicorp/vault:1.18}"
CONTAINER="eara-vault-verify-$$"
VOLUME="eara-vault-verify-data-$$"
API_TOKEN="verify-api-token"
SEED_TOKEN="verify-seed-token"
DEPLOY_TOKEN="verify-deploy-token"

cleanup() {
    docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
    # The vault container initialises the volume as root; a named volume can be
    # removed without touching a host directory.
    docker volume rm -f "$VOLUME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

failures=0
pass() { printf 'ok   %s\n' "$1"; }
fail() { printf 'FAIL %s\n' "$1"; failures=$((failures + 1)); }

# Run a vault command inside the container with the root token. The token is
# read from the bootstrap file inside the container, never on this side.
root_exec() {
    docker exec "$CONTAINER" sh -c '
        VAULT_ADDR=http://127.0.0.1:8200
        VAULT_TOKEN=$(sed -n "s/.*\"root_token\": *\"\([^\"]*\)\".*/\1/p" /vault/data/.init.json)
        export VAULT_ADDR VAULT_TOKEN
        '"$1"
}

# Run as a workload token. `-e VAR` (no value) copies the value from the docker
# CLI's own environment, so the token never appears in a process argument list.
run_as() {
    local token="$1"
    shift
    VAULT_TOKEN="$token" docker exec -e VAULT_TOKEN \
        -e VAULT_ADDR="http://127.0.0.1:8200" "$CONTAINER" "$@"
}

expect_ok() {
    local description="$1"
    local token="$2"
    shift 2
    if run_as "$token" "$@" >/dev/null 2>&1; then
        pass "$description"
    else
        fail "$description (expected success, got denial)"
    fi
}

expect_denied() {
    local description="$1"
    local token="$2"
    shift 2
    if run_as "$token" "$@" >/dev/null 2>&1; then
        fail "$description (expected denial, got success)"
    else
        pass "$description"
    fi
}

echo "starting throwaway Vault ($IMAGE)"
docker run -d --name "$CONTAINER" \
    -e VAULT_API_TOKEN="$API_TOKEN" \
    -e VAULT_SEED_TOKEN="$SEED_TOKEN" \
    -e VAULT_DEPLOY_TOKEN="$DEPLOY_TOKEN" \
    -v "$REPO_ROOT/docker/vault/vault.hcl:/vault/config/vault.hcl:ro" \
    -v "$REPO_ROOT/docker/vault/entrypoint.sh:/vault/scripts/entrypoint.sh:ro" \
    -v "$REPO_ROOT/docker/vault/policies:/vault/policies:ro" \
    -v "$VOLUME:/vault/data" \
    --entrypoint /bin/sh "$IMAGE" /vault/scripts/entrypoint.sh >/dev/null

for _ in $(seq 1 60); do
    if docker logs "$CONTAINER" 2>&1 | grep -q 'vault: ready and unsealed'; then
        ready=1
        break
    fi
    sleep 1
done
if [ "${ready:-0}" != "1" ]; then
    echo "vault did not become ready" >&2
    docker logs "$CONTAINER" >&2 || true
    exit 1
fi

# Seed one entry per scope so the reads below hit real data, not just ACL.
root_exec 'vault kv put secret/eara/invests/1/signer value=SVERIFY >/dev/null'
root_exec 'vault kv put secret/eara/invests/1/relayer value=SVERIFY >/dev/null'
root_exec 'vault kv put secret/eara/platform/deploy value=SVERIFY >/dev/null'
root_exec 'vault kv put secret/eara/platform/compliance-admin value=SVERIFY >/dev/null'
root_exec 'vault kv put secret/unrelated/other value=SHOULD-NOT-BE-READABLE >/dev/null'

# ── Token policy sets ───────────────────────────────────────────────────────
check_policies() {
    local description="$1"
    local token="$2"
    local expected="$3"
    local policies
    policies="$(root_exec "vault token lookup -format=json $(printf '%q' "$token")" \
        | tr -d ' \n' | sed -n 's/.*"policies":\(\[[^]]*\]\).*/\1/p')"
    if [ "$policies" = "$expected" ]; then
        pass "$description"
    else
        fail "$description (policies were '$policies', expected '$expected')"
    fi
}

check_policies "api token carries eara-api only" "$API_TOKEN" '["default","eara-api"]'
check_policies "seed token carries eara-seed only" "$SEED_TOKEN" '["default","eara-seed"]'
check_policies "deploy token carries eara-deploy only" "$DEPLOY_TOKEN" '["default","eara-deploy"]'

if root_exec 'test -e /vault/data/root-token'; then
    fail "no root token is written to the shared data volume"
else
    pass "no root token is written to the shared data volume"
fi

# ── API workload ────────────────────────────────────────────────────────────
expect_ok     "api reads an invest signer"            "$API_TOKEN" vault kv get secret/eara/invests/1/signer
expect_ok     "api reads the deploy fee payer"        "$API_TOKEN" vault kv get secret/eara/platform/deploy
expect_ok     "api reads the compliance admin key"    "$API_TOKEN" vault kv get secret/eara/platform/compliance-admin
expect_ok     "api creates an invest signer"          "$API_TOKEN" vault kv put secret/eara/invests/2/signer value=SVERIFY
expect_ok     "api reads a transit key"               "$API_TOKEN" vault read transit/keys/eara-kyc-documents
expect_ok     "api mints a transit data key"          "$API_TOKEN" vault write -f transit/datakey/plaintext/eara-kyc-documents
expect_denied "api cannot overwrite the deploy key"   "$API_TOKEN" vault kv put secret/eara/platform/deploy value=OVERWRITE
expect_denied "api cannot read unrelated secrets"     "$API_TOKEN" vault kv get secret/unrelated/other
expect_denied "api cannot write outside eara/"         "$API_TOKEN" vault kv put secret/unrelated/planted value=x
expect_denied "api cannot manage policies"            "$API_TOKEN" vault policy list
expect_denied "api cannot create tokens"              "$API_TOKEN" vault token create -ttl=1h
expect_denied "api cannot delete a signer"            "$API_TOKEN" vault kv delete secret/eara/invests/1/signer
expect_denied "api cannot read the admin policy"      "$API_TOKEN" vault read sys/policies/acl/eara-api

# ── Seed workload ───────────────────────────────────────────────────────────
expect_ok     "seed writes the deploy key"            "$SEED_TOKEN" vault kv put secret/eara/platform/deploy value=SSEED
expect_ok     "seed writes the compliance admin key"  "$SEED_TOKEN" vault kv put secret/eara/platform/compliance-admin value=SSEED
expect_ok     "seed provisions a signer"              "$SEED_TOKEN" vault kv put secret/eara/invests/3/signer value=SSEED
expect_denied "seed cannot read unrelated secrets"    "$SEED_TOKEN" vault kv get secret/unrelated/other
expect_denied "seed cannot mint transit data keys"    "$SEED_TOKEN" vault write -f transit/datakey/plaintext/eara-kyc-documents
expect_denied "seed cannot manage policies"           "$SEED_TOKEN" vault policy list
expect_denied "seed cannot create tokens"             "$SEED_TOKEN" vault token create -ttl=1h

# ── Deploy workload ─────────────────────────────────────────────────────────
expect_ok     "deploy reads the fee payer"            "$DEPLOY_TOKEN" vault kv get secret/eara/platform/deploy
expect_ok     "deploy persists a signer"              "$DEPLOY_TOKEN" vault kv put secret/eara/invests/4/signer value=SDEPLOY
expect_denied "deploy cannot read the compliance key" "$DEPLOY_TOKEN" vault kv get secret/eara/platform/compliance-admin
expect_denied "deploy cannot mint transit data keys"  "$DEPLOY_TOKEN" vault write -f transit/datakey/plaintext/eara-kyc-documents
expect_denied "deploy cannot read unrelated secrets"  "$DEPLOY_TOKEN" vault kv get secret/unrelated/other
expect_denied "deploy cannot manage policies"         "$DEPLOY_TOKEN" vault policy list

echo
if [ "$failures" -ne 0 ]; then
    echo "$failures check(s) failed" >&2
    exit 1
fi
echo "all policy checks passed"
