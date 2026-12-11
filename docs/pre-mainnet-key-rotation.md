# Pre-mainnet key-rotation checklist

| Field | Value |
|---|---|
| Change | `security-hardening` (OpenSpec), task 15.4 |
| Status | **Prepared — not executed** |
| Prepared | 2026-12-03 |
| Gate | Every mainnet deployment |
| Scope | Every credential that could have been exposed through an image, a log, compose, a script, a development `.env`, a database column or a Vault bootstrap file |
| Coordinator | Security Lead |

> **Decision recorded.** Development and test keys are deliberately left in place while the project is in
> development (decision 9; `docs/environments.md` §5). This checklist is the gate for mainnet, written now
> so that rotation is a mechanical, reviewed operation later. **No rotation has been performed.** No key
> was read, copied, moved or regenerated to produce this document.

## 1. What "exposed" means here

A credential is on this list when it could have left its intended boundary, not when a leak has been
proven. Each item is therefore treated as compromised until rotation and verification prove otherwise.

| Vector | Evidence in this repository | Consequence |
|---|---|---|
| Root Docker build context with no `.dockerignore` | Audit H-19 at commit `e048a1d`: `docker-compose.yml` built from the repository root and `docker/backend.Dockerfile` copied the backend tree; `log.txt` existed. The root `.dockerignore` and the explicit `COPY` allowlist are the fix, but old image tags and registry layers still exist. | `.env`, logs and uploads could be read from an image layer. Every value in a development `.env` must be assumed readable. |
| Compose defaults | Audit C-09: fixed JWT configuration, `admin`/`admin` bootstrap, MySQL root/default credentials, shared Vault token plumbing. | Anyone who knows the defaults gets administrator-equivalent access. |
| Shared Vault root token persisted on disk | Audit H-03; `docker/vault/entrypoint.sh` still reads `/vault/data/.init.json` and deletes the legacy `/vault/data/root-token`. | Root reads every deploy, compliance, signer and relayer secret. |
| Request/response logging | Audit H-04: headers and bodies were logged before the allowlist middleware. | Bearer tokens, signatures and personal data reached `log.txt` and image layers. |
| Environment variables | Compose and `docker run -e` values are visible in `docker inspect`, `/proc/<pid>/environ` and crash dumps. | Every secret passed as an environment variable was readable by anyone with host or container access. |
| Committed Compose defaults for Vault workloads | `VAULT_SEED_TOKEN:-eara-seed-dev-token` and `VAULT_DEPLOY_TOKEN:-eara-deploy-dev-token` in `docker-compose.yml`. | The token ids are public; a reachable dev Vault accepts them. |
| Plaintext database columns | `docker/seed_vault.py` reads the legacy `invest.sign_secret` and `pooled_wallet_key` columns when they still exist. | Every database dump or backup made before the Vault migration may contain mint signer and relayer seeds. |
| Historical hardcoded keys | The 2026-10-16 security remediation (see [`security-audit-summary.md`](security-audit-summary.md)): `CLUB_MINT_PK`, `CLUB_WITHDRAW_PK`, `CLUB_FOUNDER_MINT_PK`, `SECRET_KEY`. | Values were removed from this repo; whether they ever controlled live assets outside it is unconfirmed. |
| Shell history, docs and examples | `stellar_contracts/scripts/*.sh` examples use profile names such as `admin1` and `dev_account`. `secret-safety.sh` now rejects an inline `S...` seed. | Seeds typed as arguments remain in shell history, CI logs and process tables. |
| Committed test keys | `stellar_contracts/contracts/lunarxy-token/src/test.rs` and `test_helpers.rs` use fixed Ed25519 seeds (`0x51`–`0x54`). | Public by construction; safe only while they never become a real signer. |

## 2. Inventory at a glance

`State` is `pending — not executed` for every row. The detailed procedure is in §3.

