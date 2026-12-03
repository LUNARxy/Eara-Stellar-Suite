# Testnet rehearsal — security-hardening — 2026-12-03

**Status (updated 2026-12-03 12:08 UTC): contract deployed, governance baseline configured, and the investor path exercised through wallet binding, KYC approval and a `pending_payment` fiat order. Signer rotation is still pending its 72 h timelock (execute at/after 2026-12-06 11:57:47 UTC). Sections 1–8 are the historical first run and remain unchanged; §9 records the deployment continuation; §10 records the investor/KYC/order run and three defects found there.**

The first run was **BLOCKED before contract deployment** by two code-level defects (recorded in §4 and §5); no source change or commit was made during that run.

- Date (UTC): 2026-12-03, run window ~11:20–11:40 UTC
- Operator: automated subagent (rehearsal only)
- Network: **testnet** — passphrase `Test SDF Network ; September 2015`
- Horizon: `https://horizon-testnet.stellar.org`
- Soroban RPC: `https://soroban-testnet.stellar.org`
- Repo commit: `74367339185c758645a5b286d547c0e0df461117`
- Working tree: pre-existing uncommitted changes were present before this run (`apitokenStellar/...` files listed by `git status`); this run added no source edits and no commits.
- Stack: `eara-api` healthy on `127.0.0.1:8123`, `eara-mysql` healthy on `127.0.0.1:3307`, `eara-vault` healthy on `127.0.0.1:8200`.

This run used the existing testnet registry
`CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC` and did **not** touch
`demo-governance-live` for the deploy.

---

## 1. Objective status

| # | Objective | Status | Evidence |
|---|---|---|---|
| 1 | Admin login with `scope=admin`, cookies/CSRF | **PASS** | `POST /v1/public/login/access_token` → HTTP 200, `user_id=2` (`audit-admin`, `ROLE_SUPERADMIN`), `csrf_token` present, `eara_refresh` + `eara_csrf` cookies |
| 2 | 3 disposable contract-admin keys, friendbot-funded, stored 0600 | **PASS** | `/home/ivan/.config/eara/testnet-keys/contract-admin{1,2,3}.secret` (0600); each funded 10,000 XLM (Horizon) |
| 3 | New invest + valid phase | **PASS** | `invest.id=4`, slug `invest-rehearsal-security-hard-bkvgq`, phase `rehearsal-phase-1` |
| 4 | Deploy LunarXY via API, 3 admins / threshold 2 | **BLOCKED** | three attempts failed; final failure is a constructor ABI mismatch (see §4) |
| 5 | Configure registry + payment token via M-of-N | **NOT REACHED** | no contract instance exists |
| 6 | Propose/approve signer rotation, report `execute_after` | **NOT REACHED** | no contract instance exists |
| 7 | Test investor, wallet binding, KYC/compliance, pending fiat order | **NOT REACHED** | requires a deployed contract; KYC additionally blocked by registry state (see §6) |
| 8 | Reconcile, check duplicates / inconsistent states | **PARTIAL** | `reconcile_custody` exit 0; `reconcile_deployments` exposed a probe bug and was reverted (see §5) |

---

## 2. Public accounts and IDs

Public keys only; no secret material is reproduced here.

| Role | Address | Notes |
|---|---|---|
| Platform deploy | `GA6BVNCKMXOBFWMCCCESBEZ2YE57NG3PDP3D42NGYOGHVADL6X2HAWDF` | Was unfunded; funded with friendbot during this run (10,000 XLM) |
| Platform compliance admin | `GBTEPFEI6NFQJGL7GK2LSCTUB2I2W7LRWOKI5C3FDSMHUENB3WKDA5O6` | **Not** in the registry trusted-issuer set |
| Contract admin 1 | `GB3NCL7HI3XZMQ4ZV7N3C675JOAB3SFURKF7MKEKT3CLEOLP5KFWXB2Q` | disposable, funded |
| Contract admin 2 | `GCI3DLIFB6L4JRRIACOFWJOV4T43SUU6XYVVBL6NBVUQX7NZFREQA274` | disposable, funded |
| Contract admin 3 | `GBMCDX335T27PH5BMR7BMTIMXQMPIVLRJFO24NFV3ZKEHZJ6T2XAPEBU` | disposable, funded |
| Invest signer (Vault-derived public) | `GBJ7QNAPVA4IZAC4X3VNM7BXYWNUK5HMQCBOKCEHQXRQF6Q62AIBQMMH` | hex `53f8340fa8388c805cbeead67c37c59b4574ec8082e5088785e302fa1ed01018`; DB and Vault agree |
| Relayer (invest 4) | — | **not provisioned** (`SecretNotFoundError`) |
| Expected contract id (deterministic) | `CCV5HVIC3SVMY4777TX5YFKUJC6PAEUZNILUW4Q6Z44G35UEMPZOG4NP` | derived from deploy source + salt; independently confirmed absent on-chain |

Registry facts read on testnet:

