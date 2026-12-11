# Contract deployment lifecycle and recovery runbook

This document describes how a per-invest LunarXY contract is deployed, what the backend records,
how a deployment is reconciled, and how to recover from each failure mode without creating a second
contract. It is the operational companion to `docs/governance-console.md` (console and contract
version pairing) and `docs/environments.md` (where the signing keys live).

The source of truth is the implementation, not the diagram in `design.md`:

- `apitokenStellar/api/v1/services/deployment.py` — claim, signer, execution, recording, reconcile.
- `apitokenStellar/process/reconcile_deployments.py` — the reconciliation job.
- `apitokenStellar/api/v1/endpoints/private/invest_phases.py` — the deploy endpoint and the absence
  of any client-writable deployment state.
- `apitokenStellar/blockchain/stellar/stellar_deploy.py` — deterministic contract id, WASM upload,
  chain probe.
- `apitokenStellar/vault/vault_client.py` — compare-and-swap signer storage.
- `apitokenStellar/api/v1/const.py`, `api/v1/models/models_invest.py` — the numeric states and the
  recorded columns.

If this document and the code disagree, the code wins and this document is wrong.

## 1. States

`invest.deploy_state` is a small integer. The API serves it as a read-only projection; no route
accepts a state value.

| Value | Name | Meaning |
|---|---|---|
| `0` | `not_deployed` (`DEPLOY_STATUS_PENDING`) | No deployment has been attempted, or the row predates the orchestrator. |
| `1` | `mark_deployed` (`DEPLOY_STATUS_MARK_DEPLOYED`) | **Legacy only.** No route sets it any more. Kept so old rows and frontends that read the integer do not break. A row in state `1` is **not** claimable. |
| `2` | `deployed` (`DEPLOY_STATUS_DEPLOYED`) | A contract id is recorded. `deployed_at` is set; `deploy_failed_reason` is cleared. |
| `3` | `deploying` (`DEPLOY_STATUS_DEPLOYING`) | A claim is held. An external call may be in flight, or the process died after claiming. |
| `4` | `failed` (`DEPLOY_STATUS_FAILED`) | The last attempt failed. `deploy_failed_reason` explains why. Evidence already recorded (contract id, WASM hash) is kept. |

A `failed` row with no contract id is retryable. A `failed` row **with** a contract id is not
claimable; it must be reconciled or investigated.

### Transitions the implementation allows

```
0 not_deployed ──claim──▶ 3 deploying ──finalize──▶ 2 deployed
4 failed       ──claim──▶      │
                               └──error──▶ 4 failed

reconciliation only:
  3 ──▶ 2   contract found, hash matches
  3 ──▶ 4   stale claim, no contract
  4 ──▶ 2   contract found, hash matches
  2 ──▶ 4   contract missing or hash differs
```

| From | To | Writer | Condition |
|---|---|---|---|
| `0` or `4` | `3` | `claim_deployment` | `contract_address IS NULL` and (`deploy_idempotency_key IS NULL` or equals the request key). |
| `3` | `2` | `run_deployment` finalize, or reconciliation | Contract id recorded and the chain hash matches. |
| `3` | `4` | `run_deployment` on error, or reconciliation | Any external failure, or a stale claim with no contract id. |
| `4` | `2` | reconciliation | A contract with the recorded id exists on-chain and its WASM hash matches. |
| `2` | `4` | reconciliation | The recorded contract is missing from the chain, or its WASM hash differs. |

Nothing moves a row out of `2` by deploying again. A redeploy of an invest that already has a
contract is always refused.

## 2. Preconditions and preflight

The endpoint is:

```
POST /v1/private/invest/phases_mint/deploy_contract/{invest_id}
```

It requires an authenticated administrator with `admin_invest_scope` access to the invest. Form
fields: `admins` (a JSON array of Strkey `G...` addresses), `threshold`, `name`, `symbol`. The
`Idempotency-Key` header is optional; when omitted the backend derives the key from the request.

