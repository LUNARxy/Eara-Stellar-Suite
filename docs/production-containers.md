# Production containers and Vault access

This page describes the production runtime: the image, the compose constraints, the writable paths and
the per-workload Vault tokens. It is the reference for `docker-compose.prod.yml` and
`docker/backend.prod.Dockerfile`; the development stack (`docker-compose.yml`,
`docker/backend.Dockerfile`) is intentionally different and is described in
[`environments.md`](environments.md).

If this page and the files disagree, the files win and this page is wrong.

## 1. Files

| Path | What it is |
|---|---|
| `docker-compose.prod.yml` | The production backend stack. Not used by `docker compose up`. |
| `docker/backend.prod.Dockerfile` | The production image: digest-pinned, multi-stage, non-root. |
| `docker/tests/verify_prod_image.sh` | Static and runtime proof of the image and compose constraints. |
| `docker/tests/verify_vault_policies.sh` | Proves each Vault workload token's grants and denials. |
| `docker/mysql/init/01-database-users.sh` | Creates the DML-only app user and the DDL migration user. |
| `docker/vault/policies/{api,seed,deploy}.hcl` | The three workload policies. |
| `docker/vault/entrypoint.sh` | Local Vault bootstrap; issues the scoped tokens. |

Run it with:

```bash
docker compose -f docker-compose.prod.yml up -d --build
```

## 2. The image

`docker/backend.prod.Dockerfile` has one `uv` source stage (`FROM ${UV_IMAGE} AS uv`) and three build
stages:

| Stage | Purpose |
|---|---|
| `contract-build` | Compiles `lunarxy-token` to `wasm32v1-none` so the backend can deploy contract instances without a binary on the operator's machine. |
| `python-deps` | Resolves `uv.lock` with `uv sync --frozen --no-dev` into `/opt/venv`. Compilers and headers stay here. |
| `runtime` | Copies only `/opt/venv`, the allowlisted sources and the wasm. Runs as uid/gid `10001`. |

Properties that matter:

- **Digest-pinned bases.** The three `ARG …_IMAGE` defaults use `tag@sha256:…`. Re-pin deliberately and
  re-run `docker/tests/verify_prod_image.sh`; do not bump a tag alone.
- **Fixed, unprivileged identity.** `groupadd/useradd --gid/--uid 10001`, `USER 10001:10001`, no
  `--create-home`, shell `/usr/sbin/nologin`.
- **No development tooling.** No `--reload`, no `watchfiles`, no `curl`, `git`, `gcc`, `make` in the
  runtime stage. `CMD` is exec-form `uvicorn main:app --host 0.0.0.0 --port 8000 --proxy-headers
  --no-server-header`.
- **One worker on purpose.** In-process schedulers and lock files are single-owner; scale with
  replicas, not `--workers`.
- **Explicit `COPY` allowlist.** `alembic.ini`, `alembic/`, `api/`, `blockchain/`, `process/`,
  `vault/`, `config.py`, `main.py`, `docker/*.py` and the wasm. Never `COPY apitokenStellar/ ./`.
  The root `.dockerignore` is the other half of the control.
- **Health probe without curl.** `HEALTHCHECK` runs the image's own interpreter against `/docs`, so it
  exercises the real ASGI stack including the startup revision check.

## 3. Compose constraints

The `x-hardening` anchor applies to `api`, `api-migrate` and `api-init`:

```yaml
read_only: true
tmpfs:
  - /tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777
cap_drop:
  - ALL
security_opt:
  - no-new-privileges:true
pids_limit: 256
```

Per service:

| Service | Extra constraints | Notes |
|---|---|---|
| `api` | `mem_limit: 1g`, `mem_reservation: 384m`, `cpus: 1.0`, publishes `127.0.0.1:8123:8000`, attached to `default` and `redis-internal` | Loopback only. No source mount. |
| `api-migrate` | `mem_limit: 512m`, `cpus: 1.0`, `restart: "no"` | The only process with DDL rights. |
| `api-init` | `mem_limit: 512m`, `cpus: 1.0`, `restart: "no"` | One-time admin bootstrap. |
| `mysql` | `mem_limit: 1g`, `cpus: 2.0`, `pids_limit: 512`, digest-pinned image | Deliberately relaxed: the MySQL entrypoint drops root to `mysql` and rewrites its data directory, so it needs a writable root filesystem and `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `SETGID`, `SETUID`. Everything else is dropped and `no-new-privileges` stays on. No published port. |
| `redis` | `mem_limit: 256m`, `cpus: 0.5`, `pids_limit: 64`, digest-pinned image, `user: 999:999`, read-only root with a 1 MiB `/tmp` tmpfs, no volume, no published port, only on `redis-internal` | Shared rate-limit counters (D-02). Persistence is off (`save ""`, `appendonly no`), so the read-only filesystem is enough. `maxmemory 128mb` with `noeviction`: a full store refuses writes, the limiter answers `503` (fail closed) instead of silently dropping a counter. |

Any relaxation must be written down with its reason in the compose file. `api` depends on
`mysql` being healthy, then on `api-migrate` and `api-init` completing successfully.

### Shared rate-limit store (D-02)

`redis` is a dependency of `api` (`condition: service_healthy`) and only joins
the `redis-internal` network. That network is declared `internal: true`, so it
has no route off the host and the store has no published port; only the API
container is attached to it. The one-shot jobs (`api-migrate`, `api-init`) get
`RATE_LIMIT_REDIS_URL` because they import `config.py`, which refuses a
production start without it, but they never send a command.

The password is `REDIS_PASSWORD`. It reaches the server through the
`REDIS_PASSWORD` environment variable and a `requirepass` line written to
`/tmp/redis.conf` inside a tmpfs; it is never a process argument, so
`docker inspect` and `ps` show only the config path. `redis-cli` in the
healthcheck reads `REDISCLI_AUTH` for the same reason. Use a URL-safe value
(`openssl rand -hex 32`): it is also interpolated into
`RATE_LIMIT_REDIS_URL=redis://:<password>@redis:6379/0`.

An unreachable or full store makes the limiter answer `503` for login, reset,
registration and KYC uploads. That is deliberate (fail closed): a silent allow
would let an attacker disable throttling by exhausting the store. Monitor the
`api` log for `rate_limit.redis_unavailable` and the container healthcheck.

Because the root filesystem is read-only, the only writable paths for the API container are:

| Path | Kind | Used for |
|---|---|---|
| `/tmp` | `tmpfs` (64 MB) | `LOCK_FILE=/tmp/api.lock`, `LOCK_FILE_KYC=/tmp/api_kyc.lock`, `XDG_CACHE_HOME=/tmp/.cache`, upload staging. |
| `/app/public` | named volume `uploads-public` | Generated public documents. |
| `/app/private` | named volume `uploads-private` | KYC ciphertext (`KYC_STORAGE_ROOT=/app/private/kyc`) and private files. |

Both named volumes inherit `10001:10001` on first mount, which is why the image creates the
directories with that owner.

Container logs avoid the read-only filesystem entirely: the `json-file` driver writes them to the host
under `/var/lib/docker/containers/<id>/`, so the `read_only: true` and `cap_drop: ALL` constraints do
not stop logging. `docker-compose.prod.yml` caps each service at 50 MiB × 5 files; the host owns the
ring and `root`/the `docker` group read it. The 90-day retention window, the export procedure, the
PII rules and the at-rest encryption requirement (host LUKS or encrypted collector, never the driver)
are in [`log-retention.md`](log-retention.md); the host half has an executable gate
(`scripts/verify-log-encryption.sh`, §6).

## 4. Vault: one token per workload

The API never holds a root token. Vault is external to this stack (Compose does not start it), the
address is configuration (`VAULT_ADDR`) and the token is a **mounted secret file**, never an
environment variable:

```yaml
environment:
  VAULT_TOKEN_FILE: /run/secrets/vault_api_token
secrets:
  - vault_api_token
```

