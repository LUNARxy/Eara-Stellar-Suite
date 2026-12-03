# Security audit triage — Medium/Low observations

| Field | Value |
|---|---|
| Date | 2026-12-03 |
| Change | `openspec/changes/security-hardening`, task 15.1 |
| Source audit | `.context/audits/security-audit-2026-11-30.md` (commit `e048a1d`) |
| Scope | Every medium and low observation in audit section 7: `M-01`…`M-23`, `L-01`…`L-10` (33 items) |
| Method | Re-check of each observation against the current working tree. Dispositions rest on the code as it is now, not on the audit report's wording. The four investor-frontend items that were deferred in the first pass were re-checked after their fixes landed; no contract, backend or Docker code changed for this triage. |
| Result | 33 of 33 dispositioned: 25 `fixed`, 8 `mitigated`, 0 `deferred`, 0 `accepted`, 0 `not_applicable`. The four former deferrals (M-01, M-02, M-05, M-06) are now `fixed`; section 5 records the exit criteria that closed them. |

## 1. Disposition legend

| Disposition | Meaning |
|---|---|
| `fixed` | The defect the observation describes is gone from the current code, and a test, migration or document pins the new behaviour. |
| `mitigated` | The specific defect is neutralised or bounded by another control (server authority, bound, allowlist), but a residual remains. The residual is stated in the note. |
| `deferred` | The defect is real and present. Not fixed by this change; an owner and exit criteria are recorded in section 5. |
| `accepted` | Deliberately retained with a documented justification. Not used in this triage. |
| `not_applicable` | The observation does not describe a defect, or the code it names no longer exists. Not used in this triage. |

## 2. Counts

| Severity | fixed | mitigated | accepted | deferred | not_applicable | total |
|---|---|---|---|---|---|---|
| Medium | 17 | 2 | 0 | 0 | 0 | 23 |
| Low | 8 | 2 | 0 | 0 | 0 | 10 |
| **Total** | **25** | **8** | **0** | **0** | **0** | **33** |

## 3. Medium observations