| ID | Credential | Class | Primary location | Owner | State |
|---|---|---|---|---|---|
| K-01 | JWT signing secret (`JWT_SECRET_KEY`) | Platform secret | `apitokenStellar/.env`; process environment | Platform Lead | pending — not executed |
| K-02 | Administrator bootstrap credential (`ADMIN_USER` / `ADMIN_PASSWORD`) | Platform secret | Compose env; `users_admins` row | Platform Admin | pending — not executed |
| K-03 | MySQL `root` password | Database credential | `MYSQL_ROOT_PASSWORD`; container env and healthcheck | DBA | pending — not executed |
| K-04 | MySQL application user password (`eara_app`) | Database credential | `MYSQL_APP_PASSWORD`; `SQLALCHEMY_DATABASE_URL` | DBA / Backend Lead | pending — not executed |
| K-05 | MySQL migration user password (`eara_migrate`) | Database credential | `MYSQL_MIGRATE_PASSWORD`; `api-migrate` URL | DBA | pending — not executed |
| K-06 | Vault root token (legacy and any current) | Vault credential | `/vault/data/.init.json`; legacy `root-token`; operator copies | Security Lead | pending — not executed |
| K-07 | Vault unseal key share(s) | Vault credential | `.init.json` `unseal_keys_b64`; operator safes | Security Lead | pending — not executed |
| K-08 | Vault API token (`eara-api`) | Vault credential | `VAULT_DEV_TOKEN` → `VAULT_TOKEN`; `VAULT_TOKEN_FILE` | DevOps | pending — not executed |
| K-09 | Vault seed token (`eara-seed`) | Vault credential | `VAULT_SEED_TOKEN`; default `eara-seed-dev-token` | DevOps | pending — not executed |
| K-10 | Vault deploy token (`eara-deploy`) | Vault credential | `VAULT_DEPLOY_TOKEN`; default `eara-deploy-dev-token` | DevOps | pending — not executed |
| K-11 | Platform deploy key | Stellar signing key | Vault `eara/platform/deploy`; legacy `STELLAR_DEPLOY_SECRET_KEY` | Contracts Lead | pending — not executed |
| K-12 | Compliant-ID compliance admin key | Stellar signing key | Vault `eara/platform/compliance-admin` | Compliance Lead | pending — not executed |
| K-13 | Per-invest mint signer keys | Stellar signing key | Vault `eara/invests/{id}/signer`; legacy `invest.sign_secret` | Contracts Lead | pending — not executed |
| K-14 | Per-invest relayer / treasury keys | Stellar signing key | Vault `eara/invests/{id}/relayer`; legacy `invest.pooled_wallet_key` | Treasury Ops | pending — not executed |
| K-15 | token contract administrator keys | Contract governance key | `stellar keys` profiles; on-chain `get_admins` | Governance Lead | pending — not executed |
| K-16 | Compliant-ID administrator keys | Contract governance key | `stellar keys` profiles; on-chain `get_admins` | Compliance Lead | pending — not executed |
| K-17 | Deployment source account (`--source`) | Stellar signing key | `stellar keys` keyring; `deployed/<network>.env` `SOURCE` | Contracts Lead | pending — not executed |
| K-18 | PEM / seed files on disk | Key material | `stellar_contracts/private.pem` default; `*.pem`, `*.key`, `.secrets` | Security Lead | pending — not executed |
| K-19 | Vault Transit KYC key (`eara-kyc-documents`) | Encryption key | Vault Transit; wrapped data keys | Backend Lead | pending — not executed |
| K-20 | Legacy hardcoded platform keys (`CLUB_*`, `SECRET_KEY`) | Historical credential | Parent platform; 2026-10-16 audit note | Platform Security | pending — not executed |
| K-21 | Test-only Ed25519 fixture seeds (`0x51`–`0x54`) | Test-only key | `lunarxy-token/src/test.rs`, `test_helpers.rs`, snapshots | Contracts Lead | pending — not executed |
| K-22 | Vault userpass credential (`HVAC_USER` / `HVAC_PASSWORD`) | Vault credential | `apitokenStellar/.env`; process environment | Security Lead | pending — not executed |

## 3. Per-key procedure

### K-01 — JWT signing secret

- **Identifier:** `JWT_SECRET_KEY`.
- **Where it lives:** `apitokenStellar/.env` (development value), the process environment in both compose
  files, and any orchestrator configuration. The `.env.example` note records that it was hardcoded in
  `api/v1/deps.py` before 2026-10-16.
- **Why it is considered exposed:** the development value is a published constant
  (`0123456789abcdef…`) that production validation explicitly rejects; a pre-`.dockerignore` image could
  contain the `.env` that held it; a forged key mints access and refresh tokens for any role. Rotating it
  also revokes every bearer token that reached `log.txt` under H-04.
- **Rotation:** generate 32 random bytes on a clean host (`openssl rand -hex 32`); store the value in the
  production secret manager; deploy to every API replica; start with `ENVIRONMENT=production` and confirm
  the value is accepted while the development constant is rejected. Never reuse the development value.
- **Verification:** a token minted before the change returns `401`; a fresh login and refresh succeed;
  `grep` for the old value in logs and images returns nothing; `tests/test_config_startup.py` still rejects
  test and Compose-default secrets. Outstanding KYC signed URLs (HMAC derived from this key, maximum
  900 s) expire on their own.
- **Order / dependencies:** rotate with the database and Vault work in one window, because every session
  ends. Do it before K-02 so the new administrator logs in against the new key.
- **Owner:** Platform Lead.
- **State:** `pending` — not executed.

### K-02 — Administrator bootstrap credential

- **Identifier:** `ADMIN_USER` / `ADMIN_PASSWORD`; legacy `admin` / `admin`.
- **Where it lives:** the `api-init` service environment, `docker/seed_admin.py`, and the `users_admins`
  row in any MySQL volume created before the one-time bootstrap change.
- **Why it is considered exposed:** Compose and `AGENTS.md` documented `admin`/`admin`; audit C-09
  confirmed the fixed default; the password travelled in the environment and in shell history. A volume
  created before the current seed still holds the old hash even though the seed now refuses weak values.
  Login bodies were logged before the allowlist middleware (H-04), so the old password may also be in
  `log.txt` and in old image layers. Admin login reads `users_admins` (`public_login.py`), not the investor `users` table.
- **Rotation:** choose a new unique administrator name and a 12+ character password that is not the
  username. The bootstrap refuses to create a second administrator, so rotate the existing row: update
  `users_admins.hashed_password` with a one-off script that uses `_get_password_hash`, or rebuild the
  database and run `python -m docker.seed_admin` with the new values on a fresh volume. There is no admin
  password-reset endpoint. Remove `ADMIN_PASSWORD` and `ADMIN_USER` from the runtime environment after the
  bootstrap.
