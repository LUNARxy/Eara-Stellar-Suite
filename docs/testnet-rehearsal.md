# Testnet end-to-end rehearsal (OpenSpec task 15.3)

> **Status: BLOCKED — not executed.** This document specifies the rehearsal, the evidence it
> must produce, and exactly what is missing before it can run. No deployment, transaction,
> purchase, KYC approval or governance action was performed while writing it. Task 15.3 stays
> unchecked.
>
> **Update, 2026-12-11.** The token constructor now takes the compliance registry, the signer
> key and the payment-token allowlist, so steps 3b and 4 below are performed by the deployment
> itself and are verified with reads, not executed as proposals. The proposal paths remain
> documented for changing those values later and for a contract upgraded from a revision without
> the eight-argument constructor. A recorded demonstration exercised the project creation, the
> sale phase, the deployment and a crypto purchase on testnet (steps 2, 3 and 8); the governance
> steps, the fiat purchase and every negative check are still unexecuted.

This is the operational script for the last P3 item of the `security-hardening` change:
prove on a real network that the hardened flows still work end to end. Every path, command and
variable below was checked against the code in this repository; where the code and an older
document disagree, the code wins and this document follows the code.

- Scope owner: whoever operates the testnet environment.
- Source of truth for the flows: [`docs/purchase-flow.md`](purchase-flow.md),
  [`docs/deployment-lifecycle.md`](deployment-lifecycle.md),
  [`docs/wallet-binding.md`](wallet-binding.md), [`docs/session-lifecycle.md`](session-lifecycle.md).
- Compliance specification: [`docs/compliance-model.md`](compliance-model.md) — who may attest,
  the certificate, epoch invalidation, the registry entry points and the fail-closed enforcement.

---

## 1. Objective

Run one invest through the entire production path on Stellar **testnet** and verify that each
step reaches the state the design requires, with independent evidence (a transaction hash, a
receipt, a database row and an on-chain read), not just an HTTP `200`.

The rehearsal must cover, in order:

| # | Step | What "designed state" means |
|---|---|---|
| 1 | Deploy the Compliant-ID registry (or confirm the shared testnet registry) | Registry answers `is_compliant` for a known wallet and is the address the API uses |
| 2 | Create the invest and its first mint phase | `invest.deploy_state = 0` before deploy; a phase exists with valid dates |
| 3 | Deploy the per-invest LunarXY contract | `invest.deploy_state = 2`, `contract_address` and `signer_public_key_hex` recorded, Vault holds the signer |
| 3b | Configure the token | `get_compliance_registry()` returns the registry; `get_payment_tokens()` contains the native SAC |
| 4 | Register the signing key on the contract | On-chain `get_signer_key()` equals the API's `signer_public_key_hex` |
| 5 | Bind the investor's wallet | `wallet_binding` row plus `users.wallet_address`; signature verified |
| 6 | Approve KYC | `users.kyc_valid = 1` **and** an on-chain `Verified` compliance record for that wallet and country |
| 7 | Buy fiat | Order `pending_payment → approved → confirmed`, `payment_receipt.status = paid`, `custodial_position` created, tokens credited to the relayer/treasury |
| 8 | Buy crypto | Quote signed, wallet submits `user_mint_with_token`, order `submitted → confirmed`, token credited to the investor wallet |
| 9 | Run a governance proposal | A pause plus a threshold-approved unpause proposal; digest verified by the contract |
| 10 | Reconcile | `reconcile_custody` reports `ok`; deployment reconciliation finds no drift |

### What this rehearsal is not

It is **not** a mainnet readiness proof. See §6 for the explicit list of things it does not
demonstrate.

---

## 2. Prerequisites

### 2.1 Network

- `STELLAR_NETWORK=testnet` is the only network input. Horizon, Soroban RPC, passphrase, the
  native XLM Stellar Asset Contract (SAC) and the Compliant-ID registry are all derived from it
  (`apitokenStellar/config.py`, table `STELLAR_NETWORKS`). Do **not** set the individual
  endpoints.
- Testnet values (from `docs/stellar-network.md`):

  | Value | Testnet |
  |---|---|
  | Horizon | `https://horizon-testnet.stellar.org` |
  | Soroban RPC | `https://soroban-testnet.stellar.org` |
  | Passphrase | `Test SDF Network ; September 2015` |
  | Compliant-ID registry | `CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC` |