| ID | Severity | Observation | Disposition | Evidence | Owner / note |
|---|---|---|---|---|---|
| M-01 | Medium | `PaymentView` does not compare `sigData` with the requested order | `fixed` | `superWebStellar/src/views/dashboard/PaymentView.vue:556-571` reads `sigResponse.data`, fetches the order (`ContractDataService.ts:51`) and calls `assertSignatureMatchesOrder` before `mintWithToken`; `superWebStellar/src/services/stellar/purchaseAuthorization.ts:22-32` pins the nine `user_mint_with_token` arguments and `:179-240` compares order id, contract, caller, amount, total, treasury, network and payment token against the order and the displayed form, refusing an expired quote. Tests: `superWebStellar/tests/purchaseAuthorization.test.ts::refuses a substituted contract`, `::refuses a different token amount`, `::refuses a different total payment`, `::refuses another wallet, treasury, network or order`, `::refuses a payment token that does not match a non-native order`, `::refuses an expired authorization` | — |
| M-02 | Medium | UI marks the mint confirmed before on-chain completion | `fixed` | `superWebStellar/src/views/dashboard/PaymentView.vue:577-592` only reports "confirmed" after `completePurchase` resolves; `superWebStellar/src/services/stellar/StellarService.ts:257-347` returns `status: 'pending'` (`:345`) and `:356-360` exposes `waitForMintSuccess`; `superWebStellar/src/services/purchaseConfirmation.ts:89-124` waits for on-chain `SUCCESS`, posts `POST /buy_tokens/{order_id}/confirm` and polls `GET /buy_tokens/{order_id}` until `credited` is true; `ContractDataService.ts:60` is the confirm call. Tests: `superWebStellar/tests/purchaseConfirmation.test.ts::never confirms when the transaction did not reach SUCCESS`, `::confirms after SUCCESS and polls until the receipt is credited`, `::keeps polling while the receipt exists but is not credited`, `::times out instead of reporting a pending order as confirmed`, `::fails visibly when the backend reports a failed receipt` | — |
| M-03 | Medium | KYC client defaults fail open | `mitigated` | Client: `PaymentView.vue:199` (`kyc_valid = 1` default) and `superWebStellar/src/functions.ts:159-178` (no `catch`). Server is authoritative: `signed_mint.py:278-280` calls `compliance.py:138-195`, which re-reads the registry, compares country and fails closed with 503 on lookup error; `kyc_valid` is documented as a cache only (`compliance.py:147-151`) | Residual: on a KYC lookup error the investor still sees the buy button, and the mint is then refused server-side. No value can move. |
| M-04 | Medium | Administrator deployment has insufficient address and summary validation | `mitigated` | Client `superWebAdminStellar/src/views/DeployContractView.vue:168-174` (count, duplicates, threshold) and `:85-90` (network/admins/threshold summary). Backend `apitokenStellar/api/v1/services/deployment.py:403-415` maps a bad constructor set to 400; `blockchain/stellar/stellar_deploy.py:101-106,121` enforces 3–10 unique admins, threshold bounds and `scval.to_address` per admin | Residual: the client does not validate each address as StrKey locally, so a typo costs one round-trip; the operation cannot create a contract with an invalid admin. |
| M-05 | Medium | API errors are rendered with `innerHTML` in both apps | `fixed` | Admin fixed earlier: `superWebAdminStellar/src/functions.ts:22-29` uses `textContent`. Investor fixed: `superWebStellar/src/functions.ts:5` imports the helpers from `src/services/domText.ts`, and `:27-29` writes the header and body with `setText` (`domText.ts:12-17`, `textContent` only); `resetElement` (`domText.ts:26-32`) replaces the `outerHTML` self-assign. No `innerHTML`/`outerHTML` assignment remains in `superWebStellar/src` (the only hit is the explanatory comment at `domText.ts:4`). Tests: `superWebStellar/tests/xss.test.ts::writes markup as text and creates no element`, `::never assigns innerHTML or outerHTML`, `::never inserts HTML strings or writes a document` | — |
| M-06 | Medium | External links lack scheme and `rel` validation | `fixed` | `superWebStellar/src/services/safeUrl.ts:14-36` and `superWebAdminStellar/src/services/safeUrl.ts:14-36` accept only absolute `http:`/`https:` URLs and export `SAFE_EXTERNAL_REL = 'noopener noreferrer'`; `superWebStellar/src/views/InvestDetailView.vue:282,291,317,361` and `superWebAdminStellar/src/views/InvestProjectsDetailView.vue:302,311,336,385` render `safeExternalUrl(...)` with `rel="noopener noreferrer"` on every `target="_blank"`. Tests: `superWebStellar/tests/externalLinks.test.ts::refuses javascript:, data:, vbscript: and file: URLs`, `::exposes the rel required on new tabs`, `::investor app validates the scheme and drops the opener`, `::admin app validates the scheme and drops the opener` (the same suite runs in `superWebAdminStellar/tests/externalLinks.test.ts`) | — |
| M-07 | Medium | Logout leaves sensitive persisted state | `mitigated` | `superWebStellar/src/store.ts:24-30` persists only `csrf_token` and `locale`; `:56-62` clears token, CSRF, user id and expiry. `superWebAdminStellar/src/store.ts:24-29` persists only `csrf_token`; `:43-47` clears the session. Both purge legacy `token`/`token_refresh` keys at boot (`:9-21`) | Residual: `kyc_valid` (`superWebStellar/src/store.ts:39`) and `current_wallet` (`:37`, admin `:34`) are not reset on logout, but they are memory-only and die on reload. No credential survives logout. |
| M-08 | Medium | Administrator signer hex validation checks length only | `fixed` | `superWebAdminStellar/src/services/stellar/LunarxyAdminService.ts:91-95` rejects anything that is not exactly 64 lower-case hex characters before building the `BytesN<32>`, and `:65-69` does the same for proposal hashes | — |
| M-09 | Medium | Investor allowance remains if the second payment step fails | `mitigated` | `superWebStellar/src/services/stellar/StellarService.ts:276-291` approves the exact `paymentAmount` (not unlimited) for `latestLedger + 500`, and the spender is the LunarXY contract, which pulls exactly `total_payment` (`lunarxy-token/src/contract.rs:636-655`) | Residual: a residue stays visible until the ~42-minute expiry. No reset flow exists; the exposure is bounded and non-transferable. |
| M-10 | Medium | Administrator KYC blockchain/backend update is non-atomic | `mitigated` | Approval now writes the registry from the backend before touching the row: `apitokenStellar/api/v1/endpoints/private/users.py:639-657` calls `services/compliance.py:82-126`, which raises and aborts the update if the chain write fails; `set_compliance` is an upsert, so a retry is safe | Residual: the rejection path is still ordered by the client (`superWebAdminStellar/src/components/ProfileKYC.vue:230-248`), where a backend failure leaves the wallet revoked on chain but the DB flag unchanged - fail-closed on the authoritative side. |
| M-11 | Medium | CORS configuration permits credentials too broadly | `fixed` | `apitokenStellar/main.py:63-75` uses an exact `CORS_ALLOWED_ORIGINS` list, `allow_credentials` only when the list is non-empty, and minimal methods/headers. Verified by `apitokenStellar/tests/test_transport_hardening.py:123-165,229-250` (no `*`, unknown origin gets no approval) | — |
| M-12 | Medium | No rate limit or reset protection on public authentication | `fixed` | `apitokenStellar/api/v1/endpoints/public/public_login.py:194-195` (login guard), `:368-371` (registration), `:432-433` (reset request), `:473-475` (reset confirm), all through `api/v1/services/rate_limit.py`; second layer in `docker/proxy/nginx.conf:27-29,99-111` (`limit_req` + 429) | — |
| M-13 | Medium | KYC file encryption, permissions and retention unclear | `fixed` | `apitokenStellar/api/v1/services/kyc_storage.py:101-355` (Vault Transit data key, AES-GCM per file, `chmod 0o700`, `retention_until` sidecar), `services/kyc_retention.py:68-160` (purge + legacy migration), `services/kyc_backup.py:1-216` (encrypted archive), `docs/kyc-protection.md`, `docker-compose.prod.yml:179-181` | — |
| M-14 | Medium | Portfolio may expose other users' activity by `invest_id` | `fixed` | `apitokenStellar/api/v1/endpoints/private/portfolio.py:93-112` forces `owner_id = current_user.id` for investors; administrative reads moved to `/admin/user/{user_id}` with `require_invest_access` (`:131-163`). Verified by `apitokenStellar/tests/test_access_control.py:511-585` | — |
| M-15 | Medium | Arbitrary transaction wait can tie up workers | `fixed` | The unbounded `GET /check_transaction` is retired with 410 (`apitokenStellar/api/v1/endpoints/private/tokens.py:174-199`); confirmation is `POST /buy_tokens/{order_id}/confirm` returning 202 and running in `BackgroundTasks` (`marketplace.py:520-583`) with a 5 s per-attempt timeout (`services/confirmations.py:51,377`) | — |
| M-16 | Medium | Containers run with broad privileges, reload tooling and no limits | `mitigated` | Production stack: `docker-compose.prod.yml:33-41` (`read_only`, `tmpfs`, `cap_drop: ALL`, `no-new-privileges`, `pids_limit`), `:155-200` (mem/cpu limits, secret file, no bind mounts), `docker/backend.prod.Dockerfile`. Development `docker-compose.yml` keeps reload and bind mounts deliberately and binds Vault/MySQL to loopback (`docker-compose.prod.yml:1-6`) | Residual: the dev stack is still privileged by design; it must never be the deployment path. `docs/production-containers.md`. |
| M-17 | Medium | Numeric precision and range controls incomplete | `fixed` | Integer minor units with `CHECK` constraints: `apitokenStellar/api/v1/models/models_user.py:220-247` (`price_token`, `value`, `fees` as `BigInteger`, `>= 0`, currency enum), `models_security.py:46-127,420` (`amount > 0`, `total_payment > 0`, `balance >= 0`), profit arithmetic in `api/v1/endpoints/private/invest_profits.py:190-247`; migration `alembic/versions/e6b3c9d2a4f8_money_minor_units_and_wallet_balance.py` | — |
| M-18 | Medium | Governance invariants are not revalidated at execution | `fixed` | `stellar_contracts/contracts/lunarxy-token/src/admin.rs:105-110` (`require_committee_current`), `:216-270` and every `execute_*` re-check state, threshold snapshot, target and preconditions; `test.rs:3701` proves a frozen precondition is re-read at execution | — |
| M-19 | Medium | Upgrade has no timelock or deadline and can retain stale approvals | `fixed` | `stellar_contracts/contracts/lunarxy-token/src/upgrade.rs:26-142` (timelock, `execute_after`, `expires_at`, threshold snapshot, committee epoch, WASM-hash check); `storage_types.rs:47-49` (`PROPOSAL_VALIDITY`); `test.rs:3413` (stale hash) and `test.rs:3767` (expired proposal) | — |
| M-20 | Medium | Pause coverage incomplete for mint, burn and approve | `fixed` | `stellar_contracts/contracts/lunarxy-token/src/contract.rs:258-346` (`check_not_paused` in `burn`, `burn_from`, `transfer`, `transfer_from`, `approve`) and `:591,606` (`user_mint`, `user_mint_with_token`). Tests: `test.rs:554,568,956,1436,2706,3844,3860`, plus `3874` (governance stays available) and `3894` (recovery burn) | — |
| M-21 | Medium | Signer rotation emits no event | `fixed` | `stellar_contracts/contracts/lunarxy-token/src/signer.rs:181` emits `signer_key_rotated`; struct and publisher in `event.rs:87,477-486`; `test.rs:3549` pins old/new signer, proposal id, approvals, effective time and WASM hash | — |
| M-22 | Medium | Contract trusts an arbitrary `payment_token` transfer | `fixed` | `stellar_contracts/contracts/lunarxy-token/src/contract.rs:628-655` rejects an unlisted token (`payment.rs:25-35`) before the transfer and requires the treasury delta to equal `total_payment` exactly; the preimage pins token and treasury (`:613-626`) | — |
| M-23 | Medium | Backend administrator scope is global unless intended | `fixed` | `apitokenStellar/api/v1/services/access.py:1-146` (persisted `admin_invest_scope`, default deny, `superadmin` vs `project_admin`, denial audited as 404); verified by `apitokenStellar/tests/test_access_control.py:232-478`; documented in `docs/access-control.md` | — |

