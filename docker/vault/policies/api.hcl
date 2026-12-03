# Vault policy for the API workload (task 12.1).
#
# The API is the only long-running process that holds a token. It reads the
# signing keys it needs at request time and provisions a new invest's signer as
# part of a deployment, so it needs read+create+update on the invest-scoped
# entries. It deliberately CANNOT:
#
#   - write any `platform/*` entry (those are provisioned once by the seed job),
#   - touch `sys/*` (no policy, mount or token administration),
#   - create or revoke tokens,
#   - read anything outside `eara/` in the KV mount,
#   - use Transit for anything but data keys and decryption.
#
# `platform/deploy` is read here because contract deployment runs in the API
# process today (see blockchain/stellar/stellar_deploy.py). If deployment ever
# moves to its own worker, drop it from this policy and use `deploy.hcl`.

# Invest signer (Ed25519) and relayer (treasury) keys, per invest.
path "secret/data/eara/invests/*" {
  capabilities = ["read", "create", "update"]
}

# Fee payer for contract deployment. Read only: rotation is a seed operation.
path "secret/data/eara/platform/deploy" {
  capabilities = ["read"]
}

# Admin of the global Compliant-ID registry. Read only: the API authorises
# compliance writes with it but never provisions or rotates it.
path "secret/data/eara/platform/compliance-admin" {
  capabilities = ["read"]
}

# KYC document envelope encryption (task 11.5). `ensure_key` may read the key
# metadata; key creation is an operator/seed action and is not granted here.
path "transit/keys/*" {
  capabilities = ["read"]
}

path "transit/datakey/plaintext/*" {
  capabilities = ["create", "update"]
}

path "transit/decrypt/*" {
  capabilities = ["create", "update"]
}