- **Registry constraint (verified in `config.py`):** on `testnet` the API always resolves
  `COMPLIANT_ID_CONTRACT_ID` to the address in the table above. A legacy override is accepted
  only when it equals that value; any other value fails startup. Consequence: if you deploy a
  **new** Compliant-ID registry for the rehearsal, you must also change the `testnet` row in
  `config.py` and restart the API — that is a reviewed code change, not an env edit. Reusing the
  shared testnet registry avoids the change and is the default path for this rehearsal.

### 2.2 Funded accounts

Every account that signs must hold testnet XLM. There is no faucet automation in this repo; fund
them through the Stellar testnet friendbot or an existing funded account.

| Account | Purpose | Needs |
|---|---|---|
| `platform/deploy` | Uploads WASM and creates contracts; pays deploy fees | XLM only; keeps no authority over created contracts |
| `platform/compliance-admin` | Issuer that signs `set_compliance` on the registry | XLM; **must be trusted through the M-of-N issuer governance** |
| 2–3 admin profiles | Contract admins for the M-of-N threshold | XLM each |
| `invests/{id}/relayer` | Treasury for custodial (fiat) mints; pays each mint fee | XLM; checked by `_require_relayer_funds()` before signing |
| Investor wallet | Bound wallet that pays crypto purchases and receives tokens | XLM plus the payment token balance |

The relayer check uses the **spendable** balance (balance minus selling liabilities minus the
base reserve), so fund it with a margin, not exactly the fee.

### 2.3 Vault

All signing keys live in Vault, never in `.env` or the database. The only reader/writer is
`apitokenStellar/vault/vault_client.py`, and reads are strict: a missing secret is `409`, an
unreachable Vault is `503`.

| Secret path | Contents |
|---|---|
| `secret/data/eara/platform/deploy` | Deploy key (fees only) |
| `secret/data/eara/platform/compliance-admin` | Registry admin / issuer key |
| `secret/data/eara/invests/{id}/signer` | Ed25519 key that signs mint quotes |
| `secret/data/eara/invests/{id}/relayer` | Custodial mint source and treasury |

Provision with the one-shot job (`docker/vault/entrypoint.sh` initialises and unseals a
**server-mode** instance; do not use `-dev`, which loses keys):

```bash
cd apitokenStellar
uv run python -m docker.seed_vault
```

`seed_vault` is idempotent and copies `eara/platform/compliance-admin` from
`STELLAR_COMPLIANCE_ADMIN_SECRET_KEY` when set, because the live registry was constructed with
that address and a generated one cannot pass `require_admin`. It prints the relayer address but
**does not fund it**.

### 2.4 Contracts and toolchain

- Rust toolchain pinned to `nightly-2026-02-03` with the `wasm32v1-none` target
  (`stellar_contracts/rust-toolchain.toml`). Do not bump it casually.
- `stellar` CLI installed; both deploy scripts refuse to run without it.
- Build the LunarXY WASM:

  ```bash
  cd stellar_contracts
  stellar contract build
  ```

  Output: `stellar_contracts/target/wasm32v1-none/release/lunarxy_token.wasm`.

### 2.5 Roles and variables

| Role | Used for |
|---|---|
| `ROLE_ADMIN` | Deploy endpoint, fiat approval, KYC approval, deployment reconciliation |
| `ROLE_USER` | Wallet binding, fiat order creation and proof, crypto mint authorization, confirmation |

Required backend variables (see `apitokenStellar/.env.example` and `docs/environments.md`):

| Variable | Why |
|---|---|
| `STELLAR_NETWORK=testnet` | Selects everything |
| `SQLALCHEMY_DATABASE_URL` | Required at import; the app will not start without it |
| `JWT_SECRET_KEY` | Required at import |
| `HVAC_URL`, `HVAC_TOKEN` (or `HVAC_USER`/`HVAC_PASSWORD`) | Vault access |
| `STELLAR_COMPLIANCE_ADMIN_SECRET_KEY` | Read **only** by `docker.seed_vault`, never by the API |
| `AUTH_COOKIE_SECURE`, `CORS_ALLOWED_ORIGINS` | Session and CORS; testnet dev values are fine |