- **Verification:** the old credential returns `401`; the new one logs in and reaches the admin console;
  `SELECT user FROM users_admins` lists only the intended accounts; no plaintext password remains in the
  environment, compose file, shell history or image.
- **Order / dependencies:** after K-01 and after migrations; before the admin UI is exposed.
- **Owner:** Platform Admin.
- **State:** `pending` — not executed.

### K-03 — MySQL `root` password

- **Identifier:** `MYSQL_ROOT_PASSWORD`.
- **Where it lives:** both compose files, the MySQL container environment, the healthcheck command line
  (`mysqladmin ... -p$MYSQL_ROOT_PASSWORD`), and the development `.env` database URL, which used the root
  user.
- **Why it is considered exposed:** audit H-08/C-09 record root and default credentials in Compose; the
  healthcheck places the password in the container process table; a pre-`.dockerignore` image could
  contain the `.env` URL.
- **Rotation:** run `ALTER USER 'root'@'%' IDENTIFIED BY '<new>';` and the same for `'root'@'localhost'`
  if it exists; update the secret store; recreate the MySQL container and every dependent job so the
  healthcheck uses the new value. Root must never appear in an application URL.
- **Verification:** the old password fails; the MySQL healthcheck is healthy; `eara_app` and `eara_migrate`
  still connect; no application process uses root; `grep` finds no root URL in tracked files.
- **Order / dependencies:** after K-04 and K-05, so only one credential changes at a time; root is last.
- **Owner:** DBA.
- **State:** `pending` — not executed.

### K-04 — MySQL application user password

- **Identifier:** `MYSQL_APP_PASSWORD` for `eara_app`.
- **Where it lives:** the `x-backend-environment` anchor (`SQLALCHEMY_DATABASE_URL`), the MySQL init hook
  (`docker/mysql/init/01-database-users.sh`), and every service that inherits the anchor.
- **Why it is considered exposed:** the development `.env` used a root URL, so the application password
  may never have been strong; a `.env` in an old image exposes it; database dumps carry the grants, not
  the password, but the plaintext URL travels widely.
- **Rotation:** run `ALTER USER 'eara_app'@'%' IDENTIFIED BY '<new>';` update the secret, then restart
  `api`, `api-init`, `api-seed` and `vault-seed`. An `ALTER USER` does not require a volume reset.
- **Verification:** the API health endpoint answers and a read/write request succeeds; `CREATE TABLE` as
  `eara_app` is denied; the API's Alembic revision check reports the head; the old password fails.
- **Order / dependencies:** before K-03; can run in parallel with K-05.
- **Owner:** DBA / Backend Lead.
- **State:** `pending` — not executed.

### K-05 — MySQL migration user password

- **Identifier:** `MYSQL_MIGRATE_PASSWORD` for `eara_migrate`.
- **Where it lives:** both compose files and the `SQLALCHEMY_DATABASE_URL` override on `api-migrate`.
- **Why it is considered exposed:** same vectors as K-04, with a larger blast radius because this user
  holds DDL rights over the schema.
- **Rotation:** run `ALTER USER 'eara_migrate'@'%' IDENTIFIED BY '<new>';` update the secret, then run
  `python -m alembic upgrade head` once through the migration job.
- **Verification:** `SHOW GRANTS` shows privileges only on the application schema; `CREATE TABLE` works as
  `eara_migrate` and is denied as `eara_app`; the API starts after the job; the old password fails.
- **Order / dependencies:** before K-03.
- **Owner:** DBA.
- **State:** `pending` — not executed.

### K-06 — Vault root token

- **Identifier:** the Vault root token, including the legacy development one.
- **Where it lives:** `/vault/data/.init.json` in the development volume, the legacy
  `/vault/data/root-token` file that `entrypoint.sh` deletes on boot, operator copies, and any old shell
  that exported `VAULT_TOKEN`.
- **Why it is considered exposed:** audit H-03 confirmed a shared root token persisted on disk; the
  entrypoint comment records that an older volume kept a root-policy token under the API token id; root
  reads every deploy, compliance, signer and relayer secret.
- **Rotation:** with the operator quorum, mint a new root with `vault operator generate-root`; use it only
  to issue scoped tokens; revoke the old root and every old workload token; delete the legacy file and
  every `.init.json` copy outside the sealed volume. For a development stack, destroy the volume only if
  no `signer_key` is registered on-chain; otherwise rekey and revoke.
- **Verification:** the old root returns `403`; the scoped tokens still read their paths; `docker inspect`
  and `/proc` show no root token; `docker/vault/entrypoint.sh` logs no root value; the policy test passes.
- **Order / dependencies:** first Vault step; then K-07, then issue K-08–K-10, then revoke the old scoped
  tokens.
- **Owner:** Security Lead.
- **State:** `pending` — not executed.

### K-07 — Vault unseal key share(s)

- **Identifier:** the unseal key share(s).
- **Where it lives:** `unseal_keys_b64` in `/vault/data/.init.json` in the development stack; operator-held
  shares in a real deployment.
- **Why it is considered exposed:** the development entrypoint stores the unseal key next to the data and
  documents that this defeats sealing; a copy of the volume or the init file unseals Vault and exposes
  every secret.