```yaml
secrets:
  vault_api_token:
    file: ${VAULT_API_TOKEN_FILE:?VAULT_API_TOKEN_FILE is required}
```

### File permissions are part of the control

Compose mounts a file-backed secret as a bind mount, so the container sees the host file's owner and
mode. The image runs as uid 10001, so the file must be **readable by 10001 and not by “other”**:

```bash
install -m 0400 -o 10001 -g 10001 ./vault-token /etc/eara/vault-token
export VAULT_API_TOKEN_FILE=/etc/eara/vault-token
```

A `0600` file owned by the deploy user is unreadable to uid 10001 and the API fails closed at the
first Vault call. A `0644` file is readable by every process on the host. Neither is acceptable.

### Policies

Each workload has its own policy, written as `eara-<workload>`:

| Policy | Token holder | Grants | Deliberately denies |
|---|---|---|---|
| `eara-api` | the `api` container | `secret/data/eara/invests/*` read/create/update; `secret/data/eara/platform/deploy` read; `secret/data/eara/platform/compliance-admin` read; `transit/keys/*` read; `transit/datakey/plaintext/*` create/update; `transit/decrypt/*` create/update | writing `platform/*`, anything outside `eara/`, `sys/*`, policy or token administration, deleting an invest key |
| `eara-seed` | the one-shot seed job (`docker.seed_vault`) | `secret/data/eara/*` read/create/update | Transit, `sys/*`, policy or token administration |
| `eara-deploy` | a split deployment worker | `secret/data/eara/platform/deploy` read; `secret/data/eara/invests/*` read/create/update | `platform/compliance-admin` (a deploy-path compromise must not grant compliance authority), Transit, `sys/*` |

The API carries the invest and deploy paths because contract deployment currently runs inside the API
process (`blockchain/stellar/stellar_deploy.py`). If deployment moves to its own worker, remove
`platform/deploy` from `api.hcl` and give that worker `eara-deploy`.

`secret/data/eara/platform/compliance-admin` is read by the API and written only by the seed job: the
live Compliant-ID contract was built with that address, so it cannot be generated.

### Expected denials

`docker/tests/verify_vault_policies.sh` boots a throwaway Vault with the real entrypoint and policy
files and asserts, among others:

- `api` cannot overwrite `platform/deploy`, read `secret/unrelated/*`, write outside `eara/`, delete a
  signer, list policies, create tokens, or read `sys/policies/acl/eara-api`.
- `seed` cannot read `secret/unrelated/*`, mint Transit data keys, list policies or create tokens.
- `deploy` cannot read `platform/compliance-admin`, mint Transit data keys, read `secret/unrelated/*`
  or list policies.
- No workload token carries more than `default` plus its own `eara-*` policy.
- No root token is written to the shared data volume.

Run it with Docker available:

```bash
docker/tests/verify_vault_policies.sh
```

### How the token is read

`apitokenStellar/vault/vault_client.py` builds the client in this order:

1. `HVAC_TOKEN`, else `VAULT_TOKEN` (environment).
2. `VAULT_TOKEN_FILE` (mounted secret).
3. `HVAC_USER` + `HVAC_PASSWORD` (userpass login).

If none is configured, the client raises `SecretBackendError`. A missing, unreadable or empty
`VAULT_TOKEN_FILE` is also `SecretBackendError`, not anonymous access: a provisioning mistake must
surface at the first Vault call, not as an opaque `403` later. A policy denial raises
`SecretPermissionError` (a `SecretBackendError` subclass) and never falls back to another source.

### Local stack difference

`docker/vault/entrypoint.sh` initialises and unseals a throwaway Vault, writes the three policies and
issues one fixed-id token per workload from `VAULT_API_TOKEN`, `VAULT_SEED_TOKEN` and
`VAULT_DEPLOY_TOKEN`. `docker-compose.yml` sets `VAULT_API_TOKEN` from `VAULT_DEV_TOKEN` — the
historical name is kept so existing local setups keep working, but that value is now the **API
token**, not root. Root exists only inside the bootstrap block of the entrypoint and is `unset`
before the server keeps running; the legacy shared `root-token` file is deleted on every boot.