## 4. Low observations

| ID | Severity | Observation | Disposition | Evidence | Owner / note |
|---|---|---|---|---|---|
| L-01 | Low | Constructor/nonce TTL extension needs review | `fixed` | `stellar_contracts/contracts/lunarxy-token/src/storage_types.rs:15-27` (`NONCE_BUMP_AMOUNT` = 30-day operational window + maximum quote validity) plus the constructor bump; `test.rs:4091` (instance TTL), `4101` (nonce covers quote validity), `4154` (archived/restored nonce cannot replay) | — |
| L-02 | Low | `add_admin` maximum of 10 needs to be confirmed and documented | `fixed` | `storage_types.rs:36-40` (`MIN_ADMINS = 3`, `MAX_ADMINS = 10`, shared by constructor, proposal and execution); `docs/deployment-lifecycle.md:94`; boundary tests `test.rs:4214` (eleven admins rejected) and `4232` (maximum accepted) | Intentional governance bound, now documented. |
| L-03 | Low | `simple-token` exposes administrator minting and lacks events | `mitigated` | `stellar_contracts/scripts/production-contracts.txt:1-11` (allowlist excludes it), `scripts/lib/production-contracts.sh` refuses it, `contracts/simple-token/README.md` records the missing controls and the five conditions for product use, `contracts/simple-token/src/test.rs` fails if the listing changes | Owner: Contracts. Test fixture only, never deployed by a production script; the code is not hardened because it is out of the production path. |
| L-04 | Low | Signature console logging and nonce-zero fallback | `fixed` | No `console.*` remains in `superWebStellar/src` (only commented lines, e.g. `PaymentView.vue:259`); diagnostics go through the redacting `src/services/logger.ts`; nonce reads fail closed after bounded retries with 503 (`apitokenStellar/api/v1/services/signed_mint.py:80-107,282-288`) instead of defaulting to zero | — |
| L-05 | Low | Detailed validation errors may disclose internal structure | `mitigated` | `apitokenStellar/api/v1/error_envelope.py:57-117` builds `error_code`/`message`/`request_id`/`fields` from fixed keys, field *names* only, and scrubs submitted values; `main.py:90-108` and the validation handler use it; `tests/test_error_envelope.py` | Residual: an `HTTPException` detail string is still echoed by design (`error_envelope.py:71-75`), so the convention that details are `server.*` translation keys is a code-review rule, not an enforced one. |
| L-06 | Low | Child CRUD may not verify parent linkage | `fixed` | `apitokenStellar/api/v1/services/access.py:117-146` plus parent-scoped lookups; negative tests `apitokenStellar/tests/test_access_control.py:593` (foreign parent 404), `624` (cross-parent mutation refused), `659,673` (orphan create refused) | — |
| L-07 | Low | `status_code` typo at `invest_phases.py:182` | `fixed` | No `status_de` remains in `apitokenStellar/` except the regression test's docstring (`tests/test_invest_phases_status.py:3`); the file's line 182 is now `db.commit()`; `tests/test_invest_phases_status.py` asserts 404 for a missing invest and 400 for inverted dates | — |
| L-08 | Low | API path parameters not consistently URL-encoded | `fixed` | `superWebStellar/src/services/apiPath.ts:1-60` and `superWebAdminStellar/src/services/apiPath.ts` (format guard, encoding, structured `params`); every `src/services` call uses them; `tests/apiClient.test.ts` in both apps | — |
| L-09 | Low | Administrator HTTP client lacks a response guard | `fixed` | `superWebAdminStellar/src/services/Http-common.ts:154-200` normalises every non-2xx and network failure through `normalizeApiError` (`src/services/apiError.ts`) and guards a missing `err.response.config` at `:167-170`; seven-case coverage in `tests/apiError.test.ts` | — |
| L-10 | Low | Seed/support scripts may log seed material or use `eval` | `fixed` | No `eval`/`exec` in `apitokenStellar/docker/`; `docker/seed_admin.py:34-72` requires external credentials, rejects weak or default passwords and prints only the username; `docker/seed_vault.py:66-147` prints labels and public addresses only; script hygiene is covered by `tests/test_deploy_scripts.py:214-262,349-425` | Scripts were read, not executed, as the audit required. |