- **Rotation:** run `vault operator rekey -init -key-shares=N -key-threshold=M`, distribute the new
  shares, then complete the rekey with the old shares and the new shares. Store shares separately
  (safes or an HSM-backed auto-unseal). Do not re-initialise an existing Vault: it destroys the keys whose
  public halves are already on-chain.
- **Verification:** an old share no longer unseals; a controlled restart unseals with the new shares; all
  KV paths remain readable by their scoped tokens.
- **Order / dependencies:** with K-06, before issuing new scoped tokens.
- **Owner:** Security Lead.
- **State:** `pending` — not executed.

### K-08 — Vault API token

- **Identifier:** the `eara-api` workload token; `VAULT_DEV_TOKEN` is its historical name and `HVAC_TOKEN` is the config-level alias that takes precedence in `vault_client.py`.
- **Where it lives:** `VAULT_DEV_TOKEN` → `VAULT_TOKEN` (or `HVAC_TOKEN`) on the `api` service; in production
  `VAULT_API_TOKEN_FILE`, a mounted file with mode `0400` owned by uid 10001. The development token id is
  fixed in `docker-compose.yml`.
- **Why it is considered exposed:** it is passed as an environment variable (visible in `docker inspect`
  and `/proc`), older setups shared it across backend jobs, and an old volume may have held a root-policy
  token under the same id.
- **Rotation:** revoke the old token id; create a new orphan token under `eara-api` with a bounded TTL
  (`vault token create -policy=eara-api -orphan -ttl=... -id=...` for development, or a new production
  token written to the secret file); update the service; restart the API.
- **Verification:** the API reads `eara/invests/*`, `eara/platform/deploy` and
  `eara/platform/compliance-admin` and uses Transit; `vault kv get secret/unrelated/x`, `vault policy
  list` and `vault token create` are denied; `docker/tests/verify_vault_policies.sh` passes.
- **Order / dependencies:** after K-06/K-07, before removing the old root.
- **Owner:** DevOps.
- **State:** `pending` — not executed.

### K-09 — Vault seed token

- **Identifier:** the `eara-seed` workload token.
- **Where it lives:** `VAULT_SEED_TOKEN` on the `vault-seed` job; the default
  `eara-seed-dev-token` is committed in `docker-compose.yml`.
- **Why it is considered exposed:** the default id is public; the seed policy can read and write every
  `eara/*` path, so a leak can replace signer, relayer or compliance secrets.
- **Rotation:** revoke and reissue under `eara-seed`; update the environment or secret; run
  `python -m docker.seed_vault` once to prove access (it is idempotent and must not regenerate an existing
  key).
- **Verification:** the job reads and writes `eara/*`; Transit, `sys/*`, policy and token administration
  are denied; the run reports existing keys as untouched.
- **Order / dependencies:** with K-08; the seed job is one-shot and can be removed after bootstrap.
- **Owner:** DevOps.
- **State:** `pending` — not executed.

### K-10 — Vault deploy token

- **Identifier:** the `eara-deploy` workload token.
- **Where it lives:** `VAULT_DEPLOY_TOKEN`; the default `eara-deploy-dev-token` is committed in
  `docker-compose.yml`.
- **Why it is considered exposed:** the default id is public; the policy reads and writes invest keys and
  reads the platform deploy key.
- **Rotation:** revoke and reissue; update the split deploy worker. If deployment stays inside the API
  (it currently does), the API uses `eara-api` and no separate `eara-deploy` token is needed; revoke it
  anyway.
- **Verification:** the worker reads `eara/platform/deploy` and `eara/invests/*`; it cannot read
  `eara/platform/compliance-admin` or use Transit, `sys/*`, policy or token administration.
- **Order / dependencies:** with K-08/K-09.
- **Owner:** DevOps.
- **State:** `pending` — not executed.

### K-11 — Platform deploy key

- **Identifier:** the platform deploy key at `eara/platform/deploy`; the legacy environment name is
  `STELLAR_DEPLOY_SECRET_KEY`.
- **Where it lives:** Vault KV, provisioned by `docker/seed_vault.py`; the legacy name still appears in
  documentation but no code path reads it. Its public address is the deploying account in the
  deterministic contract id (`network passphrase` + deployer + `sha256("eara-deploy:" + idempotency key)`).
- **Why it is considered exposed:** it was an environment variable before the Vault move, so it could have
  been in compose, a `.env` or an image; it pays every deployment fee and its address is part of the
  contract-id derivation.
- **Rotation:** generate a new Stellar keypair; store it in Vault; fund the new account with XLM (reserve
  plus fees); confirm no contract lists the old address as an administrator (the constructor writes the
  explicit admin set, so the deployer keeps no authority after deployment); leave
  `STELLAR_DEPLOY_SECRET_KEY` empty or remove it.
- **Verification:** `vault kv get` returns the new secret; a testnet deployment derives a contract id from
  the new address and succeeds; the old address has no XLM and no admin role; `grep` finds no live
  `STELLAR_DEPLOY_SECRET_KEY` reader.
- **Order / dependencies:** before any mainnet contract deployment; independent of governance. New
  deployments will have different contract ids, which is expected.
- **Owner:** Contracts Lead.
- **State:** `pending` — not executed.

### K-12 — Compliant-ID compliance issuer key

- **Identifier:** the platform's trusted-issuer key at `eara/platform/compliance-admin`;
  `STELLAR_COMPLIANCE_ADMIN_SECRET_KEY` is the seed input.