The token's constructor takes eight arguments, but only those four are request input. The other
four are derived, never accepted from the caller: the network id (SHA-256 of the active network
passphrase), the Compliant-ID registry from configuration, the signer key from the invest's Vault
signer, and the payment-token allowlist from the invest's configured payment token (§6).

Two groups of checks apply. The first group runs before the claim and changes nothing when it fails.
The second group runs after the claim; any failure there leaves the row `failed` (never `deploying`).

**Before the claim (row unchanged):**

1. **The invest exists** — otherwise `404`.
2. **The invest is not completed** — otherwise `409`.
3. **`admins` is a JSON array of strings** — otherwise `400`.
4. **The claim succeeds** — the row is in `0` or `4`, has no contract address, and its stored
   idempotency key is null or equal to this request's key. Otherwise the response is `409` and the
   row is unchanged (§3).

**After the claim (row becomes `failed` on error):**

5. **The signer exists or can be created, and its public form is recorded** — see §4. A Vault
   failure is `503`.
6. **The platform deploy key is readable from Vault** and the deterministic contract id can be
   derived — see §5. A Vault failure is `503`.
7. **The target contract id can be probed on the network** — see §5. An RPC outage is `503`.
8. **The constructor arguments are valid** — the contract enforces 3–10 unique admins and a
   threshold between 1 and the admin count; the backend repeats that validation before paying a
   transaction fee and returns `400` for a bad argument. The derived values fail the attempt before
   the transaction is signed: a missing, malformed or wrong-network registry and a native SAC that
   cannot be derived are `503`, an invest payment token that is not a contract address is `409`, and
   a signer key that cannot be recorded or decoded is `503`.

## 3. Claim, idempotency and replay

### The idempotency key

`deployment_idempotency_key(invest_id, admins, threshold, name, symbol)` is a SHA-256 over a
canonical JSON object: the invest id, the **sorted** admin list, the threshold, the name and the
symbol. Sorting means the same admins in a different order describe the same deployment request.

The key is stored in `invest.deploy_idempotency_key`. A retry must reproduce it exactly. That is
what prevents a failed attempt from being re-run with different admins, a different threshold, a
different token name or a different symbol.

An operator may supply an `Idempotency-Key` header instead. It is stored and compared verbatim; a
caller-provided key that does not match an already-stored key is a conflict.

### The claim

The claim is a conditional bulk `UPDATE`, committed before any Vault or network call:

```
UPDATE invest
SET deploy_state = 3, deploy_claimed_at = now(),
    deploy_failed_reason = NULL, deploy_idempotency_key = :key
WHERE id = :invest_id
  AND contract_address IS NULL
  AND deploy_state IN (0, 4)
  AND (deploy_idempotency_key IS NULL OR deploy_idempotency_key = :key)
```

The `WHERE` clause is the lock. Exactly one concurrent request gets `rowcount = 1`; every other
request observes the row after the commit. Because the claim is committed first, a process that
dies mid-deployment leaves a durable `deploying` row that reconciliation can see.

### Claim outcomes

`claim_deployment` returns one of these outcomes. `run_deployment` maps them to HTTP:

| Outcome | Row state | HTTP | Meaning |
|---|---|---|---|
| `claimed` | moved to `3` | proceeds | This request owns the deployment. |
| `replay` | `2`, key matches | `200` + recorded fields | The same request already succeeded; nothing is deployed again. |
| `already_deployed` | `2`, key differs | `409` | A contract exists and this is a different request. |
| `in_progress` | `3` | `409` | Another attempt holds the claim. Wait, then reconcile. |
| `conflict` | anything else | `409` | Includes a row with a contract id in a non-deployed state, a row in legacy state `1`, and a missing row. |

A replay is idempotent by construction: it returns `contract_address`, `signer_public_key`,
`signer_public_key_hex`, `wasm_hash` and `deploy_state` without touching Vault or the network.

