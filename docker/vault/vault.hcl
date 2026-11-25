# Vault in server mode with file storage, for local development.
#
# Deliberately NOT `-dev`: dev mode keeps everything in memory, so every
# container restart would destroy the keys that sign token mints and the
# on-chain signer_key would stop matching. Losing these keys is not a
# recoverable state, so they must survive a restart.

storage "file" {
  path = "/vault/data"
}

listener "tcp" {
  address     = "0.0.0.0:8200"
  tls_disable = 1
}

api_addr = "http://0.0.0.0:8200"

# The container has no memory locking permission; the Vault docs recommend
# disabling mlock when running unprivileged (or adding IPC_LOCK in compose).
disable_mlock = true

# Web UI, handy to inspect what the seed wrote at http://localhost:8200.
ui = true