- `get_admin()` → `GCVVNY3XN4UKLQ7AJOP6XUVXLXD33HBQ6Q2KYKSQTO2JGE7JCCY5H6JD`
- `get_trusted_issuers()` → `["GCNHXQLKFKSAYBPCVZBTYNNFOZ7ESJOBGSNDPWPFT6HNDDCWPOPSHGFX", "GCVVNY3XN4UKLQ7AJOP6XUVXLXD33HBQ6Q2KYKSQTO2JGE7JCCY5H6JD"]`
- `is_trusted_issuer(GBTEPFEI...)` → `false`
- `stellar contract info interface` shows the **legacy single-admin** ABI: `__constructor(admin)`, `get_admin`, no `get_admins` / `get_threshold` / governance family.

---

## 3. Invest and phase (created)

- `invest.id = 4`, `slug = invest-rehearsal-security-hard-bkvgq`, `is_draft = 0`, `is_completed = 0`, `is_paused = 0`
- `invest_mint_phases`: `phase = rehearsal-phase-1`, `price_fiat = 100` (minor units, 1.00 EUR), `symbol_fiat = EUR`, `max_tokens = 1000`, `num_tokens_min_to_buy = 1`, `date_start = 2026-12-02T11:30:10Z`, `date_end = 2027-01-02T11:30:10Z`
- `invest_mint_erc20_tokens`: `XLM` / `native` / decimals `7` (auto-created with the phase)
- One invest with this slug; one phase; no duplicate rows.

---

## 4. Deployment attempts (all failed)

Endpoint: `POST /v1/private/invest/phases_mint/deploy_contract/4`
Idempotency key: `rehearsal-2026-12-03-invest4-1`
Admins: the three disposable keys above; threshold `2`; name `Rehearsal Security Token`; symbol `RSH`.

### Attempt 1 — HTTP 503, deploy account unfunded

`stellar_sdk.exceptions.AccountNotFoundException: Account not found, account_id: GA6BVNCKMXOBFWMCCCESBEZ2YE57NG3PDP3D42NGYOGHVADL6X2HAWDF`

Cause: documented prerequisite (§2.2 of `docs/testnet-rehearsal.md`) was not met. Remedied by friendbot
funding (create-account tx `e92c158edddac299415870f70d24046a29917d6cbd930c2dab7669bd867f5e19`, ledger `6054757`).

### Attempt 2 — HTTP 503, WASM upload rejected by network write limit

Response request id: `9a2447d9a9e2478190772e6d92076460`
Transaction hash: `3d0cdab057d59e8313a4b6bdb021bfa5d8c2d38ab1c0acb1ef502c24f493b513` (rejected, not included)
Decoded diagnostic event:

```text
transaction byte-write resources exceed network config limit
requested = 183944
limit     = 132096
```

Cause: the mounted artifact `stellar_contracts/target/wasm32v1-none/release/lunarxy_token.wasm`
was **183,844 bytes** (unoptimized build output). `stellar_sdk.ContractClient.upload_contract_wasm`
puts the whole WASM in a single upload op, so the transaction exceeded testnet `txMaxWriteBytes`.
The CLI (`stellar contract upload`) also failed on this artifact (`TxSorobanInvalid`).

Operational remediation (no source change): rebuilt the gitignored artifact with the CLI's
recommended flag:

```bash
cd stellar_contracts
stellar contract build --package lunarxy-token --optimize --out-dir /tmp/opencode/rehearsal/build
# → 61,872 bytes, sha256 a1915f0366d1c6c43f8cf52a8551e98e91bc05723e27918a97fca4b729496a44
```

The optimized file was copied over the mounted target artifact, and `eara-api` was restarted to
clear `load_lunarxy_wasm`'s `lru_cache`. No tracked file was edited.

### Attempt 3 — upload OK, `create_contract` simulation fails (BLOCKER)

Response request id: `ba843bc2ff104ebbb58129a6b10d33d6`
WASM install tx: `c4a510e3d307be06ccdb3fb341c7c6fb92ec728857d856b0f62a691963203df1` (SUCCESS, ledger `6054803`)
Install op: `HostFunctionTypeUploadContractWasm`
Installed WASM id: `a1915f0366d1c6c43f8cf52a8551e98e91bc05723e27918a97fca4b729496a44`

Then:

```text
SimulationFailedError: Transaction simulation failed:
HostError: Error(Context, InvalidAction)
```

**Root cause:** the current `lunarxy-token` constructor takes **five** arguments:

```rust
__constructor(env, admins: Vec<Address>, threshold: u32, name: String, symbol: String,
              network_id: BytesN<32>)
```

but `apitokenStellar/blockchain/stellar/stellar_deploy.py` builds only **four**:

```python
constructor_args = [
    scval.to_vec([scval.to_address(admin) for admin in admins]),
    scval.to_uint32(threshold),
    scval.to_string(name),
    scval.to_string(symbol),
]
```

Read-only simulation proof (no submit):

| Constructor args | Simulation |
|---|---|
| 4 args (backend current) | `HostError: Error(Context, InvalidAction)` |
| 5 args (adds `scval.to_bytes(Network(passphrase).network_id())`) | `error: None` (success) |