## 4. Signer provisioning (per invest, in Vault, with CAS)

The contract stores a single `SignerKey` and verifies `user_mint` / `user_mint_with_token` against
it, so the signer is **per invest, not per phase**.

`ensure_signer` calls `VaultClient.ensure_invest_signer`:

1. Read `secret/data/eara/invests/{invest_id}/signer`. If present, reuse it and report
   `created = false`.
2. If absent, generate a random Ed25519 secret and write it with compare-and-swap `cas=0`.
3. If the CAS write fails because another writer won the race, re-read and adopt the existing
   secret. If it is still absent, raise `SecretBackendError`.
4. Store the public form in the database: `sign_address` (Strkey `G...`) and
   `signer_public_key_hex` (64 lowercase hex characters).

Rules the implementation enforces:

- **Never overwritten.** An existing Vault secret is returned, never replaced. Replacing it would
  silently invalidate the `signer_key` already registered on-chain.
- **Never a fresh key silently.** If the Vault secret is deleted after a key was recorded, the
  orchestrator generates a candidate and the `cas=0` write succeeds (the path is empty), but
  `_record_signer` compares the candidate with the stored `signer_public_key_hex` and refuses with
  `409` (`Stored signer does not match the signer in Vault`). The row stays `failed`. Because the
  candidate is already in Vault, restore the original secret from backup and do not treat the
  candidate as the new signer.
- **No database fallback.** A missing path or an unreachable Vault is `503`, not a column read.
- **Public key only in the database.** The private secret exists only in Vault.

Because the signer key is a constructor argument, the recorded 64-character hex is registered
on-chain by the deployment transaction itself: `user_mint` / `user_mint_with_token` verify against it
as soon as the contract exists, with no separate registration step and no proposal. Replacing it
later is a governed change: `propose_signer_rotation` -> `approve_signer_rotation` ->
`execute_signer_rotation`, driven by `stellar_contracts/scripts/set-signer-key.sh`, with the digest
read back from `get_signer_rotation_hash` and the M-of-N threshold plus the 72 h timelock. The old
single-admin `set_signer_key` entry point no longer exists. Rotation is for a compromised or lost
key; never rotate to "register" a key the deployment already set.

## 5. Contract id and WASM hash

### Deterministic contract id

Soroban derives a contract id from the network passphrase, the deploying account and a 32-byte salt.
The backend controls all three:

- network passphrase: `STELLAR_NETWORK_PASSPHRASE`;
- deploying account: the public address of the platform deploy key in Vault
  (`secret/data/eara/platform/deploy`), which pays fees and holds no contract authority;
- salt: `sha256("eara-deploy:" + idempotency_key)`.

`derive_contract_id(source, salt)` computes the id **before** the transaction is sent. That is what
makes recovery possible: a retry knows where the contract would be even if the previous process died
before recording it.

### Probe and adopt

Before uploading anything, the orchestrator probes the expected id with `read_contract_wasm_hash`:

- **Contract exists** → adopt it: record the id and the hash returned by the chain, finalize to
  `deployed`, and return. No second contract is created.
- **Contract absent** → upload the WASM, create the instance with the stored salt, and record the
  result.
- **Probe fails** (`ContractProbeError`) → `503` and `failed`; nothing is signed.

### Recording rules

`record_contract` fills `contract_address` and `wasm_hash`, and only fills them:

- Same contract id again → no-op.
- A different contract id → `failed`, reason `contract id mismatch`, HTTP `409`.
- A different non-empty WASM hash → `failed`, reason `WASM hash mismatch`, HTTP `409`.

The recorded values are never overwritten, because signer rotations and governance references
already published for the first contract would stop matching.

`_finalize` sets `deploy_state = 2`, clears `deploy_failed_reason`, and sets `deployed_at` the first
time only.

## 6. Execution and post-deploy verification