API base URL under the local compose stack is `http://127.0.0.1:8123` (mapped to container port
`8000`). Adjust the host if you run the API directly.

### 2.6 Deployment order

1. **Compliant-ID registry first.** The LunarXY contract fails closed on compliance, so the
   registry must exist and be the address the API resolves before any token exists.
2. **Invest record second**, so it has an `id` for the Vault secret paths.
3. **Per-invest LunarXY contract third**, deployed from the admin UI or the deploy endpoint.
4. **Signing key, registry and payment tokens come with the deployment.** The constructor stores
   all three, so signed mints verify and compliance is checked from the first ledger. Later
   changes go through the proposal families.

---

## 3. Step-by-step

For every step, capture the stated evidence. Redact any secret, token, seed or Vault value;
`docs/api-client-conventions.md` defines what the client logger considers sensitive.

Auth: obtain an access token from `POST /v1/public/login/access_token` (OAuth2 password form;
for an admin pass `scope=admin`). The refresh token is an HttpOnly cookie, not a body field.
Send `Authorization: Bearer <ACCESS>` on every call below.

### Step 0 — Baseline

Record the starting state so a later change is attributable.

```bash
cd stellar_contracts
./scripts/deploy.sh info --network testnet --contract-id <C...>   # if a contract already exists
```

Evidence: commit SHA (`git rev-parse HEAD`), API version/start log, chosen invest id, registry
address, and the output of any `info` command.

Acceptance: the baseline is recorded, and the planned registry address equals the `testnet` row
in `apitokenStellar/config.py` (or the row has been deliberately changed and the API restarted).

### Step 1 — Compliant-ID registry

**Option A (default): reuse the shared testnet registry.** No action; it is the address in the
`testnet` table. Verify it answers for the compliance admin:

```http
GET /v1/private/stellar/is_trusted_issuer?wallet=<COMPLIANCE_ADMIN_G...>
Authorization: Bearer <ADMIN>
```

**Option B: deploy a fresh registry** (only if you are prepared to change `config.py`).

```bash
cd stellar_contracts
./scripts/deploy-compliant-id.sh deploy \
  --network testnet \
  --source admin1 \
  --admin-keys "admin1,admin2,admin3" \
  --threshold 2
```

The script writes `stellar_contracts/deployed/testnet-compliant-id.env` (gitignored) with
`CONTRACT_ID`, `WASM_HASH` and `NETWORK`.

Then make the API use it: update the `testnet` row in `apitokenStellar/config.py`, restart, and
confirm `/docs` loads (a mismatched override would fail startup instead).

Evidence: contract id, deploy transaction hash, `deploy-compliant-id.sh info --network testnet`
output (admins, threshold, issuers).

Acceptance: the registry address the API resolves is the registry you intend, and
`GET /v1/private/stellar/is_trusted_issuer` returns a coherent answer for the compliance admin.

### Step 2 — Invest and phase

Create the invest as admin (admin UI or `POST /v1/private/invest`), then create a phase:

```http
POST /v1/private/invest/phases_mint/{invest_id}
Content-Type: multipart/form-data

phase=<name>
is_private=false
max_tokens=<n>
num_tokens_min_to_buy=<n>
price_fiat=<decimal>
date_start=<ISO datetime>
date_end=<ISO datetime>
```

Evidence: `invest.id`, `invest.deploy_state` (must still be `0`), phase row id and dates.

Acceptance: the invest exists, is not completed, and has at least one open phase. No contract
address is recorded yet.

### Step 3 — Deploy the per-invest contract

From the admin app: project card → **Deploy contract** (`DeployContractView`, route
`/InvestProjects/:category_name/:id/deploy`). It asks for 3–10 admin `G...` addresses, the
threshold, the token name and symbol. Equivalent API call:

```http
POST /v1/private/invest/phases_mint/deploy_contract/{invest_id}
Authorization: Bearer <ADMIN>
Content-Type: multipart/form-data
Idempotency-Key: <unique>

admins=["G...","G...","G..."]
threshold=2
name=<token name>
symbol=<symbol>
```