Both artifacts (original 183 KB and optimized 61 KB) expose the 5-arg constructor, so this is not a
stale-artifact issue: **backend and contract at HEAD disagree on the ABI**. Nothing was submitted
after the simulation, so no contract instance was created.

Final DB state for invest 4:

```text
deploy_state            = 4 (failed)
contract_address        = NULL
wasm_hash               = NULL
deployed_at             = NULL
deploy_failed_reason    = deployment failed: Transaction simulation failed:
                          HostError: Error(Context, InvalidAction)
deploy_idempotency_key  = rehearsal-2026-12-03-invest4-1
signer_public_key_hex   = 53f8340fa8388c805cbeead67c37c59b4574ec8082e5088785e302fa1ed01018
```

Independent absence check on the deterministic id:

```text
stellar contract info interface --id CCV5HVIC3SVMY4777TX5YFKUJC6PAEUZNILUW4Q6Z44G35UEMPZOG4NP --network testnet
→ Contract not found
```

The row is retryable (`failed` with `contract_address IS NULL`): a retry with the **same**
idempotency key will reuse the Vault signer and target `CCV5...`.

---

## 5. Reconciliation

### `reconcile_custody`

```text
docker exec eara-api python -m process.reconcile_custody
exit=0
no custodial positions to reconcile
```

### `reconcile_deployments` — probe bug, result reverted

```text
docker exec eara-api python -m process.reconcile_deployments
exit=2
invest 1 (demo-governance-live)          → mismatch "recorded contract was not found on chain"
invest 3 (demo-governance-unknown-contract) → mismatch "recorded contract was not found on chain"
```

This result is a **false negative**. Independent reads show both instances exist:

```text
stellar contract info interface --id CDJVN7KLLHC32UQKLYGKUARDTCWOW4NDETIE3M7BBUONHABZEVCK3GJ2 --network testnet  # OK
stellar contract info interface --id CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA --network testnet  # OK
SorobanServer.get_contract_data(..., SCV_LEDGER_KEY_CONTRACT_INSTANCE) → entry present for both
```

Root cause: `wasm_hash_from_instance_entry()` expects a parsed `LedgerEntry`
(`entry.xdr.data`), but `SorobanServer.get_contract_data` returns a `LedgerEntryResult` whose
`.xdr` is a base64 **string**. `entry.xdr.data` raises `AttributeError`, the function swallows it
and returns `None`, and `read_contract_wasm_hash()` reports the contract as absent. Evidence:

```text
type(entry) = LedgerEntryResult
entry.xdr type = str
entry.xdr.data → AttributeError: 'str' object has no attribute 'data'
wasm_hash_from_instance_entry(entry) → None
```

Consequences:

- `read_contract_wasm_hash()` **always** returns `None`, so the deploy "probe and adopt" branch is
  dead and reconciliation marks every deployed invest as missing/failed.
- The two demo rows were restored to their pre-run values (`deploy_state=2`,
  `deploy_failed_reason=NULL`, `wasm_hash=NULL`, `deployed_at=NULL`). No demo state was left mutated.

**Do not run `reconcile_deployments` again until this is fixed**; it will mark every deployed invest
`failed`.

Invest 4 was correctly skipped (state 4 with no contract address).

---

## 6. Additional environment findings (not exercised further)

1. **Registry is the legacy single-admin Compliant-ID.** `__constructor(admin)`, admin
   `GCVVNY3XN4UKLQ7AJOP6XUVXLXD33HBQ6Q2KYKSQTO2JGE7JCCY5H6JD`, trusted issuers
   `GCNHXQLK...` and `GCVVNY3X...`. It does answer `is_compliant`, so a LunarXY token could point
   at it, but it is not the hardened 3–5 admin registry described in `docs/deployment-lifecycle.md`.
2. **Platform compliance admin is not a registry trusted issuer.** KYC approval calls
   `ensure_platform_issuer_trusted()`, which tries `add_trusted_issuer(admin=platform_issuer,
   issuer=platform_issuer)`. The platform issuer is not an admin of this registry, so KYC would fail
   with `server.Compliance registry write failed` (503). Unblocking requires adding
   `GBTEPFEI6NFQJGL7GK2LSCTUB2I2W7LRWOKI5C3FDSMHUENB3WKDA5O6` as a trusted issuer signed by the
   registry admin (`admin1` keyring profile) — an operational action, not performed here.
3. **Relayer not provisioned for invest 4.** `get_invest_relayer_address(4)` raises
   `SecretNotFoundError`. After a successful deploy, run
   `docker exec eara-api python -m docker.seed_vault` (signer already exists, so it is untouched) and
   fund the printed relayer address; `buy_tokens` needs it.