`deploy_lunarxy_contract` validates the constructor arguments, reads the deploy key from Vault,
uploads the WASM, creates the instance with the deterministic salt, and returns
`DeploymentResult(contract_id, wasm_hash)`. The upload's WASM hash is the value recorded; the
reconciler later recomputes it from the contract instance's executable entry.

Failure mapping:

| Failure | State | HTTP |
|---|---|---|
| Invalid constructor arguments (`ValueError`) | `4` | `400` |
| Vault missing/unreachable before execution | `4` | `503` |
| Probe/RPC unavailable | `4` | `503` |
| Any other deployment exception | `4` | `503` |

Post-deploy checks:

1. `contract_address` and `wasm_hash` are filled (never blank for a `deployed` row).
2. `deploy_state = 2`, `deploy_failed_reason = NULL`, `deployed_at` set.
3. `GET /v1/private/invest/by_id/{id}` reports `deploy_state = 2` and the contract address.
4. `uv run python -m process.reconcile_deployments` reports the row as `deployed` and does not
   change it.
5. The console reads the same state (it has no write path) and `signer_public_key` matches the signer
   key the constructor stored (`get_signer_key`).
6. A signed mint verifies on-chain against that key before any purchase is attempted.

## 7. Reconciliation job

```bash
cd apitokenStellar
uv run python -m process.reconcile_deployments
```

The job never deploys, never claims and never writes a contract id. It compares recorded evidence
with the chain and reports one status per affected invest:

| Report status | Row change | Meaning |
|---|---|---|
| `deployed` | none | Recorded contract and hash match the chain. |
| `reconciled` | state `2` (if not already), hash/deployed time filled | The contract exists and matches; the backend had not finished recording it. |
| `in_progress` | none | `deploying`, no contract id, claim younger than 15 minutes. |
| `interrupted` | `3` → `4` | `deploying`, no contract id, claim older than 15 minutes. Retry is now allowed. |
| `mismatch` | `2`, `3` or `4` → `4`, evidence kept | Recorded contract missing on-chain, or its WASM hash differs from the recorded one. |
| `unavailable` | none | The RPC could not be read. The recorded state is left untouched; run again later. |

Selection covers rows in `3` or `4`, plus rows in `2` that have a contract address. A `failed` row
without a contract address is skipped: there is nothing on-chain to reconcile and a retry will claim
it.

Exit status:

- `0` — every report is `deployed`, `reconciled` or `in_progress`, or there was nothing to do.
- `2` — at least one report is `mismatch`, `interrupted` or `unavailable` (any non-OK status).
- `1` — the run itself failed.

The module docstring says exit `2` means "at least one mismatch or interrupted deployment was
reported"; the code compares against `{deployed, reconciled, in_progress}`, so `unavailable` also
returns `2`. Trust the code.

## 8. Recovery runbook

Work from the recorded state and the reconcile report. In every branch, the goal is to adopt an
existing contract, never to create a second one.

### A. `failed`, no contract address

The attempt never created a contract (or never recorded one). Fix the reported cause, then retry the
**same request**: same invest, same admins, threshold, name, symbol and idempotency key.

- The claim accepts `failed → deploying` when `contract_address IS NULL`.
- The signer is reused from Vault; no second key is created.
- The deterministic id is probed first; if the previous attempt did create a contract, it is adopted
  instead of redeployed.

Do **not** change the admins or the token name to "get past" the failure: that changes the
idempotency key and the claim is refused once a key is stored.

### B. `deploying`, no contract address, claim younger than 15 minutes

An attempt is still considered live. A new deploy request returns `409` (`already in progress`).
Wait. Do not force the row, do not edit `deploy_state`, do not run a second deployment from a
script.

### C. `deploying`, no contract address, claim older than 15 minutes

The process died before recording anything. Run reconciliation. It marks the row `failed`
(`interrupted`) and reports that a retry is needed. Then follow branch A. The 15-minute threshold is
`CLAIM_TIMEOUT_SECONDS` in `services/deployment.py`.

