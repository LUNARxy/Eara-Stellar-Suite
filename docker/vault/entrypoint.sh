#!/bin/sh
# Vault entrypoint for local development: initialise on first boot and unseal
# on every boot, so `docker compose up` is a single command.
#
# This is a DEV convenience and is NOT a production pattern: the unseal keys
# and the root token are written next to the data volume, which defeats the
# point of sealing. In production an operator unseals by hand (or uses an auto
# unseal KMS) and the root token is not stored on disk.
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

# Every admin command below needs an authenticated client.
export VAULT_TOKEN="$ROOT_TOKEN"

# The seed job authenticates with this token, so it has to be readable from
# another container. The file lives on the shared volume.
printf '%s' "$ROOT_TOKEN" > /vault/data/root-token
chmod 644 /vault/data/root-token

# Enable the KV v2 mount the client expects, once.
if ! vault secrets list 2>/dev/null | grep -q '^secret/'; then
    vault secrets enable -path=secret -version=2 kv >/dev/null
fi

# A token with a fixed id, so `docker compose` can hand the same value to every
# service through an environment variable instead of sharing the data volume.
# Root policy is acceptable here because this volume is throwaway local state;
# a real deployment issues scoped tokens per service.
if [ -n "${VAULT_DEV_TOKEN:-}" ]; then
    if ! vault token lookup "$VAULT_DEV_TOKEN" >/dev/null 2>&1; then
        vault token create -id="$VAULT_DEV_TOKEN" -policy=root -orphan >/dev/null
    fi
fi

echo "vault: ready and unsealed"

# Hand the foreground back to the server so container logs keep streaming.
wait "$VAULT_PID"
