#!/bin/sh
# Vault entrypoint for local development: initialise on first boot and unseal
# on every boot, so `docker compose up` is a single command.
#
# This is a DEV convenience and is NOT a production pattern: the unseal key and
# the root token are written to the init file next to the data volume, which
# defeats the point of sealing. In production an operator unseals by hand (or
# uses an auto unseal KMS) and the root token is not stored on disk.
#
# The root token is used here only for bootstrap (enable engines, write the
# workload policies, issue one scoped token per workload). Runtime containers
# receive a scoped token, never root (task 12.1).
set -eu

export VAULT_ADDR="http://127.0.0.1:8200"
INIT_FILE="/vault/data/.init.json"

# Start the server in the background so we can drive the CLI against it.
vault server -config=/vault/config/vault.hcl &
VAULT_PID=$!

# The API answers well before the storage is ready to be inspected.
until vault status >/dev/null 2>&1 || [ $? -eq 2 ]; do
    sleep 1
done

if [ ! -f "$INIT_FILE" ]; then
    echo "vault: initialising a new storage backend"
    # 1 key share: anything more is unusable for an unattended dev stack.
    vault operator init -key-shares=1 -key-threshold=1 -format=json > "$INIT_FILE"
    chmod 600 "$INIT_FILE"
fi

# Extract the unseal key and root token without jq (the image does not ship it).
# The JSON is pretty-printed, so the unseal key sits on its own line inside the
# `unseal_keys_b64` array rather than next to the field name; match only lines
# that are just a quoted value so the field name line is skipped.
UNSEAL_KEY=$(sed -n '/"unseal_keys_b64"/,/]/p' "$INIT_FILE" \
    | sed -n 's/^[[:space:]]*"\([^"]*\)",\{0,1\}[[:space:]]*$/\1/p' \
    | head -1)
ROOT_TOKEN=$(sed -n 's/.*"root_token": *"\([^"]*\)".*/\1/p' "$INIT_FILE")

if [ -z "$UNSEAL_KEY" ] || [ -z "$ROOT_TOKEN" ]; then
    echo "vault: could not read the unseal key or root token from $INIT_FILE" >&2
    exit 1
fi

# Unseal only if still sealed. An `if` is required rather than `grep -q && ...`
# because with `set -e` a failing grep would abort the whole script on every
# boot after the first.
if vault status 2>/dev/null | grep -q "Sealed *true"; then
    vault operator unseal "$UNSEAL_KEY" >/dev/null
fi

# Every admin command below needs an authenticated client. This is the one and
# only use of the root token: bootstrap. It is never written anywhere a runtime
# container can read it (task 12.1).
export VAULT_TOKEN="$ROOT_TOKEN"

# A volume initialised by an older entrypoint still holds a world-readable copy
# of the root token from that bootstrap. The token itself stays valid (it is the
# one in .init.json), but the shared file must not survive: nothing reads it any
# more and it would keep the root token in a runtime-visible location forever.
rm -f /vault/data/root-token

# Enable the KV v2 mount the client expects, once.
if ! vault secrets list 2>/dev/null | grep -q '^secret/'; then
    vault secrets enable -path=secret -version=2 kv >/dev/null
fi

# Transit: KYC documents are envelope-encrypted per file (task 11.5). The app
# asks Vault for a data key per document and stores the wrapped copy next to the
# ciphertext; the wrapping key never leaves Vault. Idempotent: enable once,
# create the key once, never rotate here (rotation is an explicit operation).
if ! vault secrets list 2>/dev/null | grep -q '^transit/'; then
    vault secrets enable -path=transit transit >/dev/null
fi
KYC_TRANSIT_KEY_NAME="${KYC_TRANSIT_KEY_NAME:-eara-kyc-documents}"
if ! vault read "transit/keys/$KYC_TRANSIT_KEY_NAME" >/dev/null 2>&1; then
    vault write "transit/keys/$KYC_TRANSIT_KEY_NAME" type=aes256-gcm96 >/dev/null
fi

# ── Per-workload tokens (task 12.1) ────────────────────────────────────────
# The root token above exists only for this bootstrap block. Each workload gets
# its own token, with a policy scoped to the paths and capabilities it needs
# (docker/vault/policies/*.hcl). Compose hands the API the `api` token and the
# seed job the `seed` token; the `deploy` token is for a split deployment
# worker. Nothing outside this script sees a root token.
for policy in api seed deploy; do
    vault policy write "eara-$policy" "/vault/policies/$policy.hcl" >/dev/null
done

# Fixed token ids so compose can pass different tokens to different services
# through environment variables, without sharing the data volume. An existing
# token is revoked first: a volume initialised by an older entrypoint holds a
# root-policy token under the same id, and silently keeping it would defeat the
# whole point of scoping. Policy *content* is live, but a token's policy *set*
# is fixed at creation, so the token has to be reissued when the set changes.
# TTL is long on purpose: this is throwaway local state, reissued on boot.
issue_scoped_token() {
    token_id="$1"
    policy_name="eara-$2"
    if [ -z "$token_id" ]; then
        echo "vault: no token id supplied for policy $policy_name" >&2
        exit 1
    fi
    if vault token lookup "$token_id" >/dev/null 2>&1; then
        vault token revoke "$token_id" >/dev/null
    fi
    vault token create \
        -id="$token_id" \
        -policy="$policy_name" \
        -orphan \
        -ttl=8760h \
        >/dev/null
}

issue_scoped_token "${VAULT_API_TOKEN:-}" api
issue_scoped_token "${VAULT_SEED_TOKEN:-}" seed
issue_scoped_token "${VAULT_DEPLOY_TOKEN:-}" deploy

# Drop the root token from this shell before the foreground server is waited on,
# so the process that keeps running does not carry it in its environment.
unset VAULT_TOKEN ROOT_TOKEN UNSEAL_KEY

echo "vault: ready and unsealed"

# Hand the foreground back to the server so container logs keep streaming.
wait "$VAULT_PID"