## 5. Formerly deferred observations — all four are fixed

No observation is deferred as of 2026-12-03. The four rows below were deferred when this triage was
first written; the investor frontend then landed the changes that meet their exit criteria. They are kept
with the criterion that closed them so the earlier disposition stays auditable.

| ID | Owner | Exit criterion (met) | Evidence |
|---|---|---|---|
| M-01 | Investor Frontend (`superWebStellar`) | `PaymentView` compares `amount`, `total_payment`, `contract`, `payment_token` and `treasury` from `sigData` with the requested order and refuses the flow on any mismatch, before the approve step. `quote_id` has no counterpart in the order payload (the quote carries the `order_id`), so the client checks its format and the contract enforces single use and expiry | `superWebStellar/src/services/stellar/purchaseAuthorization.ts` (`buildUserMintArguments`, `assertSignatureMatchesOrder`); called from `PaymentView.vue:565-571`; `tests/purchaseAuthorization.test.ts` |
| M-02 | Investor Frontend (`superWebStellar`) | The client calls `POST /v1/private/marketplace/buy_tokens/{order_id}/confirm` with the hash, reports the order as still pending on timeout, and only shows success after the order reaches `confirmed` | `superWebStellar/src/services/purchaseConfirmation.ts` (`completePurchase`); `StellarService.ts:257-360` (`pending` + `waitForMintSuccess`); `PaymentView.vue:577-592`; `tests/purchaseConfirmation.test.ts` |
| M-05 | Investor Frontend (`superWebStellar`) | `showAlert`, `showAlertError` and `showAlertLoading` use `textContent` (or nodes built with `createTextNode`), matching `superWebAdminStellar/src/functions.ts:22-29` | `superWebStellar/src/services/domText.ts` (`setText`, `resetElement`, `appendIcon`); `functions.ts:5,27-29`; `tests/xss.test.ts` |
| M-06 | Both frontends | A shared link helper accepts only `http(s)`/`mailto`, and every `target="_blank"` anchor carries `rel="noopener noreferrer"`, in both `InvestDetailView.vue` and `InvestProjectsDetailView.vue` | `src/services/safeUrl.ts` in both apps (`http:`/`https:` allowlist, `SAFE_EXTERNAL_REL`); both views; `tests/externalLinks.test.ts` in both apps |