The endpoint claims the row (`deploy_state 0 → 3`), creates or reuses the signer in Vault,
derives a deterministic contract id, uploads the WASM, creates the instance, then records
`contract_address`, `sign_address`, `signer_public_key_hex`, `wasm_hash` and `deploy_state = 2`.

It refuses with `409` if the invest already has a contract (redeploying would orphan the stored
address). A replay with the same `Idempotency-Key` returns the recorded values without touching
Vault or the network.

Evidence: response body (`contract_address`, `signer_public_key_hex`, `wasm_hash`,
`deploy_state`), the deploy transaction hash from the API log, and the DB row.

Acceptance: `deploy_state = 2`, `contract_address` non-empty, `signer_public_key_hex` is 64 hex
characters, and Vault has `eara/invests/{id}/signer`.

### Step 3b — Configure the token (registry and payment token)

A freshly deployed token already has its **compliance registry** and its **payment-token
allowlist**: the deploy derives both and passes them to the eight-argument constructor. This step
is therefore a verification: read `get_compliance_registry()` and `get_payment_tokens()` and
compare them with the intended registry and the native SAC. The proposal commands below apply
only to changing those values later, or to a contract upgraded from a revision without the
eight-argument constructor, which has no registry and fails closed with
`compliance registry not configured` until the proposal executes. Note that
`propose_compliance_registry` with the address already stored panics with
`registry address is unchanged`.

Derive the native SAC address from the selector (never hardcode it):

```bash
cd apitokenStellar
uv run python -c "import config; print(config.STELLAR_NATIVE_SAC_CONTRACT_ID)"
```

Propose, threshold-approve and execute the compliance registry change on the token (digest from
`get_compliance_proposal_hash`). The change only lands when `execute_compliance_registry` runs inside
`[execute_after, expires_at]`, so the rehearsal must advance the ledger clock or wait out the
timelock; on a 0-second timelock test deployment the execute call can follow the approval directly:

```bash
stellar contract invoke --id <C...> --source admin1 --network testnet -- \
  propose_compliance_registry --proposer <ADMIN1_G...> --new_registry <REGISTRY_C...>

stellar contract invoke --id <C...> --network testnet -- get_compliance_proposal_hash

stellar contract invoke --id <C...> --source admin2 --network testnet -- \
  approve_compliance_registry --approver <ADMIN2_G...> --proposal_hash <DIGEST_HEX>

stellar contract invoke --id <C...> --source admin1 --network testnet -- \
  execute_compliance_registry --caller <ADMIN1_G...> --proposal_hash <DIGEST_HEX>
```

Propose and threshold-approve the payment token (digest from
`get_payment_token_proposal_hash`):

```bash
stellar contract invoke --id <C...> --source admin1 --network testnet -- \
  propose_add_payment_token --proposer <ADMIN1_G...> --token <NATIVE_SAC_C...>

stellar contract invoke --id <C...> --network testnet -- get_payment_token_proposal_hash

stellar contract invoke --id <C...> --source admin2 --network testnet -- \
  approve_payment_token_proposal --approver <ADMIN2_G...> --proposal_hash <DIGEST_HEX>
```

Evidence: proposal and approval hashes, `get_compliance_proposal`, `get_payment_token_proposal`,
then the reads `get_compliance_registry` and `get_payment_tokens`.

Acceptance: `get_compliance_registry()` equals the intended registry and `get_payment_tokens()`
contains the native SAC. A `propose_compliance_registry` against an address that does not answer
`is_compliant` must fail — record that negative check too.

### Step 4 — Verify the signing key on-chain

> **This step changed.** The signing key is a constructor argument, so after the deployment
> `get_signer_key()` must already equal the API's `signer_public_key_hex`: verify it, do not
> register it. The contract does not expose `set_signer_key`; changing the key is a timelocked
> M-of-N rotation, and only needed for a rotation. The entry points present in
> `stellar_contracts/contracts/lunarxy-token/src/contract.rs` are
> `propose_signer_rotation` / `approve_signer_rotation` / `execute_signer_rotation` /
> `cancel_signer_rotation`, with `get_signer_key` and `get_signer_rotation_hash` as reads. Use
> the rotation family; a call to `set_signer_key` will fail.