4. **Unoptimized build artifact.** `stellar contract build` without `--optimize` (and the backend
   image's plain `cargo rustc`) produced 183,844 bytes, above testnet's 132,096-byte transaction
   write limit. The optimized build is 61,872 bytes. The repo's documented build step should
   include `--optimize`, or the API image/mount will keep serving an undeployable artifact.

---

## 7. What is ready / what is missing

**Ready**

- Admin auth with `scope=admin`, CSRF and cookies.
- Three disposable contract admins generated, funded and stored 0600.
- Platform deploy account funded.
- Invest 4 and a live phase created; payment token row (`XLM`/`native`) present.
- Per-invest signer generated in Vault and recorded in the DB (public hex matches).
- Optimized WASM installed on testnet (`a1915f03...`); deterministic target id computed.

**Missing / blocking**

1. `stellar_deploy.py` must pass the 5th constructor argument (`network_id`) — **code fix**.
2. `wasm_hash_from_instance_entry` must parse `LedgerEntryResult.xdr` (base64) into a
   `LedgerEntry` before reading `.data` — **code fix**; otherwise reconciliation is destructive.
3. After both fixes: rebuild/restart the API, retry the deploy with
   `Idempotency-Key: rehearsal-2026-12-03-invest4-1`, then run `seed_vault` and fund the relayer.
4. Then: propose/approve registry + native SAC on the token, propose/approve signer rotation
   (report `execute_after`; do not execute before the 72 h timelock), create the investor, bind the
   wallet, add the compliance admin as trusted issuer, approve KYC, and create the pending fiat
   order with proof.

**When to continue:** after the two code fixes land and the backend image is rebuilt. Nothing else
in this run blocks a retry; invest 4 is in a retryable `failed` state with its idempotency key and
signer preserved.

---

## 8. Reproduce / inspect

```bash
# login (credentials not echoed)
/home/ivan/.config/eara/testnet-admin-password  # read by the helper only

# DB state
docker exec eara-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e \
  "SELECT id,slug,deploy_state,contract_address,wasm_hash,deploy_failed_reason \
   FROM apitoken.invest WHERE id=4\G"'

# on-chain absence
stellar contract info interface --id CCV5HVIC3SVMY4777TX5YFKUJC6PAEUZNILUW4Q6Z44G35UEMPZOG4NP --network testnet

# wasm install tx
# https://horizon-testnet.stellar.org/transactions/c4a510e3d307be06ccdb3fb341c7c6fb92ec728857d856b0f62a691963203df1
```

No secrets, tokens, cookies or 0600 file contents are included in this document.

---

## 9. Continuation run — governance baseline configured (2026-12-03 11:47–11:58 UTC)

The two defects recorded in §4 (constructor arity) and §5 (`LedgerEntryResult` decode) were fixed before this continuation. This run made **no source edits and no commits**; it only submitted testnet transactions and read state.

### 9.1 Deployment completion

| Item | Value |
|---|---|
| Optimized WASM upload | tx `b38ac663add33325a71023a3f032ac40622e9a750d6f36fc3b773a13b77ac903`, ledger `6054966`, 2026-12-03 11:47:57 UTC |
| Contract creation (`CreateContractV2`) | tx `392d6625e71a7076b8585c8e84c33d56b0aac068967fd1b57e59401d8f8bcc74`, ledger `6054967`, 2026-12-03 11:48:02 UTC |
| Contract id | `CCV5HVIC3SVMY4777TX5YFKUJC6PAEUZNILUW4Q6Z44G35UEMPZOG4NP` |
| Deployer | `GA6BVNCKMXOBFWMCCCESBEZ2YE57NG3PDP3D42NGYOGHVADL6X2HAWDF` |
| Constructor args | 3 admins, threshold 2, `Rehearsal Security Token`, `RSH`, testnet network id |
| WASM hash (on-chain instance) | `a1915f0366d1c6c43f8cf52a8551e98e91bc05723e27918a97fca4b729496a44` (matches `invest.wasm_hash`) |
| DB state | `deploy_state=2`, `deployed_at=2026-12-03 11:48:04`, `signer_public_key_hex=53f8340fa8388c805cbeead67c37c59b4574ec8082e5088785e302fa1ed01018` |

The deployer account has exactly **one** successful `create_contract` operation (§9.6), so the failed attempts from §4 left no orphan instance.

### 9.2 Step 1 — platform compliance key as trusted issuer (legacy registry)

- Registry: `CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC` (legacy single-admin ABI).
- Signer: `admin1` = registry admin `GCVVNY3XN4UKLQ7AJOP6XUVXLXD33HBQ6Q2KYKSQTO2JGE7JCCY5H6JD`.
- Compliance public key (derived from Vault `eara/platform/compliance-admin`; secret never printed): `GBTEPFEI6NFQJGL7GK2LSCTUB2I2W7LRWOKI5C3FDSMHUENB3WKDA5O6`.
- `add_trusted_issuer(admin=GCVVNY3X…, issuer=GBTEPFEI…)` → tx `56e7e64dac08bda06be32549d055d56151dade4068c1276866d2b0e9bb2592a4`, ledger `6055064`, 2026-12-03 11:56:07 UTC.

Verification after the write:

```text
get_trusted_issuers → ["GCNHXQLKFKSAYBPCVZBTYNNFOZ7ESJOBGSNDPWPFT6HNDDCWPOPSHGFX",
                       "GCVVNY3XN4UKLQ7AJOP6XUVXLXD33HBQ6Q2KYKSQTO2JGE7JCCY5H6JD",
                       "GBTEPFEI6NFQJGL7GK2LSCTUB2I2W7LRWOKI5C3FDSMHUENB3WKDA5O6"]
is_trusted_issuer(GBTEPFEI…) → true
```

### 9.3 Step 2 — Compliant-ID registry on the new token (M-of-N, auto-executing)

Entrypoints discovered with `stellar contract info interface` (not guessed):
`propose_compliance_registry(proposer, new_registry)`, `approve_compliance_registry(approver, proposal_hash)`, `get_compliance_proposal_hash()`, `get_compliance_registry()`.

| Phase | Signer | Tx | Ledger / time | Proposal hash / result |
|---|---|---|---|---|
| Propose | admin 1 `GB3NCL7H…` | `0d9f84da1a8ebe4c5ac8601892cb11f37a5dbcc706929cf888eafef73714a75c` | `6055071` / 11:56:42 UTC | `9d429a5fd44464a23f36c4f47a532781983ad8c4b173f69e3718113ffdb3a584` |
| Approve #2 | admin 2 `GCI3DLIF…` | `8761a0831388e99822cb8dfbfbf8aea7ec66df0ea5d44af60aba43f40a163a65` | `6055074` / 11:56:57 UTC | approval_count = 2 |

The proposal **auto-executed on reaching the threshold** (`maybe_execute_registry_proposal` runs inside propose/approve; no separate execute entrypoint exists). Events in the approve tx: `compliance_proposal_approved` (2) then `compliance_registry_changed` (new registry `CC44C6TF…`, old `void`).

Verified final: `get_compliance_registry → "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC"`, `get_compliance_proposal → null`.

### 9.4 Step 3 — native XLM SAC allowlist (M-of-N, auto-executing)

SAC address derived from the network, not hardcoded:

```python
Asset.native().contract_id(Network.TESTNET_NETWORK_PASSPHRASE)
# → CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC
```

Cross-check: `blockchain.stellar.stellar_utils.STELLAR_NATIVE_SAC_CONTRACT_ID` inside `eara-api` returns the same value.

| Phase | Signer | Tx | Ledger / time | Proposal hash / result |
|---|---|---|---|---|
| Propose add | admin 1 `GB3NCL7H…` | `b9db57579bd51aa2d5faabb8d32b70fee7e828c3f28c4a0bd29533ae0e71274c` | `6055079` / 11:57:22 UTC | `9a23a8a6a2cc7b4e217dd94910cb4b6ba1eda57631fecfd6b7e5d6b3796c3aa5` |
| Approve #2 | admin 2 `GCI3DLIF…` | `93393af1379d547abd90d5ee44c9405b0b3f1ae45b30df78de6c100cf44a2a83` | `6055081` / 11:57:32 UTC | approval_count = 2 |

Auto-executed at threshold: `payment_token_proposal_approved` (2) then `payment_token_allowed` (SAC). Verified final: `get_payment_tokens → ["CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC"]`, `get_payment_token_proposal → null`.

### 9.5 Step 4 — signer rotation (2-of-3 approved, NOT executed)

New signer: `53f8340fa8388c805cbeead67c37c59b4574ec8082e5088785e302fa1ed01018` = `GBJ7QNAPVA4IZAC4X3VNM7BXYWNUK5HMQCBOKCEHQXRQF6Q62AIBQMMH` (invest 4 Vault signer).

| Phase | Signer | Tx | Ledger / time | Result |
|---|---|---|---|---|
| Propose | admin 1 `GB3NCL7H…` | `d1f3873cbcda89076beda78de66d648ba5865749edaddbd826e7a69d73d474be` | `6055084` / 11:57:47 UTC | proposal hash `3833c3bf423f52281fe5d9d57d2ab284f7b86ab0cb42c998bee9cd6cdf77d4be` |
| Approve #2 | admin 2 `GCI3DLIF…` | `d29652120dcc79a46d6e172f31636af44165302ff626edd10c30189cf142c071` | `6055086` / 11:57:57 UTC | approval_count = 2 |

Unlike the registry and payment-token proposals, signer rotation **does not auto-execute**. Current on-chain proposal:

```json
{"approvals":["GB3NCL7H…","GCI3DLIF…"],"threshold_snapshot":2,"committee_epoch":1,
 "new_signer":"53f8340f…1018","execute_after":1796558267,"expires_at":1796903867}
```

| Window | Unix | UTC |
|---|---|---|
| `execute_after` | `1796558267` | **2026-12-06 11:57:47 UTC** |
| `expires_at` | `1796903867` | **2026-12-10 11:57:47 UTC** |

`get_signer_key()` is still `null`: the key only changes on `execute_signer_rotation(caller, proposal_hash)` inside the window, called by any admin, with the same hash `3833c3bf…77d4be`. Do not execute before 2026-12-06 11:57:47 UTC; after 2026-12-10 11:57:47 UTC the proposal is unusable and must be re-proposed.

### 9.6 Step 5 — final on-chain state

| Check | Result |
|---|---|
| `get_compliance_registry()` | `CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC` |
| `get_payment_tokens()` | `["CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC"]` |
| `get_signer_key()` | `null` (rotation pending) |
| `get_signer_rotation_hash()` | `3833c3bf423f52281fe5d9d57d2ab284f7b86ab0cb42c998bee9cd6cdf77d4be` |
| `is_paused()` | `false` |
| `get_threshold()` | `2` |
| `get_admins()` | `GB3NCL7H…`, `GCI3DLIF…`, `GBMCDX33…` (3 admins) |
| `get_governance_timelock()` | `259200` s (72 h) |
| `get_min_compliance_level()` | `1` |
| Pending registry / payment proposals | none (both auto-executed and cleared) |

Duplicates:

- DB: invest 4 is a single row with a single contract address; `GROUP BY contract_address HAVING COUNT(*) > 1` returns nothing; no duplicate `slug`.
- Chain: the deployer account has exactly one successful `create_contract` op (`392d6625…`, ledger `6054967`) and two `upload_contract_wasm` ops (one failed in §4, one successful `b38ac663…`). No second instance exists for invest 4.
- Invest 4 rows: one phase (`rehearsal-phase-1`) and one payment-token row (`XLM` / `native` / 7 decimals).

### 9.7 What remains

1. **Timelock**: execute the signer rotation at/after **2026-12-06 11:57:47 UTC** and before **2026-12-10 11:57:47 UTC**, then verify `get_signer_key() == 53f8340f…1018`.
2. Not attempted in this run (out of scope): investor creation, wallet binding, KYC approval, pending fiat order. The compliance issuer is now trusted, so `ensure_platform_issuer_trusted()` no longer blocks KYC on this registry.
3. Relayer: `GASDBQZ…` is funded; no further action taken here.

### 9.8 Reproduce / inspect (continuation)

```bash
C=CCV5HVIC3SVMY4777TX5YFKUJC6PAEUZNILUW4Q6Z44G35UEMPZOG4NP
R=CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC
stellar contract invoke --id $C --network testnet --source-account GCVVNY3XN4UKLQ7AJOP6XUVXLXD33HBQ6Q2KYKSQTO2JGE7JCCY5H6JD -- get_compliance_registry
stellar contract invoke --id $C --network testnet --source-account GCVVNY3XN4UKLQ7AJOP6XUVXLXD33HBQ6Q2KYKSQTO2JGE7JCCY5H6JD -- get_payment_tokens
stellar contract invoke --id $C --network testnet --source-account GCVVNY3XN4UKLQ7AJOP6XUVXLXD33HBQ6Q2KYKSQTO2JGE7JCCY5H6JD -- get_signer_rotation_proposal
stellar contract invoke --id $R --network testnet --source-account GCVVNY3XN4UKLQ7AJOP6XUVXLXD33HBQ6Q2KYKSQTO2JGE7JCCY5H6JD -- is_trusted_issuer --issuer GBTEPFEI6NFQJGL7GK2LSCTUB2I2W7LRWOKI5C3FDSMHUENB3WKDA5O6
```

No secret keys, seeds, tokens or cookies are included in this section.

---

## 10. Continuation run — investor, wallet binding, KYC, pending fiat order (2026-12-03 12:02–12:08 UTC)

This run made **no source edits and no commits**. The pre-existing uncommitted changes were left untouched. The stack stayed healthy (`eara-api`, `eara-mysql`, `eara-vault`). Invest 4 and `CCV5HVIC…` are unchanged; **no fiat order was approved and no token was minted**.

### 10.1 Disposable investor wallet

| Role | Address | Notes |
|---|---|---|
| Investor (final, active) | `GDAFCCSUHUVLOTCO74UK5POMKMY7EADCWWW3LY3TAACJEOJHHG6WPYQC` | Generated for this run; friendbot-funded with 10,000 XLM (tx `f21c8fcddc1f0a932e5107d962b50c9db476a520e8eadcf5080e6ca88f9b41f1`, HTTP 200). Secret in `/home/ivan/.config/eara/testnet-keys/investor1.secret` (0600), not reproduced here. |
| Temporary rebind-test wallet | `GARIV2YGQLMVBTMJSH5WYYAKLSZUF4TF5YQMTI5COR4RSA42AERJT34N` | Unfunded. Used only to exercise `wallet_rebind`; now inactive (moved to history). Secret in `…/testnet-keys/investor1-temp.secret` (0600), not reproduced here. |

No admin wallet was reused.

### 10.2 Investor registration and profile

- `POST /v1/public/login/create_user` (form: fictitious `investor.rehearsal.20261203@example.test`, `language=es`, password from a 0600 file) → HTTP 200, body **`{}`**.
  **Defect:** the endpoint returns the ORM object and it serializes to an empty object, so the response carries **no user and no id** (see §10.7-1). The row was created regardless.
- DB: `users.id=1`, `is_active=1`, `kyc_valid=0`, `user_type=0`.
- `POST /v1/public/login/access_token` (no `scope`, so the investor namespace) → HTTP 200, `user_id=1`, bearer access token + refresh/CSRF cookies. **Investor login works.**
- `PUT /v1/private/users/1` with `user_type=0`, `country=ES`, `nationality=ES` and fictitious personal data → HTTP 200. `users_data_physical_person` row created with `country=ES`.

### 10.3 Wallet binding and rebind invariant

Challenge payload is canonical `eara-stellar|1|<wallet>|nonce|issued_at|expires_at` (158 bytes); the signature is the raw Ed25519 signature over exactly the returned `message`, hex-encoded (128 chars).

| Event | Wallet | Result |
|---|---|---|
| Initial bind (12:03:39) | `GDAFCCSU…` | HTTP 200 `rebound=false`, `kyc_valid=0`, `token_version=1`. `wallet_binding` has one row; `wallet_binding_history` empty; old access token → 401 (sessions revoked). |
| Rebind after KYC (12:07:19) | `GARIV2YG…` | HTTP 200 `rebound=true`, **`kyc_valid` 1 → 0**, `token_version=3`. Active row = temp wallet; history row 1 = `GDAFCCSU…`, reason `wallet_rebind`. |
| Rebind back (12:07:28) | `GDAFCCSU…` | HTTP 200 `rebound=true`, `kyc_valid=0`, `token_version=4`. Active row = `GDAFCCSU…`; history rows = 2. |
| Re-approve KYC | — | `kyc_valid=1`, `token_version=5` (see §10.4). |

Invariant verified: exactly **one** `wallet_binding` row for the user at every point; replaced wallets move to `wallet_binding_history`. The reset path was proven with the controlled rebind above (a brand-new user starts at `kyc_valid=0`, so the first bind could not show a decrease).

### 10.4 KYC upload, approval and on-chain compliance

- `PUT /v1/private/users/upload_kyc_images/1` with a base64 data URL of a 498-byte minimal PDF (single page, text `TEST DOCUMENT - NOT A REAL ID`; not a real identity document) → HTTP 200. DB: `users_data_documents.id=1`, `file_type=3` (DNI front), `document_type=pdf`, storage key `kyc/1/3fed8f0489d35eabc9655058876fcd26.kyc`; `users.kyc_valid=2` (awaiting review). The stored file is Vault-Transit-encrypted (`sha256` of the ciphertext `234acc64a1c7dfecf9a75a939b65dee5a20db2dfe3451ffb9cba7b82f523f0ef`; source PDF `sha256` `adb28861e8e7487900f7bfe40d1670093790820ddafda9c0b8ca98f43d5ad405`).
- Admin `PUT /v1/private/users/update_kyc_status/1` `type_validate=1` → HTTP 200, twice:
  - first approval: tx `168df6dd1422dd59bea1cd227c0ff96b506e1d23899696e81cd1c8bf143567a1`, ledger `6055167`, 12:04:42 UTC;
  - re-approval after the rebind test: tx `3843579eda348af4530d12fd93af04efdd1f7f775771447e7573aaf854c25f9b`, ledger `6055202`, 12:07:37 UTC.

On-chain record read after re-approval (registry `CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC`):

```text
record keys            = ["country_code", "expires_at", "issuer", "level", "status"]
status                 = Verified (SCV_VEC [Symbol("Verified")])
level                  = 1
country_code           = ES
issuer                 = GBTEPFEI6NFQJGL7GK2LSCTUB2I2W7LRWOKI5C3FDSMHUENB3WKDA5O6
expires_at             = 1827835652 (2027-12-03 12:07:32 UTC)
is_compliant(wallet)   = true
check_compliance_with_country(wallet, 1) = true
```

Final DB state: `users.kyc_valid=1`, `users.wallet_address=GDAFCCSU…`.

### 10.5 Fiat order (`pending_payment`, proof attached, not approved)

- `POST /v1/private/marketplace/buy_tokens` (`invest_id=4`, `num_tokens=1`, `type_buy=1`) → HTTP 200.

| Field | Value |
|---|---|
| `order_id` | `1e2818a4-661b-46dd-8989-4983981cb1db` |
| `status` | `pending_payment` |
| `kind` | `fiat` |
| `amount` | 1 token |
| `unit_price` | `96382291` (minor units, 7 dp) |
| `total_payment` | `96382291` = 9.6382291 XLM |
| `payment_token` | `native` |
| `treasury_address` | `GASDBQZGTIWE7AZ2DZCSM3HFXHAHBOEC7O4EXBIDTQTLZBWH3MFFHNRC` |
| `contract_address` | `CCV5HVIC3SVMY4777TX5YFKUJC6PAEUZNILUW4Q6Z44G35UEMPZOG4NP` |
| `network` / `phase` / `country` | `testnet` / `rehearsal-phase-1` / `ES` |
| `wallet_address` | `GDAFCCSU…` (matches the current binding) |
| `date_created` / `date_modified` | 12:06:05 / 12:06:09 UTC |

- `POST /v1/private/marketplace/buy_tokens/1e2818a4…/proof` with the same minimal PDF → HTTP 200 `proof_uploaded=true`. Stored at `private/upload_files/earastellar/payment_proofs/1e2818a4-661b-46dd-8989-4983981cb1db/proof_487804658414_618590014503.pdf`, `sha256=adb28861…5ad405` (identical to the uploaded test file).
- `GET /v1/private/marketplace/buy_tokens/1e2818a4…` → `status=pending_payment`, `proof_uploaded=true`, `verified_at=null`, `receipt_status=null`, `credited=false`.
- Quota: `invest_phase_quota` for invest 4 went `1000 → 999`. **No `approve` call was made.**

### 10.6 Negative checks

| Check | Result |
|---|---|
| `custodial_position` rows | `0` |
| `payment_receipt` rows | `0` |
| Token `total_supply` | `0` |
| Token `balance(investor wallet)` | `0` |
| Token `balance(relayer)` | `0` |
| `get_signer_key()` | `SCV_VOID` / null (rotation still pending) |
| `get_signer_rotation_hash()` | `3833c3bf…77d4be` (unchanged) |

### 10.7 Defects found in this run

1. **`POST /v1/public/login/create_user` returns `{}`.** It returns the SQLAlchemy object, which FastAPI serializes to an empty JSON object, so the caller never receives the created user or its id. Registration still persists the row (login then works with `user_id=1`). Frontends that key off the response cannot use it.
2. **Wallet binding challenges fail intermittently on timestamp rounding.** `create_challenge` returns `issued_at`/`expires_at` floored to whole seconds (`_timestamp`), but the values are stored in MySQL `DATETIME(0)`, which **rounds** fractional seconds. When the request lands at ≥ .5 s, the stored value is one second later than the returned one; `bind_wallet` compares them and rejects with `409 challenge_does_not_match_this_binding`. Evidence: challenge `id=1` stored `2026-12-03 12:02:58` while the response carried epoch `1796299377` (`12:02:57`). Observed once succeeding, then **8 consecutive 409s** when the retry loop ran inside an unfavorable sub-second window, then success when the challenge was issued just after a second boundary. Suggested fix: persist the canonical integer timestamps (or truncate to whole seconds before insert and return the stored values).
3. **`get_compliance_record` cannot parse the current record.** It reads `values["status"].u32`, but the contract returns `SCV_VEC [Symbol("Verified")]`; every call raises `ValueError("unparseable compliance record")`. This is not cosmetic: `assert_wallet_compliance` calls it whenever `expected_country` is set, and `signed_mint` passes `expected_country=order.country`. Direct read-only call for user 1 returned **HTTP 503 `server.Compliance registry unavailable`** despite both `is_compliant` and `check_compliance_with_country` being `true`. **This will block the post-timelock mint**, and it must be fixed first. The parser also assumes an `epoch` key; this registry's record has only the five keys listed in §10.4.
4. Minor: failed binds leave unconsumed `wallet_binding_challenge` rows until they expire (no cleanup observed). Low risk; noted only for completeness.

### 10.8 What remains after the timelock

1. Fix §10.7-3 before any mint; §10.7-2 only affects new bindings, not this user.
2. Execute the signer rotation at/after **2026-12-06 11:57:47 UTC** and before **2026-12-10 11:57:47 UTC**, hash `3833c3bf423f52281fe5d9d57d2ab284f7b86ab0cb42c998bee9cd6cdf77d4be`, then verify `get_signer_key() == 53f8340f…1018`.
3. Only then approve order `1e2818a4-661b-46dd-8989-4983981cb1db` and verify the mint, receipt and custody rows. Until §10.7-3 is fixed, approval/mint is expected to fail with 503.
4. The order stays `pending_payment` with its proof; it was deliberately not approved.

### 10.9 Reproduce / inspect (this run)

```bash
# DB
docker exec eara-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e \
 "SELECT id,email,kyc_valid,wallet_address,token_version FROM apitoken.users WHERE id=1;
  SELECT wallet_address FROM apitoken.wallet_binding WHERE user_id=1;
  SELECT status,amount,unit_price,total_payment,country FROM apitoken.invest_order;
  SELECT COUNT(*) FROM apitoken.custodial_position; SELECT COUNT(*) FROM apitoken.payment_receipt;"'

# On-chain
R=CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC
W=GDAFCCSUHUVLOTCO74UK5POMKMY7EADCWWW3LY3TAACJEOJHHG6WPYQC
stellar contract invoke --id $R --network testnet --source-account $W -- is_compliant --user $W --min_level 1
stellar contract invoke --id $R --network testnet --source-account $W -- get_compliance --user $W
# compliance approval transactions
# https://horizon-testnet.stellar.org/transactions/168df6dd1422dd59bea1cd227c0ff96b506e1d23899696e81cd1c8bf143567a1
# https://horizon-testnet.stellar.org/transactions/3843579eda348af4530d12fd93af04efdd1f7f775771447e7573aaf854c25f9b
```

No secret keys, seeds, passwords, bearer tokens or cookies are included in this section. The two wallet secrets exist only in 0600 files under `/home/ivan/.config/eara/testnet-keys/`.