The M-06 exit criterion asked for `http(s)`/`mailto`. The helper allows `http(s)` only and hides a
`mailto:` link. That is stricter than the criterion, so the criterion is met; the difference is recorded
here rather than silently ignored.

## 6. Post-fix verification

The observations were dispositioned from source first. After the investor frontend changed, the suites
were run again. This section records what was executed and what still cannot be executed from this
session.

1. Full regression, 2026-12-03: `make verify` is green.
   - Contracts: 244 tests — 56 `compliant-id`, 177 `lunarxy-token`, 11 `simple-token`.
   - Backend: `uv run pytest` → 416 passed, 1 skipped.
   - Frontend units: `superWebAdminStellar` 196 passed, `superWebStellar` 154 passed.
2. `openspec instructions apply --change security-hardening --json` was not run in this review. The
   change artifacts (`tasks.md`, `design.md`, `.openspec.yaml`) and the change specs were read directly.
3. M-01 and M-02 are covered by unit tests of the binding (`tests/purchaseAuthorization.test.ts`) and of
   the confirmation loop (`tests/purchaseConfirmation.test.ts`). The Freighter + testnet path itself is
   still only exercised by the 15.3 rehearsal, which has not run: the tests use fakes for the wallet and
   the chain.
4. M-13 and M-16 were not validated on a running host: file modes, volume ownership and container
   capabilities are read from configuration, not observed.