```bash
cd stellar_contracts
./scripts/set-signer-key.sh propose \
  --signer-key <signer_public_key_hex from step 3> \
  --source admin1 \
  --contract-id <C...>

./scripts/set-signer-key.sh status --contract-id <C...>
# read the on-chain digest, then have the other admins approve it
./scripts/set-signer-key.sh approve --source admin2 --contract-id <C...>
# after the timelock elapses
./scripts/set-signer-key.sh execute --source admin1 --contract-id <C...>
```

The script reads the digest from `get_signer_rotation_hash`; never recompute it by hand.

Evidence: propose/approve/execute transaction hashes, `status` output before and after, and a
read of `get_signer_key()`.

Acceptance: `get_signer_key()` returns exactly `signer_public_key_hex` from step 3.

### Step 5 — Bind the investor wallet

Binding is signature-only; no administrator can bind or release a wallet.

```http
POST /v1/private/wallet/binding/challenge
Authorization: Bearer <USER>
Content-Type: application/json

{"wallet": "G..."}
```

Sign the returned canonical `message` with that wallet (Ed25519) and submit the signature as
**exactly 128 hex characters**:

```http
POST /v1/private/wallet/binding
Authorization: Bearer <USER>
Content-Type: application/json

{"wallet":"G...","nonce":"...","issued_at":<unix seconds>,"expires_at":<unix seconds>,"signature":"<128 hex>"}
```

Evidence: `wallet_binding.wallet_address`, `users.wallet_address`, and the response
(`rebound` flag). Do **not** write these columns by hand.

Acceptance: one active `wallet_binding` row for the user, `users.wallet_address` matches, and a
second account cannot bind the same wallet (`409 Wallet is already bound to another account`).

### Step 6 — Approve KYC

KYC needs a bound wallet and a country. The country comes from the user profile
(`POST /v1/private/users` on creation or `PUT /v1/private/users/{user_id}` with `country`).
If either is missing, approval fails `409` before touching the chain.

```http
PUT /v1/private/users/update_kyc_status/{user_id}
Authorization: Bearer <ADMIN>
Content-Type: multipart/form-data

type_validate=1
```

With `type_validate=1` the backend signs `set_compliance` as the platform issuer (adding it to
the trusted set once if needed), writing `status=Verified`, `level=1`, a 365-day expiry and the
country. A chain failure aborts the approval before the DB flag changes.

Evidence: response `{"ok": true}`, the `set_compliance` transaction hash from the log,
`users.kyc_valid = 1`, and an on-chain read.

Read back through the API:

```http
GET /v1/private/stellar/is_compliant?wallet=<G...>&min_level=1
Authorization: Bearer <ADMIN>
```

Acceptance: `users.kyc_valid = 1` **and** `is_compliant` returns true. The DB flag alone is not
acceptance.

### Step 7 — Fiat purchase (custodial)

1. Create the order:

   ```http
   POST /v1/private/marketplace/buy_tokens
   Authorization: Bearer <USER>
   Content-Type: multipart/form-data

   invest_id=<id>
   num_tokens=<n>
   type_buy=1
   signature_documents_id=0
   ```

   Expect `status = pending_payment` and the persisted snapshot (`amount`, `unit_price`,
   `total_payment`, `payment_token`, `treasury`, `network`, `phase`). `payment_token` is the
   marker `native`; the SAC address is derived from the passphrase, never hardcoded.

2. Upload the proof (10 MiB max, private storage):

   ```http
   POST /v1/private/marketplace/buy_tokens/{order_id}/proof
   Authorization: Bearer <USER>
   Content-Type: multipart/form-data

   file=@receipt.pdf
   ```

3. Approve as admin. This signs the tag-1 `user_mint` quote with the invest relayer as caller,
   so tokens land in the relayer account (the treasury), records the receipt and the custodial
   position, and confirms the order:

   ```http
   POST /v1/private/marketplace/buy_tokens/{order_id}/approve
   Authorization: Bearer <ADMIN>
   ```

   If the relayer is underfunded the call is `409` and names the account; fund it and retry.
   It is never a silent degrade.

