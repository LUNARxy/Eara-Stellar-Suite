## Install uv

Dependencies are managed with [uv](https://docs.astral.sh/uv/).

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

## Install dependencies

```bash
uv sync
```

This creates `.venv` and installs the exact versions pinned in `uv.lock`.

## Database schema and migrations

The database schema is owned by Alembic migrations. The application never creates or alters
tables: `Base.metadata.create_all()` has been removed from `main.py`, and `main` now refuses to
import against a schema that is not at the packaged revision. At import time, before the server
starts, it compares the `alembic_version` row in the database with the head revision of this
checkout and raises
`Database schema is not at the expected Alembic revision` when they differ (see
`api/v1/db_revision.py`). Tables exist only after `alembic upgrade head` has run.

Useful checks:

```bash
uv run alembic heads     # head packaged in this checkout
uv run alembic current   # revision recorded in the database
```

Revision scripts live in `alembic/versions/`. The baseline (`64669b809089`) is generated from the
models; every later revision is additive.

### Writing a revision that works on MySQL

The stack runs MySQL 8, and Alembic's MySQL dialect is stricter than SQLite's batch mode (which
recreates the table and hides most of this). Two rules apply to every revision:

- **Every `alter_column` that renames or retypes a column passes `existing_type` (and
  `existing_nullable` / `nullable` when it matters).** MySQL `ALTER TABLE … CHANGE/MODIFY COLUMN`
  requires the old type; without it Alembic raises
  `All MySQL CHANGE/MODIFY COLUMN operations require the existing type`. Without
  `existing_nullable`, Alembic assumes `nullable=True` and silently weakens a `NOT NULL` column. The
  money revision (`e6b3c9d2a4f8`) and its downgrade carry both on every such call.
- **A downgrade must not `drop_index` an index that backs a foreign key.** MySQL refuses with error
  1553. Drop the table instead; `DROP TABLE` removes the index and the constraint on both dialects.
  The downgrades of `9a1c4e7d2b30`, `c4d8e2f1a9b7`, `e8b4a2c6d1f0` and the others follow this, and
  keep the explicit `drop_index` only for non-FK indexes.

After editing, replay the whole chain on a throwaway MySQL database — `upgrade head`, `downgrade
base`, `upgrade head` again — not just `create_all` plus `stamp head`, which never runs the DDL path.

`uv run alembic check` on MySQL reports six `modify_comment` operations as a known difference
(recorded 2026-12-02):
`invest.total_amount_invested_completed`, `invest_mint_phases.price_fiat`, `invest_profit.profit`,
`reconciliation_report.details`, `users_admins.role` and `users_invest.fees` carry a `comment=` in
the models that the migrations do not set. This is a comment-only diff: there is **no type,
nullability or index drift**, and the same check on SQLite is clean. Do not "fix" it by adding random
`existing_type` values, and do not read it as schema drift.

### Two database users

The schema is not touched by the process that serves requests: the stack uses two MySQL users with
different rights.

| User | Rights on the schema | Used by |
|---|---|---|
| `eara_app` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` only | `api`, `api-init`, `api-seed`, `vault-seed` |
| `eara_migrate` | `ALL` (DDL + DML) | `api-migrate` only |

Both are created once by `docker/mysql/init/01-database-users.sh` when the MySQL container
initialises an **empty** data directory. The API URL in `docker-compose.yml` is the DML user;
`api-migrate` overrides `SQLALCHEMY_DATABASE_URL` with the DDL user, so a migration is the only
path that can change the schema. Credentials are overridable through `MYSQL_APP_USER`,
`MYSQL_APP_PASSWORD`, `MYSQL_MIGRATE_USER` and `MYSQL_MIGRATE_PASSWORD`.

Because the application user has no DDL rights, `uv run alembic upgrade head` against a database
that uses `eara_app` fails with `CREATE command denied`. Run migrations with the migration user
(or through the compose job) when working outside Docker.

## Run the application

Without Docker, the schema has to be migrated first:

```bash
uv run alembic upgrade head
uv run uvicorn main:app --reload
```

See the repository `AGENTS.md` for the required environment variables: `config.py` fails at
import without `SQLALCHEMY_DATABASE_URL` and `JWT_SECRET_KEY`. The Stellar network is selected with
the single `STELLAR_NETWORK` setting; the table, the derived endpoints and the legacy overrides are
in [`docs/stellar-network.md`](../docs/stellar-network.md).

## Run the local stack

The compose stack reads seven mandatory values and has no defaults for them. Keep them in a file
outside the checkout (mode `600`) and pass it explicitly; do **not** create a `.env` at the
repository root, which compose would read silently:

```bash
export ENVF=$HOME/.config/eara/testnet.env
docker compose --env-file "$ENVF" config --quiet     # validate the model first
docker compose --env-file "$ENVF" up -d --build     # first run
docker compose --env-file "$ENVF" up -d             # later runs
```

The required list is in [`docs/environments.md`](../docs/environments.md) §2. Startup is ordered by
`depends_on` conditions and completes without waiting on your side:

```
mysql (healthy) -> api-migrate -> api-init -> api-seed -> vault -> vault-seed -> api -> admin/investor
```

- `api-migrate` runs `python -m alembic upgrade head` with the DDL user.
- `api-init` inserts the first back-office admin (there is no admin registration endpoint), then
  `api-seed` adds the demo invests, then `vault-seed` copies the signing keys into Vault.
- `api` repeats the revision check at import, so a failed migration stops the stack instead of
  serving queries against an old schema.

Once it is up: API at `http://127.0.0.1:8123/docs`, admin at `http://127.0.0.1:8081/earastellaradmin/`,
investor at `http://127.0.0.1:8082/earastellarapp/`, MySQL on `127.0.0.1:3307`. `/docs` is served but
intentionally empty: every router is registered with `include_in_schema=False`, so discover endpoints
in the code or in the docs below.

## Deploying and operating an invest

A per-invest LunarXY contract is deployed from the admin UI (or `POST
/v1/private/invest/phases_mint/deploy_contract/{invest_id}`), never from a shell script: the backend
claims the row, provisions the signer in Vault, derives the contract id, uploads the wasm and records
`contract_address` + `wasm_hash`. The constructor receives the compliance registry, the signer key and
the payment-token allowlist from configuration, so nothing has to be registered afterwards.

```bash
# Report recorded state against the chain. Never deploys, never writes a contract id.
uv run python -m process.reconcile_deployments

# Backfill relayer/signer secrets for invests that predate provisioning (prints addresses only).
uv run python -m process.provision_relayers [--invest ID] [--dry-run]
```

Funding a treasury is a separate, testnet-only step run from the repository root:
`scripts/fund-treasury.sh <invest_id> [--dry-run]` (an account that already exists is never fauceted).
States, idempotency, reconcile report statuses and the recovery runbook are in
[`docs/deployment-lifecycle.md`](../docs/deployment-lifecycle.md); the deploy-a-project walkthrough is
in the repository [`README.md`](../README.md#deploy-a-project-contract).

## One-time reset after changing the user grants

The init hook in `docker/mysql/init/` runs only when MySQL initialises an empty data directory. An
existing `mysql-data` volume is never re-provisioned, so after pulling a change to those grants
(or the first time you pull a version that introduces `eara_app` and `eara_migrate`) the volume
still holds the old users and privileges. `api-migrate` then fails to authenticate, and `api`
fails its revision check.

Reset the local stack once:

```bash
docker compose --env-file "$ENVF" down -v
docker compose --env-file "$ENVF" up --build
```

`-v` deletes **all** named volumes of this stack: `mysql-data`, `vault-data`,
`admin-node-modules` and `investor-node-modules`. In particular, `vault-data` holds the per-invest
signer keys; if one of those public keys is already registered on-chain as a contract's signer key, the
regenerated key no longer matches it and signed mints on that contract stop verifying. On a local
setup whose contracts are disposable that is acceptable. Otherwise drop only MySQL:

```bash
docker compose --env-file "$ENVF" down
docker volume rm eara-stellar-suite_mysql-data
docker compose --env-file "$ENVF" up
```

## Changing a migration: rebuild the images

`api-migrate`, `api-init` and `api-seed` run code baked into their images and have **no bind
mount**; only the `api` service mounts `./apitokenStellar`. A revision file added or edited on the
host is therefore invisible to `api-migrate` until its image is rebuilt:

```bash
docker compose --env-file "$ENVF" build api-migrate
docker compose --env-file "$ENVF" up -d
```

If you skip the rebuild, `api-migrate` re-applies the previous head while `api` (which does read the
bind-mounted checkout) keeps exiting with `Database schema is not at the expected Alembic revision`.
`docker compose --env-file "$ENVF" up --build` rebuilds every service at once; the Rust wasm stage is cached, so the
cost is limited to the Python layers.

## Verify migrations and grants

```bash
# 1. Migrations and constraints, no server required (the suite migrates a throwaway SQLite file)
uv run pytest

# 2. The heads agree, and the migration job can run as written
uv run alembic heads
docker compose --env-file "$ENVF" run --rm api-migrate
docker compose --env-file "$ENVF" exec mysql \
  mysql -uroot -proot apitoken -e "SELECT version_num FROM alembic_version;"

# 3. The application user cannot change the schema
docker compose --env-file "$ENVF" exec mysql mysql -ueara_app -peara-app-dev apitoken \
  -e "CREATE TABLE ddl_probe (id INT);"
# -> ERROR 1142 (42000): CREATE command denied to user 'eara_app'@'localhost' for table 'ddl_probe'

# 4. The migration user can
docker compose --env-file "$ENVF" exec mysql mysql -ueara_migrate -peara-migrate-dev apitoken \
  -e "CREATE TABLE ddl_probe (id INT); DROP TABLE ddl_probe;"

# 5. The API is serving
curl -fsS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8123/docs
```

The passwords in steps 3 and 4 are the defaults from `docker-compose.yml`; substitute
`MYSQL_APP_PASSWORD` / `MYSQL_MIGRATE_PASSWORD` if you changed them. Step 3 is expected to fail with
`ERROR 1142`; anything else, including success, means the grants are wrong and the volume needs the
reset described above.

## Session transport (refresh cookie, CSRF, CORS)

Tasks 8.1, 8.2, 8.3 and 8.4 are implemented on both sides. The table below is the short version;
[`docs/session-lifecycle.md`](../docs/session-lifecycle.md) is the full contract, including the
frontend restore/single-flight/replay behaviour and the known limitations.

| Item | Contract |
|---|---|
| `POST /v1/public/login/access_token` | OAuth2 form. Body: `access_token`, `token_type`, `expires_in`, `expiration`, `user_id`, `csrf_token`. **No refresh token in the body.** Sets both cookies. |
| `GET /v1/public/login/access_token_refresh` | Reads the refresh cookie, rotates it, returns the same body shape. Requires `X-CSRF-Token`. 401 without a valid cookie, 403 without CSRF. |
| `POST /v1/public/login/logout` | Revokes the whole refresh family and clears the cookies. Requires `X-CSRF-Token`. |

| Cookie | Flags |
|---|---|
| `eara_refresh` | `HttpOnly; SameSite=Lax; Path=/v1/public/login` (+ `Secure` outside development, `Max-Age` = refresh lifetime) |
| `eara_csrf` | readable, same flags without `HttpOnly` |

- The access token lives **in memory only**. `expiration` is the refresh-session expiry (ms) and keeps
  its old meaning; `expires_in` is the access-token lifetime in seconds (10 minutes by default).
- The rotation is server-side: `user_session` stores only token hashes. Presenting an already-rotated
  refresh token revokes the whole family (`revoked_reason='reuse_detected'`).
- Every protected request reloads the account: `token_version`, `is_active`, role and KYC come from
  the database, never from the token. Password changes and deactivations bump `token_version` and
  revoke sessions; KYC changes bump it and keep the session, so the next refresh carries the new
  state. Signing endpoints also re-check KYC and the bound wallet.
- The SPA has to send `X-CSRF-Token` on refresh and logout. Both apps keep that value in the
  persisted Vuex store (`localStorage`), which is what makes the refresh after a reload possible; it
  is not a credential, and a cross-origin SPA cannot read the API's cookie.
- CORS is `CORS_ALLOWED_ORIGINS`: an exact list, no wildcard. Development defaults to the Vue dev
  ports; every other environment defaults to **empty** (no cross-origin access) and must set it.
- Cross-site development (frontend on another origin than the API) needs
  `AUTH_COOKIE_SAMESITE=none` plus HTTPS, or a same-origin proxy; `Lax` cookies are not sent on
  cross-site XHR.

## Authentication throttling and password reset

Task 8.5. [`docs/rate-limits.md`](../docs/rate-limits.md) is the full table of limits, the backoff
formula and the proxy layer.

- Login is limited per account (5 failures / 15 min) and per IP (20 failures / 15 min). The check
  runs **before** the password comparison; exceeding a budget answers `429` with `Retry-After`.
- An unknown account verifies against a dummy bcrypt hash, so it costs the same as a wrong password
  and returns the identical `400 {"detail": "server.Incorrect email or password"}`.
- Password recovery is now two POSTs: `POST /v1/public/login/password_reset/request`
  (`{"email", "language"}` → always `{"ok": true}`) and
  `POST /v1/public/login/password_reset/confirm` (`{"token", "new_password"}`). The token is 256-bit,
  single use, valid 15 minutes and stored only as a SHA-256 hash; confirming revokes every refresh
  session and bumps `token_version`. The old `GET /email_recovery_pass/{email}` route is gone.
  `superWebStellar` still calls that GET and needs updating to the new pair (frontends are out of
  this task).
- `security_audit_event` records every login, reset, registration and KYC-submission attempt.
- The proxy limit in [`docker/proxy/nginx.conf`](../docker/proxy/nginx.conf) is the independent second
  layer; it is not wired into `docker-compose.yml` and must be placed in front of the API at the edge.

## Access control (roles and invest scope)

Tasks 9.1–9.5. [`docs/access-control.md`](../docs/access-control.md) is the full reference: role
resolution, the scope table, the endpoint matrix and the grant runbook.

- `users_admins.role` holds `ROLE_SUPERADMIN` (global) or `ROLE_PROJECT_ADMIN` (scoped to the invests
  in `admin_invest_scope`). The token keeps `ROLE_ADMIN`; the effective role and the scope are
  re-read from the database on every request, so a change applies immediately.
- A `NULL` or unknown role fails closed as `ROLE_PROJECT_ADMIN`, and a scoped administrator with no
  grants is denied everywhere. A resource outside the scope answers `404`, never `403`, so the
  response cannot confirm that the invest exists.
- `POST /v1/private/invest` is superadmin-only: a new invest has no scope yet, so only a global
  administrator can create the tenant a grant would point at.
- Identity/KYC, the platform wallet ledger and the investor mint are deliberately not invest-scoped;
  they are global or self-service. See §3.5 of the document.
- **There is no API to grant a scope.** It is SQL against `admin_invest_scope`; the runbook in §7 of
  the document includes grant, revoke, verify and the audit query.
- Rejected attempts are recorded as `security_audit_event(event='invest_scope', outcome='denied')`.

## KYC document protection

Task 11.5. [`docs/kyc-protection.md`](../docs/kyc-protection.md) is the reference: storage format,
signed-URL contract, audit events, retention/backup commands and the frontend contract change.

- KYC documents are envelope-encrypted per file with a Vault Transit data key and stored under
  `KYC_STORAGE_ROOT` (default `private/kyc`, a dedicated volume in compose) with `0700`/`0600`
  permissions. Nothing is written under `public/` and there is no static route.
- The only read path is `GET /v1/public/kyc/documents/{id}?...&sig=...`: a short-lived HMAC URL bound
  to the document, the requester, their role and the purpose. `GET /v1/private/kyc/documents/{id}/url`
  mints it. Every outcome is audited as `security_audit_event(event='kyc_document_access')`.
- If Vault is unavailable the upload and the download fail with `503`; there is no plaintext fallback.
- Retention is `KYC_RETENTION_DAYS` (sidecar `retention_until`), purged with
  `python -m api.v1.services.kyc_retention purge`. Backups are Transit-encrypted:
  `python -m api.v1.services.kyc_backup create|restore`.
- `GET /v1/private/users/user` now returns `download_url` per document and `file: null`. The Vue apps
  must switch to it; that change is reported, not applied here.

## Related documents

- [`docs/rate-limits.md`](../docs/rate-limits.md) — exact limits, progressive backoff, uniform
  responses, reset-token lifecycle, audit fields and the proxy configuration.
- [`docs/session-lifecycle.md`](../docs/session-lifecycle.md) — cookies, rotation, reuse detection,
  revocation, CSRF, frontend restore/single-flight/replay and the maintainer checklist.
- [`docs/purchase-flow.md`](../docs/purchase-flow.md) — hybrid purchase flow, order states, endpoints
  and custodial reconciliation.
- [`docs/wallet-binding.md`](../docs/wallet-binding.md) — signed wallet binding/rebinding: challenge
  fields, endpoints, KYC reset and the support runbook.
- [`docs/deployment-lifecycle.md`](../docs/deployment-lifecycle.md) — per-invest contract deployment
  states, claim/idempotency, Vault signer with CAS, reconciliation and the recovery runbook.
- [`docs/pre-mainnet-key-rotation.md`](../docs/pre-mainnet-key-rotation.md) — the pre-mainnet key-rotation checklist (JWT, database, Vault, deployment, compliance, signer and relayer keys), with method, verification and owner; not executed.
- [`docs/access-control.md`](../docs/access-control.md) — roles, `admin_invest_scope`, the endpoint
  role matrix, denial auditing, the grant/revoke runbook and the scope migration.
- [`docs/kyc-protection.md`](../docs/kyc-protection.md) — KYC envelope encryption, signed-URL
  contract, access audit, retention/backup jobs and the legacy migration.
- [`docs/content-sanitization.md`](../docs/content-sanitization.md) — CMS HTML allowlist (backend and
  DOMPurify), KYC text as plain text, the CSP for both frontends and the `style-src-attr` decision.
- [`docs/data-handling.md`](../docs/data-handling.md) — the consolidated data-handling rules:
  allowlisted logging and its retention gap, CMS/KYC sanitization, upload limits, antivirus, and KYC
  encryption, signed URLs, retention and backups with the exact defaults.
- [`docs/security-test-matrix.md`](../docs/security-test-matrix.md) — scenario-to-test traceability for
  the security-hardening change.