- **Where it lives:** Vault KV, written only by `docker.seed_vault` from the `vault-seed` service
  environment; the public address is a trusted issuer of the Compliant-ID contract (on the earlier single-admin testnet registry it may also be the administrator).
- **Why it is considered exposed:** it was passed as an environment variable and read by a job; it can
  suspend users and add trusted issuers globally, so a leak is a systemic compliance failure. The
  Compliant-ID contract was originally constructed with a single immutable administrator (audit H-17);
  rotation is only possible because task 14.1 added the M-of-N rotation path.
- **Rotation:** generate a new keypair; rotate the on-chain committee **first** with
  `propose_rotation(old, new)` → `approve_rotation_proposal` → `execute_rotation_proposal` (or
  `propose_add_admin` plus `propose_remove_admin`), respecting the 3–5 administrator bound, threshold and
  timelock; then write the new secret to Vault. If add/remove was used, remove the old administrator only
  after the new one is active.
- **Verification:** `get_admins` contains the new address and not the old; the old key cannot
  `set_compliance`; issuer grants are a timelocked M-of-N change driven by
  `stellar_contracts/scripts/set-issuer.sh`, not a single-admin call; a KYC approval through the
  backend writes a record; the rotation event is on-chain; the Vault secret derives the new public
  address. If mainnet starts with a fresh registry, set the new committee at construction and do not
  migrate the testnet administrator.
- **Order / dependencies:** on-chain before Vault; never remove the old administrator before the new one
  is active and Vault is updated. Coordinate with K-16.
- **Owner:** Compliance Lead, with Contracts Lead.
- **State:** `pending` — not executed.

### K-13 — Per-invest mint signer keys

- **Identifier:** `eara/invests/{id}/signer`, one per investment, not per phase.
- **Where it lives:** Vault KV; the public form in `invest.sign_address` and
  `invest.signer_public_key_hex`; the legacy plaintext `invest.sign_secret` column is still read by
  `seed_vault.py` when it exists; the contract stores a single `SignerKey`.
- **Why it is considered exposed:** the legacy column was plaintext in the database, so every dump and
  backup may contain the seed; the key authorises `user_mint` and `user_mint_with_token` for that
  investment.
- **Rotation:** per investment, generate a new Ed25519 keypair; call `propose_signer_rotation(proposer,
  new_signer_hex64)` from the governance console; collect threshold approvals against the on-chain
  digest; wait for the timelock; call `execute_signer_rotation(caller, digest)`; then write the matching
  secret to Vault and confirm the database public fields. Mints fail closed between the on-chain execute
  and the Vault write, so both belong in one maintenance window.
- **Verification:** the `signer_key_rotated` event records old and new signer; a backend-signed quote
  verifies on-chain with the new key; a signature from the old key is rejected;
  `signer_public_key_hex` matches Vault; the legacy column is dropped or confirmed empty and the old dumps are purged. Do not rotate a signer for an investment whose contract was never deployed.
- **Order / dependencies:** per investment; before any mainnet mint; after migrations so the legacy column
  can be confirmed absent.
- **Owner:** Contracts Lead, with Backend Lead for the Vault and database swap.
- **State:** `pending` — not executed.

### K-14 — Per-invest relayer / treasury keys

- **Identifier:** `eara/invests/{id}/relayer`.
- **Where it lives:** Vault KV; the legacy `invest.pooled_wallet_key` column; the relayer's Stellar account,
  which holds the XLM float and the custodial token pool. `seed_vault.py` prints the public address.
- **Why it is considered exposed:** the legacy column and database backups; the account is the treasury
  for custodial mints (`user_mint` credits the caller), so key compromise moves real value.
- **Rotation:** generate a new keypair; fund the new account with XLM (base reserve, subentries and fees);
  write it to Vault; transfer the custodial token balance from the old relayer to the new one; sweep
  residual XLM; confirm `_require_relayer_funds()` passes; reconcile `custodial_position` against the new
  treasury.
- **Verification:** `GET /v1/private/marketplace/promoter_contribution/list/{invest_id}` reports
  `treasury_is_funded=true`; a custodial mint credits the new address; the old account holds no tokens and
  no spendable XLM; the `pooled_wallet_key` column is dropped or confirmed empty. There is no on-chain binding: the caller is
  whoever the backend signs with.
- **Order / dependencies:** fund and migrate before disabling the old key; after K-13 if both change in
  the same window.
- **Owner:** Treasury Ops, with Backend Lead.
- **State:** `pending` — not executed.

### K-15 — token contract administrator keys

- **Identifier:** the 3–10 administrators of each `lunarxy-token` instance.
- **Where it lives:** `stellar keys` profiles on the administrators' machines (`admin1`, `admin2`, …); the
  public addresses in the constructor `admins` argument and in `get_admins`; `deployed/<network>.env`
  records the source profile name.
- **Why it is considered exposed:** development and testnet profiles are named in committed examples and
  shell history; a testnet key promoted to mainnet is compromised by definition. Administrators can
  propose upgrades, signer rotation, pause and sweeps.
- **Rotation:** generate new administrator keys for mainnet. For an existing contract, `propose_add_admin`
  then threshold approvals through `approve_admin_proposal` (the last approval applies the change); repeat
  with `propose_remove_admin`, keeping the set within 3–10 and never dropping below the
  threshold. For mainnet, pass the new set at construction.