Evidence: `order_id`, `total_payment`, the mint transaction hash (`tx_hash` in the approve
response), `payment_receipt.status = paid`, `custodial_position.available_amount`, the on-chain
token balance of the relayer, and the `invest_order.status = confirmed`.

Acceptance: order `confirmed`, receipt `paid`, exactly one custodial position, token balance of
the relayer increased by `amount`, and no error in the log for that order.

### Step 8 — Crypto purchase (self-service)

1. Request the authorization:

   ```http
   GET /v1/private/tokens/mint_signature_token_stellar/{invest_id}?address=<G...>&amount=<n>
   Authorization: Bearer <USER>
   ```

   `address` must equal the caller's bound wallet (`406` otherwise). The response carries
   `order_id`, `quote_id`, `nonce`, `expires_at`, `signature`, `signer_public_key`,
   `payment_token`, `treasury`, `contract`, `caller`, `network` and the amounts. A non-compliant
   wallet is `403`; an unreachable registry is `503`.

2. The **wallet** submits
   `user_mint_with_token(caller, amount, payment_token, treasury, total_payment, quote_id,
   nonce, expires_at, signature)` itself. The backend never submits this transaction.

3. Submit the hash:

   ```http
   POST /v1/private/marketplace/buy_tokens/{order_id}/confirm
   Authorization: Bearer <USER>
   Content-Type: application/json

   {"tx_hash":"<hash>"}
   ```

   Expect `202` with `receipt_status`; confirmation runs in the background.

4. Poll until terminal:

   ```http
   GET /v1/private/marketplace/buy_tokens/{order_id}
   Authorization: Bearer <USER>
   ```

   Confirmation compares network, contract, function, caller, amount, `total_payment`,
   `quote_id` (must be a consumed quote of this order), payment token and treasury field by
   field. A mismatch marks the receipt `failed` with `receipt mismatch: <field>`.

Evidence: the signed quote response, the wallet transaction hash, receipt status `paid`,
`invest_order.status = confirmed`, `mint_quote.consumed_at` set, and the investor wallet's token
balance.

Acceptance: order `confirmed`, receipt `paid`, quote consumed exactly once, token credited to
the **investor wallet** (not the treasury), and a replay of the same quote id is rejected.

### Step 9 — Governance proposal and pause

Pause is an emergency single-admin action. Unpause is a threshold-approved proposal; it executes
automatically when approvals reach the snapshot threshold. Approvals are bound to the proposal
digest recomputed by the contract.

```bash
# 1. Pause (one admin is enough)
stellar contract invoke --id <C...> --source admin1 --network testnet -- \
  pause --admin <ADMIN1_G...>

# 2. Read state
stellar contract invoke --id <C...> --network testnet -- is_paused
stellar contract invoke --id <C...> --network testnet -- get_threshold

# 3. Propose unpause
stellar contract invoke --id <C...> --source admin1 --network testnet -- \
  propose_unpause --proposer <ADMIN1_G...>

# 4. Read the digest the contract stored
stellar contract invoke --id <C...> --network testnet -- get_unpause_proposal_hash

# 5. Approve on-chain digest until the threshold is reached
stellar contract invoke --id <C...> --source admin2 --network testnet -- \
  approve_unpause --approver <ADMIN2_G...> --proposal_hash <DIGEST_HEX>

# 6. Verify it executed
stellar contract invoke --id <C...> --network testnet -- is_paused
```

Optional second proposal: `propose_change_threshold` (digest via
`get_threshold_proposal_hash`). It also auto-executes at threshold, so only run it if you intend
to change the threshold for the rest of the rehearsal.

The admin governance console performs the same digest readback before signing; see
`docs/governance-console.md`. Console and contract must be deployed as a matching pair.

Evidence: pause and approve transaction hashes, `is_paused` before/after, the digest value, and
the events emitted (`paused`, `unpause_proposed`, `unpause_approved`, `unpaused`).

Acceptance: the contract is paused after step 1; a `user_mint` attempt while paused fails; after
the threshold is reached it is unpaused; an approval with a wrong digest is rejected.

### Step 10 — Reconciliation

```bash
cd apitokenStellar
uv run python -m process.reconcile_custody
uv run python -m process.reconcile_deployments
```