### D. `deploying` or `failed` with a contract address

The contract may already exist on-chain. Run reconciliation first:

- If the chain has the contract and the hash matches (or no hash was recorded yet), the row is
  promoted to `deployed` and the actual hash is recorded. Do not deploy.
- If the recorded hash differs, or the contract is absent, reconciliation marks the row `failed` and
  reports `mismatch`. Investigate; do not redeploy over the evidence.

### E. `deployed` but the contract is missing or the WASM hash differs

Reconciliation reports `mismatch` and moves the row to `failed` while keeping `contract_address` and
`wasm_hash` as evidence. A `failed` row with a contract address is not claimable, so a normal retry
cannot create a replacement. Investigate what removed or changed the contract (upgrade, manual
deletion, wrong network) before doing anything else. Clearing the columns by hand is not a recovery
path.

### F. Vault is unreachable or the signer/deploy key is missing

The deployment or signer step fails closed with `503` and the row is marked `failed`. Restore Vault
and retry the same request. If the signer secret was deleted after its public hex was recorded, the
retry generates a candidate but the database comparison refuses it with `409`; restore the original
secret from backup. Do not store a new key that the contract does not know.

### G. Crash after the contract was created but before it was recorded

The next retry (branch A) or the reconcile job (branch D) computes the same deterministic id, probes
it, and adopts the existing contract. This is the case the salt and the pre-computed id exist for.

## 9. Redeploying the contract and the governance console together

The current `lunarxy-token` approvals take a `BytesN<32>` proposal digest and the contract exposes
`get_*_proposal_hash` view functions. The console computes the same digest and re-reads the proposal
immediately before signing. The ABI and the digest layout are a matched pair:

- A new console against an old contract fails to read the digest, reports `digest-unavailable` and
  refuses to sign (fail-closed).
- An upgraded contract against an old console rejects approvals that do not carry the digest.

Therefore, whenever the digest layout or the approval ABI changes:

1. Deploy the contract and the console as one unit. Do not roll out one and leave the other behind.
2. Verify the golden vectors on both sides (`cargo test` and `yarn test:governance`) before deploying.
3. After deploying, open the console and confirm it reads the proposal hash and the target,
   destination, amount and WASM hash from the new contract.
4. Only then approve or execute a governance proposal.

Per-invest LunarXY contract addresses are resolved at runtime by the console, so redeploying the
console requires no rebuild-time address for them. The constraint is the pair of versions, not the
build. See `docs/governance-console.md`.

### Compliance registry: deploy Compliant-ID first, then bind the token

`compliant-id` is not deployed through the backend orchestrator. It has its own script
(`stellar_contracts/scripts/deploy-compliant-id.sh deploy`) and a different constructor:

```text
__constructor(admins: Vec<Address>, threshold: u32)
```

- `admins` must contain **3 to 5 distinct** StrKey `G...` addresses. The contract enforces the bound
  and rejects duplicates; the deploy script validates both before building, so a typo costs no fee.
- `threshold` must be **1..=admins.len()**. There is no default and no single-admin path. The
  administrator set is the only authority; the legacy single-admin constructor is gone.
- The script accepts `--admins` (raw addresses) or `--admin-keys` (keyring profile names), never
  both, and requires `--threshold`. It follows the same secret convention as every other script
  (§11); it never accepts a seed on the command line.

A LunarXY token takes the registry address at construction:

```text
__constructor(
    admins: Vec<Address>, threshold: u32, name: String, symbol: String,
    network_id: BytesN<32>, compliance_registry: Address,
    signer_key: BytesN<32>, payment_tokens: Vec<Address>,
)
```

The backend derives the registry from `COMPLIANT_ID_CONTRACT_ID` and refuses to deploy when that
value is missing, is not a `C...` contract address, or belongs to another network
(`resolve_compliance_registry`). The deploy order for a fresh token is therefore:

1. **Deploy or upgrade Compliant-ID first.** Record the resulting contract id and put it in the
   backend's `COMPLIANT_ID_CONTRACT_ID` for the active network.
2. **Ensure the platform issuer is trusted** on that registry — a governed change
   (propose → approve → execute, 72 h).
3. **Deploy the token.** The constructor stores the registry, the invest signer key and the
   payment-token allowlist in the deployment transaction, so the instance is usable immediately: the
   initial configuration needs no proposal and no timelock.

The payment allowlist is derived too, never requested: the native XLM SAC (resolved from the network
passphrase, never hardcoded) is always first, and the invest's configured payment token is appended
when it exists. `token_address = 'native'` is only a marker with no address of its own, which is why
the SAC has to be resolved before the call.

Changing the registry later is a governed change on the token: `propose_compliance_registry` probes
the candidate with `is_compliant`, then `approve_compliance_registry` until the threshold and
`execute_compliance_registry` inside `[execute_after, expires_at]` (72 h timelock, 7-day window,
digest kind 10). Reaching the threshold only records the last approval. Construction deliberately
skips that machine — the deployment is the trusted act — and it also skips the liveness probe, so a
well-formed but wrong address is only discovered on the first movement, fail-closed.

**Upgrading a live token still opens the fail-closed window.** A contract upgraded from a revision
without the 8-argument constructor has no registry stored, so `transfer`, `transfer_from`, `user_mint`
and `user_mint_with_token` all fail closed with `compliance registry not configured` until the
committee executes a registry proposal. Do not create or move holder positions in that window; the
treasury is not exempt.

### Launch sequence: one 72 h window

A fresh launch has one timelocked change and one immediate one:

1. **Registry issuer** (72 h) — deploy Compliant-ID with its constructor (5 administrators,
   threshold 3 under the mainnet profile; see [`compliance-model.md`](compliance-model.md) §2.6),
   then propose → approve → execute the platform issuer grant.
2. **Token configuration** (no window) — deploy the token with the registry address, the invest
   signer key and the payment allowlist in the constructor.

The issuer grant is the critical path: until it executes, the platform cannot write certificates, so
every holder awaiting platform KYC stays denied even though the token itself is configured. Deploying
the token first is harmless — it simply has no compliant position to move yet — and a fresh
deployment no longer waits for a second 72 h window. That second window remains only as the upgrade
path for a live pre-8-argument contract.

## 10. What not to do

- **Do not redeploy automatically.** Reconciliation reports; it never deploys. A retry is an explicit
  operator action.
- **Do not deploy a row that already has a contract address.** The claim refuses it; forcing it would
  orphan the recorded address and any signer rotation already published.
- **Do not overwrite the signer.** Never write a new value to
  `secret/data/eara/invests/{id}/signer` for an invest whose public key is already on-chain. The
  contract will reject every mint signed with the new key.
- **Do not call `mark_deploy` or send a `deploy_state`.** The route is gone. Deployment state has
  exactly one writer: `services/deployment.py`.
- **Do not hand-edit `contract_address`, `wasm_hash` or `deploy_state`.** Evidence is what makes
  recovery safe; editing it hides the divergence the reconciler exists to catch.
- **Do not change admins, threshold, name or symbol to work around a failed attempt.** That is a
  different idempotency key, and the claim will refuse it.
- **Do not treat `deploying` as failed before the 15-minute timeout.** A live attempt and an
  interrupted one look identical until the claim goes stale.
- **Do not upgrade the contract without the matching console.** See §9.
- **Do not use a fresh deploy key per invest.** It would lose all authority after `__constructor`
  and only multiply the keys to fund and rotate; the platform deploy key is intentionally shared.

## 11. Script secret handling

`stellar_contracts/scripts/` follows one convention, implemented once in
`stellar_contracts/scripts/lib/secret-safety.sh` and sourced by every script:

