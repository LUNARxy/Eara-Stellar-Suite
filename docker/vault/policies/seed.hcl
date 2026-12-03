# Vault policy for the seed workload (task 12.1).
#
# `docker.seed_vault` provisions the platform keys and one signer/relayer pair
# per invest, so it needs write access to the whole `eara/` subtree. That is the
# entire scope: it has no Transit access, no `sys/*`, and no token management.
# In particular it cannot read or create Vault policies, so a compromise of the
# seed job cannot widen its own access for the next run.

# Every Eara secret: platform/deploy, platform/compliance-admin and
# invests/{id}/*. Create is required because the first run defines the entries.
path "secret/data/eara/*" {
  capabilities = ["read", "create", "update"]
}