- **Verification:** `get_admins` contains no old address; `get_threshold` is unchanged and satisfiable; a
  proposal needs the threshold; the old key's calls fail `require_admin`.
- **Order / dependencies:** add before remove; keep quorum at every step; before mainnet deployment or
  immediately after, never during another active proposal.
- **Owner:** Governance Lead.
- **State:** `pending` — not executed.

### K-16 — Compliant-ID administrator keys

- **Identifier:** the 3–5 administrators of each Compliant-ID instance.
- **Where it lives:** `stellar keys` profiles; constructor `admins`; `get_admins`. The current testnet
  registry address `CC44C6…TAC` is committed in the admin app's `.env` files and in compose. That instance is an earlier version (one administrator, `get_admin`, direct issuer management); the 3–5 member committee described here applies to a registry deployed from the current source.
- **Why it is considered exposed:** same vectors as K-15; this committee can rotate issuers, pause the
  registry, upgrade it and change its own membership.
- **Rotation:** generate new keys; on the live registry use `propose_rotation`/approve/execute or the
  add/remove proposals; keep 3–5 administrators; for mainnet deploy a fresh registry with the new
  committee.
- **Verification:** `get_admins` contains no old address; the threshold is satisfied; a non-administrator
  `propose_*` is rejected; the backend still writes compliance with the key from K-12.
- **Order / dependencies:** before or with K-12; K-12 needs a working committee.
- **Owner:** Compliance Lead.
- **State:** `pending` — not executed.

### K-17 — Deployment source account

- **Identifier:** the `--source` profile used by `deploy.sh` / `deploy-compliant-id.sh`.
- **Where it lives:** the `stellar keys` keyring; `SOURCE=` in `deployed/<network>.env`; documented
  examples (`admin1`, `dev_account`); shell history.
- **Why it is considered exposed:** the profile names are published in committed scripts and docs; a
  reused profile may have been imported from a PEM that sat on disk; a raw seed typed as `--source` is
  visible in the process table.
- **Rotation:** create a new funded profile for mainnet; update `SOURCE` in `deployed/mainnet.env` after
  deployment; delete the old profile (`stellar keys rm`) once its balance is swept; never pass a raw
  `S...` seed.
- **Verification:** the recorded deployer address belongs to the new profile; `stellar keys ls` no longer
  lists the old profile; no `S...` string appears in shell history or CI logs.
- **Order / dependencies:** before K-11 and the mainnet deployment in K-15/K-16.
- **Owner:** Contracts Lead.
- **State:** `pending` — not executed.

### K-18 — PEM / seed files on disk

- **Identifier:** any PEM or raw seed file, including the `private.pem` default.
- **Where it lives:** `scripts/pem-to-strkey.sh` defaults to `stellar_contracts/private.pem`; the root
  `.dockerignore` excludes `**/*.pem`, `**/*.key`, `**/.secrets` and `**/root-token`; no such file is
  tracked today.
- **Why it is considered exposed:** a PEM on an operator machine, a CI workspace or a backup is a raw
  private key; the script's default path makes it easy to leave one in the checkout; a pre-`.dockerignore`
  image could have included it.
- **Rotation:** inventory every host and CI workspace; import a key into `stellar keys` if it is still
  needed; `shred -u` the file; purge backups; if the key was ever used on-chain, rotate the corresponding
  key (K-13, K-15 or K-17).
- **Verification:** `find` for `*.pem`, `*.key` and `.secrets` on build hosts and CI returns nothing;
  `git log --all -- '*.pem'` is empty; the image inspection in `docs/environments.md` prints nothing.
- **Order / dependencies:** before the on-chain rotations, so no copy survives them.
- **Owner:** Security Lead, with each operator.
- **State:** `pending` — not executed.

### K-19 — Vault Transit KYC key

- **Identifier:** `eara-kyc-documents` (AES-256-GCM96).
- **Where it lives:** Vault Transit; `KYC_TRANSIT_KEY_NAME`; wrapped data keys stored next to each KYC
  ciphertext.
- **Why it is considered exposed:** it is **not** exposed — the key never leaves Vault. It is listed
  because it protects regulated documents and belongs in a complete key inventory. Rotate only on
  suspected compromise or at the planned mainnet interval.
- **Rotation:** run `vault write -f transit/keys/eara-kyc-documents/rotate`; old ciphertext still decrypts
  under previous versions. Rewrap or decrypt-and-re-encrypt every document to the latest version, then
  consider raising `min_decryption_version`.
- **Verification:** a sample document decrypts through the signed-URL path; the key shows the new version;
  a rewrap pass reports zero failures; the retention job still runs. Never delete the key: it is data loss.
- **Order / dependencies:** independent of the other keys; perform before the final encrypted backup.
- **Owner:** Backend Lead (KYC).
- **State:** `pending` — not executed.

### K-20 — Legacy hardcoded platform keys

- **Identifier:** `CLUB_MINT_PK`, `CLUB_WITHDRAW_PK`, `CLUB_FOUNDER_MINT_PK`, `SECRET_KEY`.
- **Where it lives:** removed from this repository by the 2026-10-16 remediation
  (see [`security-audit-summary.md`](security-audit-summary.md)); no live reference remains here.