| Rule | Implementation |
|---|---|
| No secret in argv | `stellar` signs from a keyring profile (`--source <name>`). `reject_inline_secret` refuses a value shaped like `S...`; `pem-to-strkey.sh` pipes the seed to Python on stdin, never as an argument. |
| No secret in logs | A secret is never printed. `pem-to-strkey.sh` prints only the public key and writes the seed to `--out` with mode 600. `disable_xtrace` turns off `set -x` before key material is touched, and `ci_mask` emits `::add-mask::` on stderr under GitHub Actions. |
| Restricted input files | `require_private_file` refuses a PEM whose mode lets group or other read it (use `chmod 600`). Signing keys for production live in Vault, not on the operator's disk. |
| Temporary material | `make_private_dir` creates a 700 directory under `$TMPDIR` and registers it; the `EXIT`/`HUP`/`INT`/`TERM` traps delete it on success and on failure. Predictable `/tmp/<name>$$` paths are not used. |
| Preferred signer | `stellar keys` (keyring) over a PEM; Vault/Transit for the backend; a `propose_signer_rotation` call only needs the public key, so `--signer-key <64-hex>` avoids handling a private key at all. |

Importing a key without exposing it:

```bash
stellar keys add <profile>            # prompts for the S... seed, no echo, no argv
stellar keys address <profile>        # confirm the public key
```

Converting a PEM that was generated outside the keyring:

```bash
chmod 600 private.pem
./scripts/pem-to-strkey.sh --pem private.pem --out /tmp/seed.txt
stellar keys add <profile>            # paste the contents of /tmp/seed.txt
rm -f /tmp/seed.txt
```

`--out` is the only way to obtain the seed; the script never writes it to stdout, and it refuses to
overwrite an existing file without `--force`. The behavioral proof (argv, stdout/stderr, temp cleanup,
tracing) is `apitokenStellar/tests/test_deploy_scripts.py` (DS-15…DS-17).

## 12. Verification

The behavior described here is covered by `apitokenStellar/tests/test_deployment.py`:

| Behavior | Test |
|---|---|
| Two concurrent claims produce one winner | `test_concurrent_deploys_claim_once` |
| A losing request sees `in_progress` | `test_second_request_observes_in_progress` |
| A retry reuses the stored signer | `test_retry_reuses_stored_signer` |
| The contract id is deterministic | `test_derive_contract_id_is_deterministic` |
| The same request replays; a different one is refused | `test_contract_id_recorded_once` |
| An orphaned deployment is adopted, never redeployed | `test_reconcile_orphaned_deployment` |
| A WASM mismatch is reported and marked failed | `test_reconcile_reports_wasm_mismatch` |
| An unreadable chain leaves the state untouched | `test_reconcile_leaves_state_when_chain_is_unreadable` |
| A stale claim without a contract becomes `failed` | `test_reconcile_fails_stale_claim_without_contract` |
| A client cannot set deployment state | `test_client_cannot_set_deploy_state` |
| The payload reports the recorded state | `test_invest_payload_reports_recorded_deploy_state` |
| A failed deployment is served as failed | `test_failed_deployment_served_as_failed` |

Run them with:

```bash
cd apitokenStellar
uv run pytest tests/test_deployment.py
```

The scenarios map to rows DS-07…DS-10 and ICR-01…ICR-05 in
[`docs/security-test-matrix.md`](security-test-matrix.md).

## 13. Related documents

- [`docs/governance-console.md`](governance-console.md) — approval digest, console/contract version
  pairing, timelock display.
- [`docs/environments.md`](environments.md) — required variables, Vault paths, image and local-stack
  differences.
- [`docs/stellar-network.md`](stellar-network.md) — the single network selector and what it derives.
- [`docs/production-containers.md`](production-containers.md) — the production image, compose
  constraints and Vault tokens per workload.
- [`docs/security-test-matrix.md`](security-test-matrix.md) — scenario-to-test traceability.
- [`apitokenStellar/README.md`](../apitokenStellar/README.md) — migrations, local stack and the
  one-time volume reset.