5. L-10 scripts were read only, never executed.
6. M-05 covers the alert/loading sinks named by the audit. The earlier note about other `innerHTML` uses
   in `superWebStellar/src/functions.ts` no longer applies: `xss.test.ts` now asserts that the file has
   no HTML sink at all.

## 7. Appendix A — the legacy investor payment path was replaced

The first pass of this triage recorded that `PaymentView.vue` still called a seven-argument
`stellarService.mintWithToken` against the nine-argument contract, so the self-service purchase could not
complete. That is no longer the code:

- `superWebStellar/src/services/stellar/purchaseAuthorization.ts:129-168` builds the nine arguments
  (`caller, amount, payment_token, treasury, total_payment, quote_id, nonce, expires_at, signature`) in
  contract order and refuses a malformed response before Freighter is asked to sign.
- `PaymentView.vue:556-592` reads the order the backend created, runs `assertSignatureMatchesOrder`,
  submits the mint, waits for on-chain `SUCCESS`, posts the hash to the confirm endpoint and polls the
  order until the receipt is credited.
- The retired `GET /check_transaction` call is no longer part of this flow: `ContractDataService.ts`
  exposes `getBuyTokensOrder` (`:51`) and `confirmBuyTokens` (`:60`).

The historical note is kept because it explains why M-01 and M-02 were dispositioned as `deferred` in the
first pass (M-09 was `mitigated` on the same legacy path). A `deferred` row there described shipped but
non-functional client code, not an exploitable path.

## 8. Task 15.1 acceptance

- Every `M-01`…`M-23` and `L-01`…`L-10` row has a disposition and at least one verifiable pointer (file
  and line, test, migration or document).
- No row is `accepted` or `not_applicable`, so no justification was needed for those categories.
- The four rows that were deferred in the first pass now name the exit criterion they met and the test
  that pins it (section 5).
- No observation was left without a disposition, so 15.1's requirement ("each has an owner or a closed
  note in `.context/audits/`") is met.
- Residual work is visible: the 15.3 testnet rehearsal, the SMQ-18 typed-confirmation gap, and the
  deviations recorded in `docs/security-traceability.md` (D-01…D-12).
