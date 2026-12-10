# Eara Stellar Suite

### Institutional RWA infrastructure on Stellar/Soroban

<p align="center">
  <img src="https://img.shields.io/badge/Built%20on-Stellar-7C3AED?style=flat-square&logo=stellar&logoColor=white" alt="Stellar" />
  <img src="https://img.shields.io/badge/Smart%20Contracts-Soroban-0F172A?style=flat-square" alt="Soroban" />
  <img src="https://img.shields.io/badge/Network-Testnet-F59E0B?style=flat-square" alt="Testnet" />
  <img src="https://img.shields.io/badge/Mainnet-not%20ready-EF4444?style=flat-square" alt="Mainnet: not ready" />
</p>

**Eara Stellar Suite** is the infrastructure [Eara](https://eara.io/) uses to issue, manage and operate
**Real World Assets (RWAs)** on Stellar: a compliance registry, a regulated token with M-of-N
governance, a backend that orchestrates both, and the two web apps operators and investors use.

> **Status.** The local stack and the testnet path are the working targets. Mainnet is **not ready
> by design**: the backend refuses to start on it without an explicit RPC endpoint and registry, and
> nothing here has been through an end-to-end rehearsal against a real network. See
> [Environments](#environments-local-testnet-mainnet).

---

## Start here

| I want to… | Read |
|---|---|
| Run the whole stack on this machine | [Quick start](#quick-start-the-local-stack) |
| Deploy a contract for an investment project | [Deploy a project contract](#deploy-a-project-contract) |
| Run the demo end to end on testnet | [Demo and testnet quick path](#demo-and-testnet-quick-path) |
| Understand the purchase flow | [Buying tokens](#buying-tokens-fiat-and-crypto) · [`docs/purchase-flow.md`](docs/purchase-flow.md) |
| Run everything before handing off | [Tests and builds](#tests-and-builds) |
| Know where a secret lives | [Sessions, secrets and migrations](#sessions-secrets-and-migrations) · [`docs/environments.md`](docs/environments.md) |
| Ship to mainnet | **Not supported yet.** [`docs/stellar-network.md`](docs/stellar-network.md) §5 · [`docs/pre-mainnet-key-rotation.md`](docs/pre-mainnet-key-rotation.md) |

---

## Table of contents

- [What is in this repository](#what-is-in-this-repository)
- [How the pieces fit](#how-the-pieces-fit)
- [Repository layout](#repository-layout)
- [Quick start: the local stack](#quick-start-the-local-stack)
- [Tests and builds](#tests-and-builds)
- [Migrations](#migrations)
- [Deploy a project contract](#deploy-a-project-contract)
- [Demo and testnet quick path](#demo-and-testnet-quick-path)
- [Buying tokens: fiat and crypto](#buying-tokens-fiat-and-crypto)
- [Sessions, secrets and migrations](#sessions-secrets-and-migrations)
- [Environments: local, testnet, mainnet](#environments-local-testnet-mainnet)
- [Security and compliance design](#security-and-compliance-design)
- [Documentation index](#documentation-index)
- [Technical references](#technical-references)
- [Contact](#contact)

---

## What is in this repository

Four independent modules live side by side. There is **no root build, no workspace and no CI**:
every command runs from a module directory, and `make verify` at the root is the only gate that
spans all of them.

| Directory | What it is | Stack |
|---|---|---|
| [`stellar_contracts/`](stellar_contracts/) | Soroban contracts: `compliant-id` (compliance registry), `lunarxy-token` (regulated RWA token), `simple-token` (test-only fixture, excluded from production builds) | Rust, Cargo workspace |
| [`apitokenStellar/`](apitokenStellar/) | FastAPI backend: authentication, KYC, wallet binding, orders and quotes, Soroban integration, per-invest deployment orchestration, Vault | Python 3.10, uv |
| [`superWebAdminStellar/`](superWebAdminStellar/) | Admin panel: projects, mint phases, KYC review, contract deployment, governance console | Vue 3, TypeScript |
| [`superWebStellar/`](superWebStellar/) | Investor app: onboarding, KYC, wallet binding, portfolio, purchases | Vue 3, TypeScript |

The two frontends are forks of the same codebase (~90% identical `src/`). A shared change usually has
to be applied twice, and when it is applied once that must be said explicitly.

The contracts are governed, not administered:

- `compliant-id` stores a verification **outcome** per wallet (status, level, expiry, issuer, country)
  and nothing personal. Trusted issuers are added and removed by an M-of-N proposal with a 72 h
  timelock. There is no single-administrator write.
- `lunarxy-token` checks that registry before every movement (`transfer`, `transfer_from`, `burn`,
  `user_mint`, `user_mint_with_token`), supports freeze, seizure, allowances and signed mints
  (Ed25519 over a versioned preimage), and governs itself with the same M-of-N machinery.
- Both contract families pair with the governance console by **digest layout**, so contract and
  console are released together. See [`docs/governance-console.md`](docs/governance-console.md).

---

## How the pieces fit

```
Browser (admin / investor SPA)
        │  JWT access token in memory + refresh cookie (CSRF on refresh/logout)
        ▼
FastAPI backend  ── Vault (per-invest signer + relayer, platform keys, KYC Transit key)
        │      └── MySQL (orders, KYC, wallet binding, deployment state)   ── Redis (throttling)
        │  Soroban RPC / Horizon
        ▼
Stellar testnet
  ├── compliant-id   ← KYC approvals write certificates
  └── lunarxy-token  ← per invest, deployed by the backend, governed by its admin committee
```

The backend is the only component that signs anything, and it never signs with a key from the
environment or the database: keys are read from Vault at the moment of use and fail closed when Vault
is unreachable.

---

## Repository layout

```
Eara-Stellar-Suite/
├── stellar_contracts/            # Rust workspace (nightly pinned in rust-toolchain.toml)
│   ├── contracts/
│   │   ├── compliant-id/         # registry: admins, issuers, governance, upgrade
│   │   ├── lunarxy-token/        # RWA token: compliance, freeze, seizure, signer, payment
│   │   └── simple-token/
│   ├── scripts/                  # deploy.sh, deploy-compliant-id.sh, set-signer-key.sh,
│   │                             # set-issuer.sh, mint.sh, upgrade-lunarxy-token.sh
│   └── docs/TEST_COVERAGE.md
├── apitokenStellar/              # FastAPI backend, Alembic migrations, pytest suite
│   ├── api/v1/{endpoints,services,models}
│   ├── blockchain/stellar/       # Horizon + Soroban clients, deploy, preimage, SAC resolution
│   ├── process/                  # one-shot jobs: reconcile, fund_treasury, provision_relayers …
│   ├── docker/                   # seed_admin, seed_demo, seed_vault, mysql init hooks
│   └── tests/
├── superWebAdminStellar/         # admin SPA (built under /earastellaradmin/ in dev)
├── superWebStellar/              # investor SPA (built under /earastellarapp/ in dev)
├── docker/                       # backend/frontend images, Vault entrypoint and policies, nginx
├── scripts/                      # root-level ops wrappers: fund-treasury.sh, verify-log-encryption.sh
├── docs/                         # the runbooks linked throughout this page
├── docker-compose.yml            # development stack
├── docker-compose.prod.yml       # production stack (backend only, hardened)
├── Makefile                      # make verify
└── AGENTS.md                     # module-by-module engineering notes
```

`AGENTS.md` is the densest reference in the repository: conventions, invariants and the reasons behind
them. Read the section for the module you are touching before changing it.

---

## Quick start: the local stack

Runs MySQL, the API, Vault and both frontends. It is a development convenience, not a deployment path.

### Prerequisites

| Tool | Needed for | Check |
|---|---|---|
| Docker Engine + Compose v2 | the whole stack | `docker compose version` |
| Node 18–22 | a **fresh** `node_modules` for either frontend (Vue CLI rejects Node 23+) | `node -v` |
| `uv` | backend, migrations, jobs | `uv --version` |
| Rust + pinned toolchain | `cargo test`, contract builds | `cd stellar_contracts && cargo --version` |
| `stellar` CLI | contract reads, deploy and governance scripts | `stellar --version` |

### 1. Provide the environment file

Compose interpolates **seven mandatory values** and accepts no defaults. Keep them in a file outside
the repository, mode `600`:

```bash
export ENVF=/home/ivan/.config/eara/testnet.env     # or your own path
stat -c '%a %U:%G %n' "$ENVF"                        # expect 600 you:you
```

| Variable | Consumed by |
|---|---|
| `MYSQL_ROOT_PASSWORD` | MySQL container and the one-time user provisioning only |
| `MYSQL_APP_PASSWORD` | DML-only application user (`eara_app`) |
| `MYSQL_MIGRATE_PASSWORD` | DDL-only migration user (`eara_migrate`) |
| `JWT_SECRET_KEY` | session tokens; `openssl rand -hex 32` |
| `VAULT_DEV_TOKEN` | the API's scoped Vault token id |
| `ADMIN_USER` | one-time back-office bootstrap |
| `ADMIN_PASSWORD` | one-time back-office bootstrap (12+ characters) |

**Do not create a `.env` at the repository root.** Compose would read it silently; the explicit
`--env-file` is what keeps the stack reproducible and the secrets out of the checkout. The complete
list — optional variables, production-only requirements and forbidden defaults — is in
[`docs/environments.md`](docs/environments.md).

Validate the model before starting anything:

```bash
docker compose --env-file "$ENVF" config --quiet && echo "compose model OK"
```

### 2. Start it

```bash
docker compose --env-file "$ENVF" up -d --build    # first run, or after a dependency/Dockerfile change
docker compose --env-file "$ENVF" up -d            # later runs
```

`up` does **not** rebuild. After editing `apitokenStellar/pyproject.toml`, `uv.lock`, a
`package.json`/`yarn.lock` or a Dockerfile, run it again with `--build`.

Startup is ordered and completes unattended:

```
mysql (healthy)
  └─ api-migrate   alembic upgrade head, as the DDL user
       └─ api-init  first back-office admin (there is no admin registration endpoint)
            └─ api-seed   demo invests, including the governance demos
                 └─ vault-seed   per-invest signer + relayer keys, platform keys
                      └─ api      re-checks the schema revision at import
                           └─ admin, investor
```

If `api-migrate` exits non-zero the API refuses to start on purpose: it never serves a stale schema.

The first build compiles the LunarXY wasm inside the backend image, so it takes 15–25 minutes.
Later boots take 1–3 minutes.

### 3. Check it

```bash
docker compose --env-file "$ENVF" ps
```

Expected: `Up (healthy)` for `mysql`, `api` and `vault`; plain `Up` for `admin` and `investor`;
`Exited (0)` for the four one-shot jobs (`api-migrate`, `api-init`, `api-seed`, `vault-seed`).

| Service | Address | Notes |
|---|---|---|
| API | `http://127.0.0.1:8123` | `/docs` is served but **intentionally empty** (`include_in_schema=False`) |
| Admin app | `http://127.0.0.1:8081/earastellaradmin/` | log in with `ADMIN_USER` / `ADMIN_PASSWORD` |
| Investor app | `http://127.0.0.1:8082/earastellarapp/` | |
| MySQL | `127.0.0.1:3307` | the app user has no DDL rights |
| Vault | `127.0.0.1:8200` | server mode, file storage, loopback only |

**Browse both apps at `127.0.0.1`, not `localhost`.** `VUE_APP_BASEURL` is `http://127.0.0.1:8123/`,
compiled into the apps at build time; mixing hostnames makes cookie and CORS behaviour look broken
when it is not. To open the stack from another machine,
`VUE_APP_BASEURL=http://<your-lan-ip>:8123/ docker compose --env-file "$ENVF" up -d --force-recreate admin investor`.

### Reset

```bash
docker compose --env-file "$ENVF" down        # stop, keep data
docker compose --env-file "$ENVF" down -v     # also drop mysql-data, vault-data, node_modules volumes
```

`-v` deletes the Vault data too. If a contract on testnet already has a signer registered, the
regenerated key no longer matches it and signed mints stop verifying. On a disposable local setup
that is fine; otherwise drop only MySQL (`docker volume rm eara-stellar-suite_mysql-data`). The full
rationale is in [`apitokenStellar/README.md`](apitokenStellar/README.md).

### Without Docker

```bash
cd apitokenStellar
cp .env.example .env          # SQLALCHEMY_DATABASE_URL + JWT_SECRET_KEY are required at import
uv sync
uv run alembic upgrade head   # must run as the DDL user, or with DDL grants
uv run uvicorn main:app --reload
```

Use `uv run uvicorn`; `python app.py` is stale advice from an older README.

---

## Tests and builds

One entry point for the whole repository:

```bash
make verify        # contracts + backend + both frontends (lint --no-fix, then unit tests)
```

Or per module:

| What | Command | Expected |
|---|---|---|
| Contracts | `cd stellar_contracts && cargo test` | 290 tests (72 compliant-id, 207 lunarxy-token, 11 simple-token) |
| One contract / one test | `cargo test -p lunarxy-token test_mint` | |
| Backend | `cd apitokenStellar && uv run pytest` | the suite in `apitokenStellar/tests/` (SQLite fixtures; a few MySQL cases are opt-in) |
| Backend, one file | `uv run pytest tests/test_deployment.py -q` | |
| Frontend lint/tests | `cd superWebAdminStellar && yarn lint --no-fix && yarn test` | same in `superWebStellar` |
| Frontend bundle | `yarn build` | output under `dist/` |

`make verify` installs a frontend's `node_modules` only when it is missing, and it refuses to install
under Node 23+ instead of producing a broken tree. `uv run pytest` also replays the migration chain
against a throwaway SQLite file.

There is no CI. `make verify` is the reproducible gate; run it before handing off.

---

## Migrations

The schema is owned by Alembic; the application never creates or alters tables. At import,
`main.py` compares the database's `alembic_version` with the packaged head and refuses to start on a
mismatch.

```bash
cd apitokenStellar
uv run alembic heads      # head packaged in this checkout
uv run alembic current    # revision recorded in the database
uv run alembic upgrade head
```

Two MySQL users make the boundary real:

| User | Rights | Used by |
|---|---|---|
| `eara_app` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` | `api`, `api-init`, `api-seed`, `vault-seed` |
| `eara_migrate` | `ALL` (DDL + DML) | `api-migrate` only |

Against a database whose URL uses `eara_app`, `alembic upgrade head` fails with
`CREATE command denied`. That is the expected result.

`api-migrate`, `api-init` and `api-seed` have **no bind mount**: they run the code baked into their
image. A new revision file is invisible to them until you rebuild:

```bash
docker compose build api-migrate && docker compose up -d
```

MySQL-specific revision rules (mandatory `existing_type`, no `drop_index` over a foreign key) and the
documented `alembic check` comment-only diff live in
[`apitokenStellar/README.md`](apitokenStellar/README.md).

---

## Deploy a project contract

Deployment is an **admin UI action**, not a shell script: the backend uploads the wasm, creates the
instance, derives everything that must not be client-controlled, and records the evidence. There is no
`mark_deploy` step and no deployment script for a per-invest contract.

### The four constructor values you do not type

`lunarxy-token` takes eight constructor arguments. The operator supplies four; the backend derives the
other four immediately before signing and ignores any attempt to send them:

| Argument | Source |
|---|---|
| `admins` | operator: 3–10 distinct `G...` addresses |
| `threshold` | operator: 1 … admin count |
| `name`, `symbol` | operator: pre-filled from `invest.name` / `invest.token_abbreviation` |
| `network_id` | derived: SHA-256 of the network passphrase for the selected `STELLAR_NETWORK` |
| `compliance_registry` | derived: `COMPLIANT_ID_CONTRACT_ID` for the active network; refuses a missing, malformed or wrong-network value |
| `signer_key` | derived: the invest's Vault signer (created with compare-and-swap, never rotated) |
| `payment_tokens` | derived: native XLM SAC (resolved from the passphrase, never hardcoded) + the invest's configured payment token |

Because the signer key and the registry arrive **in the constructor**, they are live the moment the
contract exists: no proposal, no timelock, no separate "register signer" call. Do not register the
signer by hand afterwards.

### From the admin UI

1. **Create the project** — *Invest projects → New* (`/InvestProjectsFormNew/<category_name>`). The API
   makes creation superadmin-only: a new invest has no scope yet, so only a global administrator can
   create the tenant that a scope grant would point at.
2. **Configure a mint phase** — at least one phase with price and quota, plus the invest's payment
   token. Orders are refused until the invest is deployed, has a phase and has a configured payment
   token.
3. **Deploy the contract** — the project card's *Deploy contract* opens
   `/InvestProjects/<category_name>/<invest_id>/deploy`. Supply the 3–10 admin addresses and the
   threshold. No table holds contract admin wallets, so this is the only place they are entered.
4. **Expected response** — `contract_address`, `signer_public_key`, `signer_public_key_hex`
   (64 hex characters), `wasm_hash`, `deploy_state: 2`.

The same call over HTTP (an authenticated administrator with scope on the invest):

```bash
curl -sS -X POST "$API/v1/private/invest/phases_mint/deploy_contract/$INVEST_ID" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Idempotency-Key: deploy-invest-$INVEST_ID-1" \
  -F 'admins=["GADMIN1...","GADMIN2...","GADMIN3..."]' -F threshold=2 \
  -F 'name=Demo Asset' -F symbol=DMO
```

### What the states mean

| `deploy_state` | Meaning |
|---|---|
| `0` | never attempted (or predates the orchestrator) |
| `1` | legacy "marked", unreachable from the UI; not claimable |
| `2` | deployed: contract address and wasm hash recorded |
| `3` | deploying: a claim is held |
| `4` | failed: `deploy_failed_reason` explains why; retryable only without a contract address |

A repeated request with the same idempotency key replays the recorded result (`200`). A different key
against a deployed invest is `409`. A second concurrent attempt is `409` while the claim is held. A
`503` means Vault or the RPC, never a silent retry.

### Verify

```bash
# From the API
curl -sS "$API/v1/private/invest/by_id/$INVEST_ID" -H "Authorization: Bearer $ADMIN_TOKEN"
# deploy_state must be 2 and contract_address filled

# From the backend, against the chain
cd apitokenStellar && uv run python -m process.reconcile_deployments
# reports: deployed | reconciled | in_progress | interrupted | mismatch | unavailable
```

The reconcile job never deploys and never writes a contract id. `interrupted` (a stale claim) and
`mismatch` (contract missing or wasm hash differs) both exit `2`.

Recovery, the 15-minute claim timeout and every failure branch: [`docs/deployment-lifecycle.md`](docs/deployment-lifecycle.md) §8.

### Rotating the signer (only if compromised)

Rotation is a governed change, not a deployment step: `propose_signer_rotation` →
`approve_signer_rotation` → `execute_signer_rotation`, digest read back from
`get_signer_rotation_hash`, M-of-N threshold plus 72 h timelock, driven by
`stellar_contracts/scripts/set-signer-key.sh` or the console's *Multi-sig* panel.

Never write a new value over an existing `secret/data/eara/invests/{id}/signer`: the contract still
verifies against the key it was constructed with.

### Deploying a standalone token with the CLI

Outside the backend (a demo, a rehearsal), the contract script needs **all** constructor values. The
old example that omitted the registry and the signer key no longer runs:

```bash
cd stellar_contracts

# 1. The registry must exist first; deploy it with 3–5 admins.
./scripts/deploy-compliant-id.sh deploy --network testnet --source admin1 \
  --admin-keys "admin1,admin2,admin3" --threshold 2

# 2. Deploy the token with the registry address and a signer public key (64 hex chars).
./scripts/deploy.sh deploy \
  --network testnet --source admin1 \
  --admins "$(stellar keys address admin1),$(stellar keys address admin2),$(stellar keys address admin3)" \
  --threshold 2 --name "LUNARXY" --symbol "LUNARXY" \
  --compliance-registry C... \
  --signer-key <64-hex-ed25519-public-key> \
  --payment-tokens C...
```

`--admins` and `--admin-keys` are mutually exclusive; `--network-id` is derived from the passphrase
unless you pass it (required only for `local`); `--payment-tokens` may be omitted for a fiat-only token
(an empty allowlist is accepted). The script refuses fewer than 3 or more than 10 admins, a threshold
above the admin count, and a malformed signer key before it spends a fee, then writes
`stellar_contracts/deployed/<network>.env` (gitignored). It echoes the contract id on stdout for
scripting. Mainnet asks for a typed confirmation.

---

## Demo and testnet quick path

The formal rehearsal — prerequisites, step-by-step commands, evidence to capture and acceptance
criteria, including its current blocker — is [`docs/testnet-rehearsal.md`](docs/testnet-rehearsal.md).
This is the short version.

Prerequisite: the stack from [Quick start](#quick-start-the-local-stack) is up, and you are logged in
to the admin app as a superadmin.

### 1. Deploy an invest

Pick a project that is not deployed. The seed ships three fixtures: `demo-governance-live` (contract
already on chain, but from an older ABI), `demo-governance-not-deployed` (deployment target) and
`demo-governance-unknown-contract` (an address that resolves to nothing). Deploy the second one from
the UI as described above, threshold `2`. Expect `deploy_state: 2` and a 64-hex signer key.

### 2. Fund the treasury

The treasury **is** the invest relayer: `user_mint` credits its caller, so both the operator-driven
mint and every payment land there. It must hold XLM to pay fees.

```bash
# From the repository root. The stack must be running.
scripts/fund-treasury.sh <invest_id> --dry-run   # resolve the address and report; touches nothing
scripts/fund-treasury.sh <invest_id>             # create a missing account with Friendbot, then verify
```

- **Testnet only.** The backend refuses when `STELLAR_NETWORK` is not `testnet`, and Friendbot exists
  only there.
- An account that already exists is **never** fauceted. If it exists with spendable XLM below the
  threshold the command stops with exit `3` and asks for a manual funding decision.
- Exit codes: `0` funded / nothing to do, `1` Vault or Horizon failure, `2` refused (wrong network or
  bad usage), `3` exists but underfunded.
- The key is never printed, rotated or created by this command.

The promoter-contribution listing returns `treasury_spendable_xlm` and `treasury_is_funded` per invest,
and an unfunded treasury is a `409` naming the account — never a silent failure.

### 3. Buy — fiat path

1. The investor creates the order (`POST /v1/private/marketplace/buy_tokens`) and uploads the payment
   proof; the order stays `pending_payment` until an administrator approves it.
2. Admin approves: the backend signs `user_mint` with the relayer and records `payment_receipt` +
   `custodial_position`. An unfunded treasury stops here with a `409` that names the account.
3. Delivery to the investor is a separate `transfer` from the treasury to the wallet bound **at
   delivery time**, idempotent per `Idempotency-Key`.

### 4. Buy — crypto path

1. Deploy → phase with price → payment token → investor KYC approved on chain → wallet bound.
2. `GET /v1/private/tokens/mint_signature_token_stellar/{invest_id}?address=<wallet>&amount=<n>`
   returns `order_id`, `quote_id`, `nonce`, `expires_at` (**900 s**), `signature`, `contract`,
   `treasury`, `payment_token`, `network_id`.
3. The app re-reads the order and compares every signed field before the wallet signs. A mismatch
   aborts the flow.
4. The wallet submits `user_mint_with_token(...)` itself; the contract pays the caller into the
   treasury named in the signed bytes.
5. `POST /v1/private/marketplace/buy_tokens/{order_id}/confirm {"tx_hash": "..."}` → `202`, then poll
   `GET /v1/private/marketplace/buy_tokens/{order_id}` until `confirmed` or `failed`. Polls create no
   work.

A quote is single use and consumed in the signing transaction, so a replay cannot authorize a second
mint. `check_transaction` is gone (`410 Gone`): confirm and poll instead.

---

## Buying tokens: fiat and crypto

One `invest_order` table, two models, one receipt verifier. Neither uses the administrator-only
`mint`: issuance is always authorized by an Ed25519 signature over the v2 preimage, and the function
tag is part of the signed bytes, so a fiat authorization cannot be replayed as a crypto payment.

| | Fiat custodial | Crypto self-service |
|---|---|---|
| Who pays | off-chain, proven by an uploaded receipt | the investor's bound wallet |
| Who submits the mint | the invest relayer (backend) | the investor's wallet |
| Entry point | `user_mint` (tag 1) | `user_mint_with_token` (tag 2) |
| Custodial position | yes: `custodial_position` | no |

Prerequisites on the investor side: KYC approved on chain (the platform issuer writes the certificate)
and a bound wallet. Binding is proven by signing a `eara-stellar|…` challenge (SEP-53 message signing
or raw Ed25519), 5-minute TTL, single use; support never edits a wallet.

Full states, endpoints, error codes and the reconciliation job:
[`docs/purchase-flow.md`](docs/purchase-flow.md) · [`docs/wallet-binding.md`](docs/wallet-binding.md).

---

## Sessions, secrets and migrations

| Concern | Behaviour | Reference |
|---|---|---|
| Access token | in memory only, 10 min default | [`docs/session-lifecycle.md`](docs/session-lifecycle.md) |
| Refresh | `eara_refresh` HttpOnly cookie, rotated server-side, reuse revokes the family | same |
| CSRF | `eara_csrf` cookie + `X-CSRF-Token` on refresh and logout | same |
| CORS | `CORS_ALLOWED_ORIGINS`: exact list, no wildcard; empty outside development means no cross-origin | [`apitokenStellar/README.md`](apitokenStellar/README.md) |
| Signing keys | Vault only. Deploy, compliance-admin, per-invest signer and relayer. Missing secret = `409`, unreachable Vault = `503` | [`docs/environments.md`](docs/environments.md) |
| Schema | Alembic owns it; the API refuses a stale revision | [Migrations](#migrations) |
| Throttling | per account and per IP, `429` + `Retry-After`; Redis in production, fail closed | [`docs/rate-limits.md`](docs/rate-limits.md) |
| KYC documents | envelope-encrypted with a Vault Transit key, signed URLs, audited reads | [`docs/kyc-protection.md`](docs/kyc-protection.md) |

Roles are re-read from the database on every request. `ROLE_SUPERADMIN` is global;
`ROLE_PROJECT_ADMIN` is limited to the invests in `admin_invest_scope`, and an out-of-scope resource
answers `404`, never `403`, so a response cannot confirm that it exists. There is no API to grant a
scope: it is SQL, with a runbook in [`docs/access-control.md`](docs/access-control.md).

---

## Environments: local, testnet, mainnet

| | Development | Testnet | Mainnet |
|---|---|---|---|
| `ENVIRONMENT` | `development` (default) | `test` or `production` | `production` |
| Network | `STELLAR_NETWORK=testnet` (default) | `testnet` | `mainnet` |
| RPC / registry | defaults from the selector table | defaults from the selector table | **both required, no defaults** |
| Throttling | in-process counters allowed | Redis if more than one worker | Redis required |
| Status | works, this page | target environment; end-to-end rehearsal pending (D-07) | **not ready** |

Mainnet is deliberately fail-closed. `STELLAR_RPC_URL` and `COMPLIANT_ID_CONTRACT_ID` have no
defaults because SDF publishes no mainnet Soroban RPC and a community endpoint is not an acceptable
silent default for real money; a mainnet process without either, or carrying the testnet values, does
not start. On `testnet`/`futurenet` the legacy endpoint variables are still accepted but must match
the selector — a mismatch fails at import.

Before anything points at mainnet: complete
[`docs/pre-mainnet-key-rotation.md`](docs/pre-mainnet-key-rotation.md), deploy a mainnet Compliant-ID
registry with its own committee and register the platform issuer through the timelocked flow, and
rebuild both frontends (they carry their own build-time passphrase and registry address). Details and
the provider criteria: [`docs/stellar-network.md`](docs/stellar-network.md) §5.

---

## Security and compliance design

**Privacy by design.** The registry stores a verification *outcome* — status, level, expiry, issuer,
country, timestamp — never names, documents or personal data. KYC evidence stays off chain, encrypted
at rest, reachable only through short-lived signed URLs.

**Authorization is enforced, not assumed.** The token consults the registry before every balance or
supply mutation and fails closed when the registry is missing, paused or unreachable. The platform
cannot grant itself issuer authority: issuer changes are M-of-N proposals with a 72 h timelock, and
KYC approval against a registry where the platform issuer is not trusted is a `409` that names the
governance step.

**No single key is enough.**

| Authority | Where it lives | How it is exercised |
|---|---|---|
| Contract admin committee (3–10 on the token, 3–5 on the registry) | `G...` addresses at construction | M-of-N proposals: pause/unpause, upgrade, admin set, threshold, registry, signer rotation, recovery |
| Platform deploy key | Vault `eara/platform/deploy` | pays fees only; `__constructor` gives it no authority over the contract |
| Compliance admin key | Vault `eara/platform/compliance-admin` | separate on purpose; as trusted issuer it writes, suspends and revokes certificates on the **global** registry |
| Per-invest signer | Vault `eara/invests/{id}/signer` | signs mint preimages; verified on chain |
| Per-invest relayer (treasury) | Vault `eara/invests/{id}/relayer` | pays mint fees, receives custodial positions |

Merging the deploy and compliance keys would mean one leak hands over compliance authority for every
user; the split is intentional.

**Every claim above has a test or a recorded manual check.** [`docs/security-test-matrix.md`](docs/security-test-matrix.md)
maps each scenario, and [`docs/security-traceability.md`](docs/security-traceability.md) maps each
decision to its evidence, including the deviations that remain open (D-07 rehearsal, D-08 mainnet).
Deviations are recorded, not hidden: read that file before quoting a green suite as proof.

---

## Documentation index

| Document | Covers |
|---|---|
| [`AGENTS.md`](AGENTS.md) | Per-module engineering conventions, invariants and commands |
| [`docs/environments.md`](docs/environments.md) | Environment profiles, required/optional variables, forbidden defaults, image hygiene |
| [`docs/stellar-network.md`](docs/stellar-network.md) | The single `STELLAR_NETWORK` selector, derivations, mainnet caveat |
| [`docs/deployment-lifecycle.md`](docs/deployment-lifecycle.md) | Deployment states, idempotency, Vault signer, reconciliation, recovery runbook |
| [`docs/governance-console.md`](docs/governance-console.md) | Digest layout, console/contract pairing, timelocks and expiry |
| [`docs/compliance-model.md`](docs/compliance-model.md) | Registry governance, certificates, issuer and epoch semantics, fail-closed enforcement |
| [`docs/purchase-flow.md`](docs/purchase-flow.md) | Order states, endpoints, quotes, custodial reconciliation, delivery recovery |
| [`docs/wallet-binding.md`](docs/wallet-binding.md) | Challenge/response binding and rebinding, KYC reset, support runbook |
| [`docs/session-lifecycle.md`](docs/session-lifecycle.md) | Cookies, rotation, reuse detection, CSRF, frontend restore behaviour |
| [`docs/access-control.md`](docs/access-control.md) | Roles, `admin_invest_scope`, endpoint matrix, grant/revoke runbook |
| [`docs/rate-limits.md`](docs/rate-limits.md) | Exact limits, backoff, uniform responses, reset-token lifecycle |
| [`docs/kyc-protection.md`](docs/kyc-protection.md) | Envelope encryption, signed URLs, audit events, retention and backups |
| [`docs/uploads.md`](docs/uploads.md) · [`docs/content-sanitization.md`](docs/content-sanitization.md) | Upload limits, antivirus, HTML allowlist, CSP |
| [`docs/data-handling.md`](docs/data-handling.md) | The consolidated data-handling rules and their retention gaps |
| [`docs/production-containers.md`](docs/production-containers.md) | Production image and compose constraints, writable paths, tokens per workload |
| [`docs/log-retention.md`](docs/log-retention.md) | Log rotation, access, at-rest encryption gate |
| [`docs/testnet-rehearsal.md`](docs/testnet-rehearsal.md) | The formal rehearsal: steps, evidence, acceptance criteria, current blocker |
| [`docs/security-test-matrix.md`](docs/security-test-matrix.md) · [`docs/security-traceability.md`](docs/security-traceability.md) | Scenario-to-test mapping and the decision appendix |
| [`docs/pre-mainnet-key-rotation.md`](docs/pre-mainnet-key-rotation.md) | Every credential and how to rotate it, with verification — still unexecuted |
| [`apitokenStellar/README.md`](apitokenStellar/README.md) | Backend setup, MySQL migration rules, session transport, module-specific notes |
| [`stellar_contracts/AGENTS.md`](stellar_contracts/AGENTS.md) | Contract code style, storage and TTL patterns, events, per-contract commands |
| [`stellar_contracts/docs/TEST_COVERAGE.md`](stellar_contracts/docs/TEST_COVERAGE.md) | What the contract test suite protects |

---

## Technical references

- [Stellar Documentation](https://developers.stellar.org/)
- [Soroban Smart Contract Docs](https://soroban.stellar.org/)
- [SEP-53: Signing and Verifying Messages](https://github.com/stellar/stellar-protocol/blob/master/ecosystem/sep-0053.md)
- [Stellar Expert — Testnet Explorer](https://testnet.stellar.expert/)

**Standards status.** Wallet ownership is proven with SEP-53 message signing (or raw Ed25519). SEP-10
web authentication and SEP-7 signing URIs are **not** implemented: sessions are JWT with a rotating
refresh cookie, and governance signing happens in the admin console rather than through wallet
deep-links. The suite does not depend on SEP-5.

---

## Contact

**Eara** builds regulated tokenization infrastructure for institutional use cases. If you are a
financial institution, fund manager or crypto-native enterprise exploring RWA tokenization:

- **Website:** [earaglobal.com](https://earaglobal.com/)
- **Email:** [team@earaglobal.com](mailto:team@earaglobal.com)
- **LinkedIn:** [Eara Tokenization](http://linkedin.com/company/earaglobal/)

The modules are available for licensing individually; you do not need to adopt the full stack.

---

_Eara Stellar Suite is funded by a grant from the [Stellar Development Foundation](https://stellar.org/foundation)._