`reconcile_custody` exits `0` when every invest is `ok`, `2` when any is
`over_allocated`/`inconsistent`/`unavailable`, and `1` when the run itself failed.
`reconcile_deployments` checks that recorded contract ids and WASM hashes still match the chain.

Evidence: command output, exit codes, `reconciliation_report` rows, and the deployment
reconciliation summary.

Acceptance: custody exit `0`; deployment reconciliation reports no drift.

---

## 4. Acceptance criteria summary

| Step | Pass condition | Independent evidence |
|---|---|---|
| Registry | API resolves the intended registry; issuer trusted | Contract id, deploy hash, `is_trusted_issuer` |
| Invest/phase | Invest open, phase valid, no contract yet | DB rows |
| Deploy | `deploy_state = 2`, address + signer hex recorded | API response, deploy hash, Vault secret |
| Token config | Registry set, native SAC allowlisted | `get_compliance_registry`, `get_payment_tokens` |
| Signer | `get_signer_key() == signer_public_key_hex` | On-chain read |
| Binding | One active binding, signature verified | `wallet_binding`, `users.wallet_address` |
| KYC | DB `kyc_valid = 1` **and** on-chain `Verified` | `is_compliant` true, `set_compliance` hash |
| Fiat | Order confirmed, receipt paid, treasury credited | `tx_hash`, `payment_receipt`, `custodial_position`, chain balance |
| Crypto | Order confirmed, quote consumed once, wallet credited | `tx_hash`, `mint_quote`, chain balance |
| Governance | Pause holds, unpause executes at threshold, bad digest rejected | Invoke outputs, events, hashes |
| Reconcile | Custody `ok`, no deployment drift | Exit codes, report rows |

A step passes only when both the application state and the independent evidence agree. A `200`
is not acceptance.

---

## 5. Evidence checklist

Fill this in during the run. Leave it empty until the rehearsal is authorised and executed.
Attach or link the artefacts; redact secrets.

### Run metadata
- [ ] Date and operator: ______________________
- [ ] Commit SHA: ______________________
- [ ] `STELLAR_NETWORK`: `testnet`
- [ ] Registry address: ______________________
- [ ] Invest id / slug: ______________________

### Step evidence
| Step | Command / endpoint | Tx hash or reference | State observed | Captured by | Notes |
|---|---|---|---|---|---|
| Registry deploy / verify | | | | | |
| Invest + phase | | | | | |
| Contract deploy | | | | | |
| Registry proposal | | | | | |
| Payment-token proposal | | | | | |
| Signer registration | | | | | |
| Wallet binding | | | | | |
| KYC approval | | | | | |
| Fiat order | | | | | |
| Fiat proof upload | | | | | |
| Fiat approve / mint | | | | | |
| Crypto quote | | | | | |
| Crypto submit | | | | | |
| Crypto confirm | | | | | |
| Pause | | | | | |
| Unpause proposal | | | | | |
| Custody reconcile | | | | | |
| Deployment reconcile | | | | | |

### Negative checks
- [ ] Mint while paused fails.
- [ ] On a contract that has no registry stored (an upgraded one), a mint fails closed (`compliance registry not configured`).
- [ ] `propose_compliance_registry` against an address that does not answer `is_compliant` fails.
- [ ] A registry change approved to the threshold is not applied before `execute_after` and cannot be executed after `expires_at`.
- [ ] Crypto mint with a payment token not on the allowlist is rejected.
- [ ] Crypto confirm for a fiat order is `409`.
- [ ] Confirm with a malformed hash is `422`.
- [ ] Reusing a consumed `quote_id` fails.
- [ ] Binding a wallet already bound to another account is `409`.
- [ ] Deploying a second contract for an invest is `409`.
- [ ] Approval with a wrong proposal digest is rejected.
- [ ] KYC approval without a bound wallet or country is `409`.

### Artefacts attached
- [ ] Redacted API log for the run.
- [ ] `deploy.sh info` / `deploy-compliant-id.sh info` output.
- [ ] `set-signer-key.sh status` output.
- [ ] Reconciliation output and exit codes.
- [ ] Horizon links for each transaction.

---

## 6. What the rehearsal does **not** demonstrate

- **Mainnet readiness.** Testnet differs in fee behaviour, ledger timing, asset issuers and
  liquidity. A green run here is necessary, not sufficient.
