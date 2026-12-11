# Environment separation and configuration

This document is the single reference for environment handling in the Eara Stellar Suite backend:
which environments exist, which values are mandatory, which have defaults, what may never be a
default, and where secrets live. It complements `docker-compose.yml` (the local stack) and
`docker/backend.Dockerfile` (the runtime image); it does not repeat the contract, migration or
purchase-flow documentation.

Every variable below was checked against `apitokenStellar/config.py`, the direct `os.environ` reads in
`apitokenStellar/` and the interpolation in `docker-compose.yml`.

---

## 1. Environments

| `ENVIRONMENT` | Purpose | Backend behaviour |
|---|---|---|
| `development` (default) | Local machine and the compose stack | Permissive defaults; `IS_DEVELOPMENT_ENVIROMENT` may be `true` |
| `test` | Automated tests (`pytest`) | Same permissive validation as development |
| `production` | Any shared or mainnet-facing deployment | Strict: weak or development-looking values are rejected at import |

`config.py` reads the settings once at import time (`settings = Settings()`). A rejected value raises
before the application object exists, so a container exits instead of serving traffic with a bad
configuration.

`ENVIRONMENT=production` enforces all of the following at startup:

- `IS_DEVELOPMENT_ENVIROMENT` must be `false`.
- `JWT_SECRET_KEY` must be at least 32 characters and must not contain any of: `test`, `dev`,
  `changeme`, `change-me`, `password`, `secret`, `admin`, `0123456789abcdef`.
- `SQLALCHEMY_DATABASE_URL` must not contain `eara-app-dev`, `eara-migrate-dev`, `:root@` or
  `password`.
- `HVAC_TOKEN` must not be set to a value containing `dev`.
- `ANTIVIRUS_REQUIRED` must be `true` and `ANTIVIRUS_COMMAND` must be non-empty; without a scanner the
  upload path would store files unscanned (D-04).
- `RATE_LIMIT_REDIS_URL` must be a non-empty `redis://` or `rediss://` URL, and
  `RATE_LIMIT_REDIS_FALLBACK_IN_PROCESS` must be `false`. Throttling is only shared when every worker
  and replica reads the same store; a production process must not start with a per-process budget
  (D-02). See [`rate-limits.md`](rate-limits.md).
- Unknown `ENVIRONMENT` values (anything other than `development`, `test`, `production`) are rejected
  in every environment.

The Stellar network has one selector, not a set of endpoints. `STELLAR_NETWORK` derives Horizon, the
Soroban RPC URL, the passphrase, the native XLM SAC and the Compliant-ID registry from a single table
row. Development defaults to `testnet`; a production start must name a recognised network explicitly.
On `testnet` and `futurenet` the four legacy variables (`STELLAR_HORIZON_URL`, `STELLAR_RPC_URL`,
`STELLAR_NETWORK_PASSPHRASE`, `COMPLIANT_ID_CONTRACT_ID`) are accepted only when they match the
selected row and are never used as the effective value. `mainnet` has no RPC or registry in the
table, so both must be supplied explicitly and are validated at startup (D-08): a mainnet process
without `STELLAR_RPC_URL` or `COMPLIANT_ID_CONTRACT_ID`, or carrying the testnet registry, does not
start. See [`stellar-network.md`](stellar-network.md) for the table, the derivations and the mainnet
caveat.

### Precedence

1. Process environment (compose service `environment`, orchestrator, `docker run -e`).
2. `apitokenStellar/.env` when the application runs from the checkout.

The image contains **no** `.env` file: inside a container the process environment is the only source.
Compose passes every backend value explicitly, and an exported shell variable wins over any value
someone writes into a local `.env`.

---

## 2. Required variables

These have no usable default. A start without them fails with a clear error.

| Variable | Read by | Notes |
|---|---|---|
| `SQLALCHEMY_DATABASE_URL` | `config.py` (required field) | SQLAlchemy URL for the **DML-only** application user. Compose builds it from `MYSQL_APP_USER` / `MYSQL_APP_PASSWORD`. `api-migrate` overrides it with the DDL user. |
| `JWT_SECRET_KEY` | `config.py` (required field) | Signs session tokens. Minimum 32 characters in production, no development markers. Generate with `openssl rand -hex 32`. |
| `RATE_LIMIT_REDIS_URL` | `config.py` (required in production) | Shared throttling store (`redis://` or `rediss://`). Optional in development/test, where an empty value selects the in-process counters; production refuses to start without it (D-02). The URL carries a password, so use a URL-safe value and never log it. |