- **Why it is considered exposed:** they were committed or environment-held in the parent platform; the
  audit note says the real rotation lives in the parent `apitoken` commit.
- **Rotation:** confirm with the parent-platform owners whether any value ever controlled a live account;
  if yes, rotate at the source (account or contract owner), not in this repository. If no, record the
  disposition as "dead code, no live asset".
- **Verification:** `grep -R` here returns only the audit note; the parent-platform owner signs the
  disposition; no address derived from those keys holds value.
- **Order / dependencies:** before mainnet; independent of Stellar.
- **Owner:** Platform Security (parent platform).
- **State:** `pending` — not executed.

### K-21 — Test-only Ed25519 fixture seeds

- **Identifier:** the fixed seeds `[0x51; 32]`, `[0x52; 32]`, `[0x53; 32]` and `[0x54; 32]`, plus the keys
  recorded in `test_snapshots/`.
- **Where it lives:** `stellar_contracts/contracts/lunarxy-token/src/test.rs`,
  `src/test_helpers.rs` and the snapshots. They are deterministic since task 13.11.
- **Why it is considered exposed:** they are public constants in the repository. If any one was ever
  registered as a real `SignerKey` or funded, it is compromised by definition.
- **Rotation:** **do not rotate**; they are fixtures. Verify they are absent from every deployed contract
  (`get_signer_key`), from Vault and from funded accounts. If one was ever used outside tests, treat it as
  K-13 and rotate it.
- **Verification:** `get_signer_key` on every mainnet contract is none of the fixture public keys; `grep`
  finds them only under `src/test*` and `test_snapshots`; no fixture address appears in Horizon as funded.
- **Order / dependencies:** audit before mainnet.
- **Owner:** Contracts Lead.
- **State:** `pending` — not executed.

### K-22 — Vault userpass credential

- **Identifier:** `HVAC_USER` / `HVAC_PASSWORD`.
- **Where it lives:** `apitokenStellar/.env` (empty in development) and the process environment;
  `vault/vault_client.py` falls back to userpass only when no token is configured.
- **Why it is considered exposed:** it is a Vault authentication credential carried in the environment;
  if production uses userpass instead of a token file, its password is as sensitive as a token.