- **Key rotation.** Task 15.4 covers the pre-mainnet rotation checklist; this run does not
  execute it.
- **Compromise resistance.** It exercises designed flows, not adversarial attack. That is the
  security test matrix's job (`docs/security-test-matrix.md`).
- **Production infrastructure.** Local compose, a local Vault and a local MySQL are not the
  production topology (`docs/production-containers.md`).
- **The written compliance semantics.** On-chain reads confirm a specific record; they do not
  re-verify the model in `docs/compliance-model.md` (epoch invalidation, deny-only writes, the
  paused-registry rules). Read that document alongside the evidence.
- **Frontend parity.** A passing API flow does not prove both Vue apps call the new endpoints. The
  investor purchase path now confirms and polls (`PaymentView.vue`,
  `src/services/purchaseConfirmation.ts`); re-check both apps against
  `docs/purchase-flow.md` before signing off.

---

## 7. Current blocker (task 15.3)

Task 15.3 is **not executed**. It is deliberately left unchecked.

**What is missing**

1. **Funded testnet signing accounts.** The deploy key, compliance admin, 2–3 contract admins,
   relayer and investor wallet all need testnet XLM. None are provisioned and funded for this
   session.
2. **A populated Vault.** `eara/platform/deploy`, `eara/platform/compliance-admin` and the
   per-invest `signer`/`relayer` secrets must exist. Provisioning them is a live action.
3. **Authorisation to transact.** Deploying contracts, writing compliance records, minting and
   moving governance state are real on-chain actions. They require explicit human authorisation
   for this environment, which this session does not have.
4. **A decision on the registry.** Reuse the shared testnet registry (no code change) or deploy
   a fresh one and edit `config.py`. That choice belongs to the operator.
5. **A resolved doc contradiction.** `AGENTS.md` and `docs/deployment-lifecycle.md` still tell
   operators to call `set_signer_key`; the contract only exposes the rotation family. Step 4
   follows the code. The stale text should be corrected before someone follows it on a real
   network.

**Who must authorise it**

The environment owner / release manager responsible for the testnet account, in coordination
with whoever controls the Vault and the funded keys. Authorisation must name: the invest id, the
registry address, the admin set and threshold, and the accounts allowed to sign.

**Why it was not executed**

The operator chose to document the blocker instead of performing a live rehearsal. With no
funded keys and no authorisation to deploy in this session, running it would have meant
fabricating results or transacting without authority. Both are worse than an honest block. This
document is the runnable script and the evidence contract for when authorisation arrives.

**Unblocking checklist**

- [ ] Fund every account in §2.2 and record the addresses.
- [ ] Provision Vault and confirm each secret path resolves (strict reads).
- [ ] Decide registry: reuse or redeploy + `config.py` change.
- [ ] Obtain written authorisation naming invest, admins, threshold and signers.
- [ ] Correct the stale `set_signer_key` references.
- [ ] Execute §3, fill §5, then mark task 15.3 complete with the evidence attached.

---

## 8. Related documentation

- [`docs/purchase-flow.md`](purchase-flow.md) — fiat and crypto states, endpoints, reconciliation.
- [`docs/deployment-lifecycle.md`](deployment-lifecycle.md) — deployment states, idempotency,
  recovery. Note: its `set_signer_key` references predate the rotation family (see §4).
- [`docs/wallet-binding.md`](wallet-binding.md) — challenge, signature format, rebinding, KYC reset.
- [`docs/session-lifecycle.md`](session-lifecycle.md) — access/refresh tokens, `token_version`,
  how KYC changes affect sessions.
- [`docs/compliance-model.md`](compliance-model.md) — who may attest, the certificate and its
  epoch invalidation, the registry entry points, LunarXY fail-closed enforcement and the
  registry deployment order.
- [`docs/stellar-network.md`](stellar-network.md) — the network selector and per-network table.
- [`docs/governance-console.md`](governance-console.md) — proposal digest layout and the
  console/contract version pairing.
- [`docs/environments.md`](environments.md) — variables, Vault secret paths, forbidden defaults.
- [`docs/security-test-matrix.md`](security-test-matrix.md) — automated coverage behind these flows.