The local compose stack additionally interpolates these with `${VAR:?…}`, so `docker compose up`
refuses to start until they are exported (a blank value is also refused):

| Variable | Consumed by | Notes |
|---|---|---|
| `MYSQL_ROOT_PASSWORD` | `mysql` container | Only for the database container and the one-time user provisioning; never used by an application process. |
| `MYSQL_APP_PASSWORD` | `mysql` init hook, `SQLALCHEMY_DATABASE_URL` | Password of the DML-only application user. |
| `MYSQL_MIGRATE_PASSWORD` | `mysql` init hook, `api-migrate` | Password of the DDL migration user. |
| `VAULT_DEV_TOKEN` | `vault`, every backend job | Historical name for the **API** token id in the local stack (`VAULT_API_TOKEN` on the Vault service, `VAULT_TOKEN` on the API). The local entrypoint issues it with the `eara-api` policy; it is not root. Local-only: a production deployment issues scoped tokens per workload and delivers them as files (see [`production-containers.md`](production-containers.md)). |
| `ADMIN_USER` | `api-init` (`docker.seed_admin`) | Username of the one-time back-office bootstrap. |
| `ADMIN_PASSWORD` | `api-init` (`docker.seed_admin`) | At least 12 characters, not a known weak value, not equal to the username. The bootstrap refuses to create a second administrator, so this is supplied once and can then be removed from the environment. |
| `STELLAR_COMPLIANCE_ADMIN_SECRET_KEY` | `vault-seed` only | Copies the platform's Compliant-ID issuer key into Vault (`eara/platform/compliance-admin`). Compose treats it as optional (`:-`), but without it compliance writes cannot be authorized against the live registry, so a working deployment must provide it. It is read by the seed job only, never by the API. |

`STELLAR_DEPLOY_SECRET_KEY` is a **legacy name**: no current code path reads it. The deploy key lives
in Vault (`eara/platform/deploy`) and is provisioned by `docker.seed_vault`. Do not reintroduce it as
an environment variable.

---

## 3. Optional variables

Defaults are taken from `config.py` (pydantic-settings) or from the compose file, as noted.