- **Rotation:** rotate the Vault user's password (`vault write auth/userpass/users/<name>
  password=<new>`); update the secret store; restart the API; or remove userpass entirely in favour of
  `VAULT_TOKEN_FILE`.
- **Verification:** the old password fails; the API authenticates and reads the same paths; the credential
  does not appear in `docker inspect` in production.
- **Order / dependencies:** after K-06; can run with K-08.
- **Owner:** Security Lead.
- **State:** `pending` — not executed.

## 4. Contracts and configuration to redeploy

A key rotation is only half of the launch: the deployed testnet artefacts predate the ABI changes in this
change and must not be carried to mainnet.

| Item | Why it must be new | Action | Verification |
|---|---|---|---|
| Compliant-ID registry | Task 14.1 added a 3–5 administrator committee, rotation, timelock, certificate issuer/epoch and recovery. The testnet address `CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC` is baked into the admin app and compose. | Deploy a fresh registry on mainnet with the new committee; update `VUE_APP_COMPLIANT_ID_CONTRACT_ADDRESS` in the admin app and `COMPLIANT_ID_CONTRACT_ID`; rebuild both frontends. | The admin app points at the mainnet registry; `is_compliant` reads work; the bundle contains no testnet passphrase or testnet URL. |
| Token instances | Task 3.1/3.2 changed the signed preimage (caller, contract, network, function, amount, total, quote, nonce, expiry) and task 13.x added proposal digests. Testnet instances deployed before the 2026-12-10 release predate it; the demo token in the README runs the current WASM. | Deploy fresh instances per investment after the signer is provisioned; rebuild the backend image so the bundled wasm is current; pair with the current governance console. | `version`, `get_signer_key` and `get_*_proposal_hash` read; a signed mint verifies; the console refuses a pre-digest contract. |
| simple-token | Test-only by task 13.10. | Do not deploy; keep it out of `scripts/production-contracts.txt`. | `require_production_contract simple-token` refuses. |
| Backend image | It bundles the compiled wasm and must contain no `.env`, logs, keys or uploads. | Rebuild with the pinned bases and the current `stellar_contracts`; retag; delete the old tags. | `EARA_IMAGE=... uv run pytest tests/test_image_hygiene.py`; `docker/tests/verify_prod_image.sh`. |
| Governance console | It reproduces the proposal digest layout. | Ship the console from this commit together with the contracts. | `yarn test:governance`; the digest read works against the new contract. |
| Frontend builds | `VUE_APP_*` values are compile-time. | Rebuild with mainnet network values and the new registry. | No `Test SDF Network` or `horizon-testnet` in the bundle. |

Configuration that is not a secret but gates the same launch: `STELLAR_NETWORK=mainnet`,
`ENVIRONMENT=production`, `IS_DEVELOPMENT_ENVIROMENT=false`, no legacy endpoint override that disagrees
with the selector, and no `VAULT_DEV_TOKEN` in a production workload.

## 5. Execution order

1. Freeze deployments and take an inventory of images, tags, database dumps, Vault volumes, operator hosts
   and CI workspaces. Approve this checklist.
2. Generate every new key on a clean host; record the public identities (addresses, public keys, hashes)
   in §6 before any on-chain action.
3. Rotate contract governance while the old keys still have quorum: Compliant-ID committee, compliance
   administrator, token administrators and per-invest signers.
4. Rotate Vault access: root, unseal shares, `eara-api` / `eara-seed` / `eara-deploy`, then the platform
   and per-invest secrets. Rotate `eara-kyc-documents` only if required.
5. Rotate database credentials: application, migration, then root; run the migration job and confirm the
   API revision check.
6. Rotate the JWT secret and the administrator bootstrap credential; redeploy the backend and both
   frontends; deploy the mainnet contracts and pair them with the governance console.
7. Revoke and remove the old material: Vault tokens, contract administrators, signers, relayers, funded
   balances, legacy files, old images, logs and dumps.
8. Run the verification for every item, attach the evidence and obtain the second signature in §6.

Items that must not be reversed: do not re-initialise a Vault that holds on-chain keys (K-07), do not
delete the Transit KYC key (K-19), and do not remove an old administrator or signer before the new one is
active and the backend is writing with it (K-12, K-13).

## 6. Evidence and sign-off

Every row must be filled before mainnet. An empty row means the checklist is not complete for launch.

| ID | Evidence required | Captured by | Date | Reviewer |
|---|---|---|---|---|
| K-01 | Old token `401`; new login/refresh; image/log grep | | | |
| K-02 | Old credential `401`; `users_admins` listing; environment cleaned | | | |
| K-03 | Old root password fails; healthcheck healthy; no root URL | | | |
| K-04 | App connects; DDL denied; revision check | | | |
| K-05 | Migration job succeeds; grants listing | | | |
| K-06 | Old root `403`; scoped tokens work; policy test | | | |
| K-07 | Old share fails; new shares unseal | | | |
| K-08 | API reads and denies; policy test | | | |
| K-09 | Seed access and denials | | | |
| K-10 | Deploy access and denials | | | |
| K-11 | Vault value; testnet deploy; old address unfunded | | | |
| K-12 | `get_admins`; old key denied; KYC write | | | |
| K-13 | `signer_key_rotated`; new signature accepted; old rejected | | | |
| K-14 | Treasury funded; token migration; reconciliation | | | |
| K-15 | `get_admins` / `get_threshold`; old key denied | | | |
| K-16 | `get_admins`; threshold; old key denied | | | |
| K-17 | New profile deploys; old profile removed | | | |
| K-18 | Host and CI `find`; git history; image inspection | | | |
| K-19 | Sample decrypt; key version; rewrap report | | | |
| K-20 | Parent-platform disposition signed | | | |
| K-21 | `get_signer_key` audit; fixture grep | | | |
| K-22 | Old password fails; API reads paths | | | |
| Contracts | New addresses recorded; console/contract pairing test | | | |

## 7. Cleanup after rotation

- Delete old container images and registry tags built before the root `.dockerignore` existed.
- Delete development `.env` copies, `log.txt`, `stellar_contracts/private.pem`, `.secrets` and
  `deployed/*.env` from hosts and CI workspaces that will not operate mainnet.
- Purge database dumps and backups that may contain `invest.sign_secret` or `invest.pooled_wallet_key`.
- Purge Vault `.init.json` copies outside the sealed volume and the legacy `root-token` file.
- Remove shell-history entries that contain seeds, passwords or Vault tokens; clear CI logs that were not
  masked.

## 8. What could not be enumerated from the repository

- The private keys behind the contract administrator addresses. Only the public addresses are on-chain;
  the private halves live on operator machines or in `stellar keys`, and the current holders must be
  collected for K-15/K-16.
- Production Vault root and unseal shares, and any HSM/KMS key that backs auto-unseal. They are
  operator-held and not in the repository (K-06/K-07).
- Object-store credentials. `config.py` exposes only `AWS_ENDPOINT_URL` and `AWS_REGION_NAME`; no static
  access key is in the repo. If the production store uses static keys, rotate them at the provider.
- SMTP credentials. `api/v1/emails/emails.py` contains empty placeholders; no mail credential exists in
  the repository today.
- Registry and CI credentials. The repository has no CI workflows and no registry secret.
- The historical values of K-20 and whether they ever controlled live assets outside this repository.
- PEM files, dumps and images that exist only on operator hosts or in an external registry; they must be
  inventoried on those hosts (K-18).
- The private keys of the accounts that administer the deployed testnet contracts. Their public addresses may be recovered from the
  chain, but the keys are not in the repository and must be treated as development material, not promoted
  to mainnet.

## 9. References

- `openspec/changes/security-hardening/specs/deployment-security/spec.md` — "Production keys are rotated
  before mainnet".
- [`security-audit-summary.md`](security-audit-summary.md) — the internal audit findings behind C-09, H-03, H-04, H-08 and H-19, and the legacy `CLUB_*` removal.
- `docs/environments.md` — environments, required variables, forbidden defaults, secrets that must never
  be environment variables.
- `docs/production-containers.md` — the per-workload Vault tokens and their expected denials.
- `docs/deployment-lifecycle.md` — deployment states, signer provisioning with compare-and-swap, and the
  script secret convention.
- `docs/governance-console.md` — the proposal digest pairing and the contract/console deployment order.
- `docs/stellar-network.md` — the `STELLAR_NETWORK` selector and the testnet/mainnet separation.