In production, an operator issues each token and delivers it as a file. Nothing in this repository
creates a production root token.

## 5. Required environment

`docker-compose.prod.yml` refuses to start without the values it marks `${VAR:?…}`:

| Variable | Used by |
|---|---|
| `JWT_SECRET_KEY` | all backend services |
| `MYSQL_ROOT_PASSWORD` | `mysql` |
| `MYSQL_APP_PASSWORD` | `mysql`, `SQLALCHEMY_DATABASE_URL` |
| `MYSQL_MIGRATE_PASSWORD` | `mysql`, `api-migrate` |
| `STELLAR_NETWORK` | all backend services (see [`stellar-network.md`](stellar-network.md)) |
| `CORS_ALLOWED_ORIGINS` | `api` (a JSON array; `*` is rejected) |
| `VAULT_ADDR` | `api` |
| `VAULT_API_TOKEN_FILE` | Compose, to resolve the secret file |
| `ANTIVIRUS_COMMAND` | `api`, `api-migrate`, `api-init` (the scanner command line; startup fails without it, D-04) |
| `REDIS_PASSWORD` | `redis` and the derived `RATE_LIMIT_REDIS_URL` in `api`, `api-migrate`, `api-init` (D-02) |
| `FORWARDED_ALLOW_IPS` | `api` (uvicorn trust list for `X-Forwarded-For`; the proxy IP/CIDR, `*` is refused at startup) |
| `ADMIN_USER`, `ADMIN_PASSWORD` | `api-init` only; remove after the first successful run |

Every service that imports `config.py` with `ENVIRONMENT=production` needs a scanner and a shared
throttling store: `config.py` refuses to start when `ANTIVIRUS_REQUIRED` is not true,
`ANTIVIRUS_COMMAND` is empty (D-04) or `RATE_LIMIT_REDIS_URL` is empty (D-02). The
compose file pins `ANTIVIRUS_REQUIRED=true` through one anchor and interpolates a required
`ANTIVIRUS_COMMAND` into the `api`, `api-migrate` and `api-init` environments, so the stack cannot
come up unscanned.

The stack does not include the frontends or Vault. The frontends are built and served by their own
pipelines; Vault is external by design.

## 6. Verification

```bash
# Build, then prove the constraints.
docker build -f docker/backend.prod.Dockerfile -t eara-backend:prod .
docker/tests/verify_prod_image.sh eara-backend:prod

# Prove the Vault policies (needs Docker).
docker/tests/verify_vault_policies.sh
```

`verify_prod_image.sh` checks, statically, that every base-image `ARG` is digest-pinned, that the
image declares a non-root numeric `USER`, that there is no `--reload` and no source bind mount in the
production compose; and, at runtime with a read-only root filesystem, that the process is uid 10001
with no effective capabilities and `NoNewPrivs: 1`, that `/app` and system paths are not writable,
that `/tmp` is, and that no `.env`, log, upload or key material is present.

These checks are manual commands in the security matrix (DS-18…DS-20) because they need a Docker
daemon, not because they are optional.

### At-rest log storage is a release gate (D-06)

A production stack must not be started until the host's `DockerRootDir` is proven to sit on an
encrypted filesystem:

```bash
scripts/verify-log-encryption.sh           # exit 0 = PASS
make verify-log-encryption                 # same check through make
```

Exit `2` means the device under `DockerRootDir` is not dm-crypt/LUKS (or cannot be established), and
the deployment is blocked; exit `3` means the check was run where the daemon is not reachable. The
script is read-only and needs no root, so it can run from the same place as the compose commands. The
model, the migration outline and the limits are in [`log-retention.md`](log-retention.md#5-encryption-at-rest);
the gap and its closure are recorded in [`security-traceability.md`](security-traceability.md) (D-06).

Note what the gate does and does not cover: it proves the filesystem, not that logs are unreadable
while the host is running (they are plaintext to `root` and the `docker` group, by design) and not that
the collector or the backups are encrypted. Those stay separate checklist items.