| Variable | Default | Used for |
|---|---|---|
| `ENVIRONMENT` | `development` | Selects the validation profile above. |
| `IS_DEVELOPMENT_ENVIROMENT` | `true` | Development shortcuts; must be `false` in production. |
| `DEV_EMAILS` | `[""]` | JSON list (or comma-separated list) of addresses that receive development mail instead of investors. |
| `HVAC_URL` | `http://localhost:8200` | Vault address used when `VAULT_ADDR` is not set. |
| `HVAC_USER` | `api` | Vault userpass username. |
| `HVAC_PASSWORD` | empty | Vault userpass password. |
| `HVAC_TOKEN` | empty | Vault token read by `config.py`; when set it is used before `VAULT_TOKEN`. The local stack passes `VAULT_DEV_TOKEN` as `VAULT_TOKEN` instead. |
| `SLUG_PORJECT_RESIGN` | empty | Project slug used by the legacy project flow. |
| `STELLAR_NETWORK` | `testnet` (development/test only) | The single network selector. `testnet`, `mainnet` or `futurenet`; required in production. |
| `STELLAR_HORIZON_URL` | unset | Validated override. On a defaulted network it must equal the selected row's Horizon URL. |
| `STELLAR_RPC_URL` | unset | Validated override on `testnet`/`futurenet`; **required on `mainnet`**, which has no default Soroban RPC. Must be `http(s)://` and must not be another network's endpoint. |
| `STELLAR_NETWORK_PASSPHRASE` | unset | Validated override. Same rule as above for the passphrase. |
| `COMPLIANT_ID_CONTRACT_ID` | unset | Validated override on `testnet`/`futurenet` (empty or the row's address); **required on `mainnet`**, must be a `C...` contract address and must not be the testnet registry. |
| `ANTIVIRUS_COMMAND` | empty | External scanner command line (split with `shlex`; the file path is appended). Required in production. |
| `ANTIVIRUS_REQUIRED` | `false` | Refuse an upload when no scanner is configured. Must be `true` in production. |
| `ANTIVIRUS_TIMEOUT_SECONDS` | `60` | Wall clock per scanned file. |
| `RATE_LIMIT_REDIS_URL` | empty | Shared throttling store. Empty selects the in-process limiter (development/test only). |
| `RATE_LIMIT_REDIS_KEY_PREFIX` | `eara:rl:` | Key namespace, so one Redis instance can serve several deployments. |
| `RATE_LIMIT_REDIS_TIMEOUT_SECONDS` | `1` | Per-socket-operation timeout. A timeout is a `503` (fail closed), never an allow. |
| `RATE_LIMIT_REDIS_FALLBACK_IN_PROCESS` | `false` | Development/test only: use the process counters when Redis is configured but unreachable. Rejected in production. |
| `LOCK_FILE` | empty | Lock path for one API process; set by compose to `/tmp/api.lock`. |
| `LOCK_FILE_KYC` | empty | Lock path for the KYC worker; set by compose to `/tmp/api_kyc.lock`. |
| `AWS_ENDPOINT_URL` | `http://localhost:4566` | S3-compatible endpoint for document storage. The development default is a localstack address; override it for any real object store. |
| `AWS_REGION_NAME` | `us-east-1` | S3 region. |
| `VAULT_ADDR` | falls back to `HVAC_URL` | Vault address read directly by `vault/vault_client.py`. Compose sets `http://vault:8200`. |
| `VAULT_TOKEN` | empty | Vault token read directly by `vault/vault_client.py`, used after `HVAC_TOKEN`. |
| `VAULT_TOKEN_FILE` | empty | Path to a mounted file holding the Vault token; used when no token is in the environment. Preferred in production (see [`production-containers.md`](production-containers.md)). |
| `LUNARXY_WASM_PATH` | unset | Explicit path to the token wasm for contract deployment; normally resolved from the image (`/app/contracts/lunarxy_token.wasm`), then a locally built wasm mounted by compose (`/contracts-wasm`, so a fresh build wins in development), then the copy kept in the image at `/opt/eara/lunarxy_token.wasm` for when a bind mount hides `/app`, and finally the local workspace build. |
| `MYSQL_DATABASE` | `apitoken` | Database name used by compose and the init hook. |
| `MYSQL_APP_USER` | `eara_app` | DML-only application user created on first boot. |
| `MYSQL_MIGRATE_USER` | `eara_migrate` | DDL migration user created on first boot. |
| `VUE_APP_BASEURL` | `http://127.0.0.1:8123/` (compose) | API origin compiled into both frontends. Build-time value: the browser resolves it, so it must be reachable from the browser, never a container name. |
| `CHOKIDAR_USEPOLLING` | `true` (compose) | File-watch polling for the dev frontend containers. |

### Frontend build-time values

The Vue apps read `VUE_APP_*` values at **compile time** from their own `.env` / `.env.development` /
`.env.desa` files (see each app's directory). Compose overrides `VUE_APP_BASEURL` with a real process
variable because real environment variables beat dotenv in Vue CLI. Of these, only
`VUE_APP_COMPLIANT_ID_CONTRACT_ADDRESS` still carries a contract address, because the Compliant-ID
registry is global; per-investment contracts and the payment token are resolved at runtime from the
backend response. Changing the two app `.env` files therefore requires a rebuild; changing the
backend response does not.

**Production builds.** The committed `.env` defaults `VUE_APP_BASEURL` to the local stack (`http://127.0.0.1:8123/`). A build for any other environment must export `VUE_APP_BASEURL` (the real API origin) before `yarn build`; otherwise the app is compiled against localhost and its content security policy allows only that origin.

---

## 4. Secrets that must never be environment variables

Stellar signing keys are **not** configuration. They live in Vault and are read through
`apitokenStellar/vault/vault_client.py`, which fails closed:

| Vault path (KV v2) | Secret |
|---|---|
| `secret/data/eara/platform/deploy` | Pays wasm upload and contract creation fees |
| `secret/data/eara/platform/compliance-admin` | Admin of the global Compliant-ID registry |
| `secret/data/eara/invests/{id}/signer` | Ed25519 key that signs `user_mint` messages |
| `secret/data/eara/invests/{id}/relayer` | Source account for custodial mints |

A missing path raises `SecretNotFoundError` (mapped to HTTP 409); an unreachable Vault raises
`SecretBackendError` (503). There is deliberately **no** fallback to a database column, an
environment variable or a freshly generated key: a new key would silently stop matching the
`signer_key` stored on-chain.

KV and database backups are the only place these values exist outside Vault. Nothing under
`docker/vault/` (server config, unseal material, init output) may be committed, baked into an image or
copied into a build context. `docker/vault/entrypoint.sh` deletes the legacy shared `root-token` file
on every boot; nothing reads it any more.

---

## 5. Forbidden defaults

The following are not permitted anywhere in tracked files, images or build contexts:

- A committed `.env` with real values. `.env.example` documents names only.
- A JWT secret with a default, a short value, or a development marker (`test`, `dev`, `changeme`,
  `password`, …).
- A default administrator account or a default password (`admin`/`admin`, `123456`, …). The
  bootstrap is one-time, externally supplied, and refuses weak values.
- Database credentials shared between the application and migration users, or a `root` URL used by
  an application process.
- The deploy key and the compliance key sharing one value. The deploy key pays fees and loses all
  authority after `__construct`; the compliance key can suspend users and add trusted issuers
  globally. Merging them would extend a deploy-path leak to every user.
- A root Vault token in a runtime workload. The local compose file issues one scoped token per
  workload and keeps root only inside the bootstrap block of `docker/vault/entrypoint.sh`; a real
  deployment issues scoped tokens per workload and delivers them as files.
- Testnet addresses or testnet network passphrases in a production deployment.
- Any secret passed in `argv`, printed to stdout, or left in a temporary file (see the
  deployment-security spec).

Development and test keys may remain in place while the project is in development; rotation of every
previously exposed key is gated on the mainnet launch (task 15.4), not on day-to-day work.

---

## 6. Local stack versus the runtime image

The image and the dev stack are configured differently on purpose. `docker/backend.Dockerfile` is the
development image; the production image is `docker/backend.prod.Dockerfile` and is described in
[`production-containers.md`](production-containers.md).

| | Local compose (`api` service) | Runtime image |
|---|---|---|
| Code | Bind mount `./apitokenStellar:/app`, which **masks** the image content, so edits reload live | Explicit `COPY` allowlist from `docker/backend.Dockerfile` |
| `.env` | Read from the host checkout | Absent; the process environment is the only source |
| Uploads | Land in `./apitokenStellar/public` and `./apitokenStellar/private` on the host through the bind mount | `public/` and `private/` are empty directories; mount a volume for persistence |
| Logs | `log.txt` appears on the host | Not present; container logs only |
| Secrets | Vault container with fixed-id tokens scoped per workload | Vault, with operator-issued tokens delivered as files (`VAULT_TOKEN_FILE`) |
| Reload | `uvicorn --reload` from the image `CMD`, with host code | Same image, controlled by the orchestrator |

The bind mount is intentional and must not be removed from the dev stack: without it, live reload and
host-visible uploads stop working. It also means the dev stack does not exercise the image's copy
allowlist, so the image has to be inspected explicitly (next section).

Container logs are not a file inside the image: both compose files pin the `json-file` driver with a
size cap (development 20 MiB × 5 per container, production 50 MiB × 5), and the host keeps the ring.
Retention, who may read it, how to export it and where at-rest encryption lives are in
[`log-retention.md`](log-retention.md). At-rest encryption is a property of the filesystem under
`DockerRootDir`, and the executable gate for it is `scripts/verify-log-encryption.sh`
(`make verify-log-encryption`): exit `0` is required before a production stack starts, and it is not
part of `make verify` because neither a developer machine nor CI has an encrypted Docker root. In
development the bind mount also means `log.txt` reappears on the host; it is not the log stream and
must not be treated as one.

The root `.dockerignore` and the explicit `COPY` allowlist in `docker/backend.Dockerfile` are two
halves of one control:

- `.dockerignore` keeps secrets (`.env*`, key material, `docker/vault`), logs, uploads, virtualenvs,
  caches, `node_modules`, the frontends and the tests out of the **build context**.
- the Dockerfile copies only the paths the runtime needs, so a file that is not in the allowlist
  cannot reach the image even if it slips past `.dockerignore`.

`apitokenStellar/tests/test_image_hygiene.py` asserts both properties statically, and can inspect a
built image when `EARA_IMAGE` is set.

### Verifying the image

```bash
# From the repository root.
docker build -f docker/backend.Dockerfile -t eara-backend:hygiene .
docker run --rm --entrypoint sh eara-backend:hygiene -c \
  'ls -a /app; find / -xdev \
     \( -path /etc/ssl -o -path /usr/lib/ssl -o -path "*/certifi" -o -path /var/log \) \
     -prune -o \
     \( -name ".env*" -o -name "*.log" -o -name "log.txt" -o -name "upload_files" \
        -o -name "*.pem" -o -name "*.key" -o -name "root-token" -o -name "kyc" \
        -o -name "documents" \) -print'
EARA_IMAGE=eara-backend:hygiene uv run --project apitokenStellar pytest \
  apitokenStellar/tests/test_image_hygiene.py
```

Expected: `/app` contains only the allowlisted source, the empty `public/` and `private/`, the wasm and
the manifests; the `find` prints nothing. The OS CA bundle (`/etc/ssl`, `/usr/lib/ssl`, `certifi`) and
apt's own `/var/log` files are pruned: they are legitimate image content and a bare `find /` reports
them.

---

## 7. Startup checklist

For any non-development deployment:

1. Set `ENVIRONMENT=production` and `IS_DEVELOPMENT_ENVIROMENT=false`.
2. Provide `SQLALCHEMY_DATABASE_URL` for the DML user and a separate DDL URL for the migration job.
3. Provide a fresh `JWT_SECRET_KEY` (32+ random bytes, no markers).
4. Set `STELLAR_NETWORK` to the target network (`testnet`, `mainnet` or `futurenet`). On `testnet`
   and `futurenet`, do not set the legacy endpoint/passphrase/registry variables; startup rejects
   any value that disagrees with the selector. On `mainnet`, `STELLAR_RPC_URL` and
   `COMPLIANT_ID_CONTRACT_ID` are mandatory: there is no default Soroban RPC for mainnet and no
   registry in the table, and the process refuses to start without both (D-08). Deploying that
   registry is a separate prerequisite. See [`stellar-network.md`](stellar-network.md), including
   the mainnet caveat.
5. Point `VAULT_ADDR` at the real Vault and give each workload its own scoped token delivered as a
   file readable by uid 10001 (`VAULT_TOKEN_FILE`); do not set `VAULT_DEV_TOKEN` or any root token.
   See [`production-containers.md`](production-containers.md).
6. Provide a Redis store for throttling (`RATE_LIMIT_REDIS_URL`, derived from `REDIS_PASSWORD` in
   `docker-compose.prod.yml`). The API fails closed with `503` if the store is unreachable, so treat
   it as a dependency with the same availability expectation as MySQL. See
   [`rate-limits.md`](rate-limits.md).
7. Bootstrap the administrator once with a strong `ADMIN_USER` / `ADMIN_PASSWORD`, then remove the
   password from the environment.
8. Set `FORWARDED_ALLOW_IPS` to the edge proxy's address or CIDR. Uvicorn rewrites
   `request.client.host` from `X-Forwarded-For` for the peers listed there, and every per-IP throttle
   plus the audit IP depends on it, so `*` is refused at startup and compose will not start `api`
   without the variable. See [`rate-limits.md`](rate-limits.md).
9. Run the migration job before the API; the API refuses to start on a stale Alembic revision.
10. Prove the Docker host stores container logs on an encrypted filesystem:
    `scripts/verify-log-encryption.sh` must exit `0` (D-06 gate; exit `2` blocks the deployment).
    Rotation, access and the encryption model are in [`log-retention.md`](log-retention.md).
11. Complete the pre-mainnet key rotation ([checklist](pre-mainnet-key-rotation.md), task 15.4) before pointing anything at mainnet.

Every process that imports `config.py` with `ENVIRONMENT=production` — the API, `api-migrate` and
`api-init` — also needs `ANTIVIRUS_COMMAND`, `ANTIVIRUS_REQUIRED=true` and `RATE_LIMIT_REDIS_URL`,
or it exits at startup.
`docker-compose.prod.yml` pins `ANTIVIRUS_REQUIRED=true` and interpolates
`${ANTIVIRUS_COMMAND:?ANTIVIRUS_COMMAND is required}` into all three services, so export a scanner
command (for example `clamdscan --no-summary --infected`) before `docker compose up`.
