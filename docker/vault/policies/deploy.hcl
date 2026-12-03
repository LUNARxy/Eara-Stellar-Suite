# Vault policy for a dedicated contract-deployment workload (task 12.1).
#
# Scope: read the deploy fee payer, and read+create the per-invest signer and
# relayer entries that a deployment has to persist before touching the chain.
#
# It deliberately does NOT include `platform/compliance-admin`: that key can
# suspend users and add trusted issuers on the global Compliant-ID registry, so
# a deployment path compromise must not also hand over compliance authority.
# This is the concrete separation the deployment-security spec asks for.
#
# The API token currently carries the same invest paths because deployment runs
# inside the API process (see api.hcl). This policy is what a split deployment
# worker (its own container, or `docker run --rm` from CI) must use instead; the
# verification script `docker/tests/verify_vault_policies.sh` proves both the
# grants and the denials against a real Vault instance.

path "secret/data/eara/platform/deploy" {
  capabilities = ["read"]
}

path "secret/data/eara/invests/*" {
  capabilities = ["read", "create", "update"]
}
