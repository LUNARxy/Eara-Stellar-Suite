# Security traceability appendix

> **About identifiers.** The labels used in this document (decision numbers, `D-`, `C-`, `H-` finding ids and task numbers) are the project's internal tracking references. They are kept because tests and other documents cite them as stable labels. The OpenSpec change files they mention are not part of this repository.

OpenSpec change: `security-hardening` (task 15.5)
Status: complete for the 51 agreed decisions; the end-to-end rehearsal (15.3) is still blocked.
`make verify` (15.2) was last re-run on 2026-12-04, after the post-hardening adversarial review
(commits `9d776b7` and `f6db5e8`), and passed (see "Verification gates"). That run re-executed every
suite, so it covers the governance expiry/supersede fixes, the custodial-delivery MySQL and
idempotency fixes, and every earlier closure in this appendix.

Two product decisions were taken after that review and are recorded here without changing the
51-decision counts. **F2 was decided as option B** (the constructor keeps no registry argument and a
fresh token stays inert until an M-of-N proposal plus the 72 h timelock executes) and was **later
superseded**: the current `lunarxy-token` constructor takes eight arguments, including the compliance
registry, the mint signer key and the payment-token allowlist, so a fresh token is usable at
construction (see the F2 row below and [`compliance-model.md`](compliance-model.md) §5.1 and §6).
The second decision stands: **mainnet is deferred by product** — D-08 stays open and mitigated in
code, **not resolved**, and no RPC provider or registry is chosen now. The testnet rehearsal (D-07)
remains pending and blocked.

This document is the final cross-check of the change. It takes the 51 decisions that were agreed
before the change started, and for each one records the requirement it implements, the OpenSpec task
that delivered it, its current state, the concrete evidence in the tree, and any deviation. It exists
so that no decision can be declared done on the strength of a task checkbox alone.

## How to read this appendix

**Status** has four values.

| Status | Means |
|---|---|
| `implemented` | The behaviour exists in code and at least one named automated test or script in this repository exercises it. The post-fix regression run recorded under "Verification gates" executed the suites against this tree; the rows marked manual are still manual. |
| `partially_implemented` | The main path exists, but a named part is missing, policy-only, or has no executable evidence. The deviation column names the gap. |
| `deferred` | Deliberately postponed, with a recorded trigger. |
| `blocked` | Cannot be accepted until the testnet rehearsal (15.3) runs. |

**Evidence** is a file path, a test node, or a command. Paths are relative to the repository root;
`tests/` means `apitokenStellar/tests/` unless the path starts with an app name. The scenario IDs
(PL-xx, SMQ-xx, TG-xx, ...) refer to `docs/security-test-matrix.md`, which maps every spec scenario to
a test.

**Deviation** points at the D-xx entries in the last section, or names a scenario-level gap that has no
D entry (for example, `SMQ-18`). `—` means none.

No decision is marked `implemented` on the strength of the 15.3 rehearsal. That rehearsal has not
run; D-07 records it.

## Traceability

| # | Decision | Requirement | Tasks | Status | Evidence | Deviation |
|---|---|---|---|---|---|---|
| 1 | Hybrid custodial and self-service purchase | purchase-lifecycle: fiat follows a custodial state machine; crypto settles without a custodial position | 4.1-4.3, 4.8 | implemented | `tests/test_orders.py` (11 tests), `tests/test_reconciliation.py` (11), `tests/test_custodial_delivery.py` (32) plus `tests/test_custodial_delivery_mysql.py` (3 opt-in MySQL tests); PL-01...PL-07 | — |
| 2 | Persisted quote with an exact integer total | signed-mint-quote: every mint is backed by a server-issued quote; the quoted total is computed exactly | 3.3, 3.6, 5.1 | implemented | `tests/test_quotes.py` (14), `tests/test_money.py`; SMQ-01...SMQ-06 | — |
| 3 | Versioned preimage over the whole authorization context | signed-mint-quote: the signed preimage binds the authorization context | 3.1, 3.4 | implemented | `tests/test_signing.py` (21); lunarxy-token `test_v2_rejects_*` (7); SMQ-07...SMQ-11 | — |
| 4 | Canonical order and receipt, single-use hashes | purchase-lifecycle: order and receipt fields are canonically verified; hashes and orders are single-use | 4.4, 4.5 | implemented | `tests/test_receipts.py` (23), `tests/test_schema_constraints.py` (20); PL-08...PL-12 | — |
| 5 | No administrator mint; governed signer key | token-governance: no administrator bypass; signer changes are timelocked M-of-N | 3.2, 13.1, 13.2 | implemented | lunarxy-token `test_admin_mint_unavailable`, `test_supply_cap_enforced_on_signed_mint`, `test_signer_rotation_single_admin_refused`, `test_signer_key_rotated_event_contents`, `test_signer_key_from_a_seed_is_accepted`, `test_invalid_signer_key_rejected`, `test_small_order_signer_keys_rejected`, `test_non_canonical_signer_key_encoding_rejected`, `test_off_curve_signer_key_rejected`, `test_execute_revalidates_the_stored_signer_key`; TG-01...TG-05 | — (D-09 resolved) |
| 6 | KYC approval does not grant issuer authority | compliance-registry: KYC approval does not grant issuer authority | 6.1-6.3 | implemented | `tests/test_kyc_compliance.py` (3), `tests/test_compliance_issuer_grants.py` (4); CR-01...CR-03 | — |
| 7 | Signed wallet binding | wallet-identity: binding requires a signed challenge; one active wallet per account | 6.4-6.6 | implemented | `tests/test_wallet_binding.py` (9), `tests/test_compliance.py::test_stale_wallet_is_not_used`; WI-01...WI-08 | — |
| 8 | Atomic integer ledger | financial-ledger: integer minor units; atomic non-negative mutations; idempotency keys | 5.1-5.3 | implemented | `tests/test_money.py`, `tests/test_wallet_ledger.py`, `tests/test_idempotency.py`; FL-01...FL-07 | — |
| 9 | Secrets hardening without rotating now | deployment-security: no usable production default; Vault least privilege; rotation before mainnet | 7.1, 7.2, 7.4, 12.1, 15.4 | implemented | `tests/test_config_startup.py`, `tests/test_admin_bootstrap.py`, `tests/test_image_hygiene.py`, `docker/tests/verify_vault_policies.sh`, `docker/vault/policies/*.hcl`, `docs/pre-mainnet-key-rotation.md` | rotation deferred by design (15.4 checklist complete, not executed) |
| 10 | Stored XSS from investor data reaches the admin console | data-protection: investor profile data is rendered as text | 11.1-11.3 | implemented | `superWebAdminStellar/tests/investorDataRendering.test.ts`, `tests/csv.test.ts`, `tests/test_html_sanitizer.py`; DP-01...DP-03 | — |
| 11 | Refresh in a cookie, access token in memory | session-security: tokens outside script-readable storage; refresh rotates | 8.1, 8.2, 8.4 | implemented | `tests/test_session_security.py` (21, cookie flags/rotation/family revocation), both `src/store.ts`; SS-01...SS-07 | SS-01/SS-02 are manual and unexecuted (D-07) |
| 12 | JWT reflects current account state | session-security: JWT authorization reflects current account state | 8.3, 6.5 | implemented | `tests/test_session_security.py::test_token_version_change_invalidates_older_tokens`, `::test_refresh_reads_current_kyc_instead_of_the_old_claim`, `::test_deactivated_account_token_stops_working`; SS-08...SS-11 | — |
| 13 | Governance display-versus-signing TOCTOU | governance-console: approvals bind to the reviewed hash; the console re-reads before signing | 10.5, 13.3 | implemented | lunarxy-token `test_golden_proposal_digests`, `test_stale_hash_from_a_replaced_upgrade_proposal_is_rejected`; `superWebAdminStellar/tests/governanceGuard.test.ts`; GC-01...GC-04, TG-06, TG-07 | — |
| 14 | CMS and KYC sanitization plus CSP | data-protection: CMS content allowlisted and sanitized; CSP excludes inline script and inline style | 11.3 | implemented | `tests/test_html_sanitizer.py`, `tests/test_cms_sanitization.py`, `superWeb*/tests/cmsSanitization.test.ts`, `superWeb*/tests/csp.test.ts`, `superWeb*/tests/cspStyleSurface.test.ts`; DP-04...DP-07, DP-21, DP-22, DP-23 | — (D-03 resolved) |
| 15 | Structured allowlisted logs | data-protection: logs record only allowlisted fields; client-api-contract: no sensitive console output | 7.3, 12.6 | implemented | `tests/test_request_logging.py` (3), `superWeb*/tests/logging.test.ts`, `superWeb*/eslint-rules/no-sensitive-logging.js`; `docker-compose.yml` and `docker-compose.prod.yml` (`json-file` rotation on every service), `docs/log-retention.md`, `scripts/verify-log-encryption.sh` + `docker/tests/verify_log_encryption_test.sh` (D-06 gate); DP-08...DP-10, CAC-11, CAC-12 | — |
| 16 | Upload and PDF limits | data-protection: uploads and PDF processing are bounded | 11.4, 11.6 | implemented | `tests/test_uploads.py` (20), `tests/test_antivirus.py` (13), `tests/test_config_startup.py::test_production_requires_the_antivirus_flag`, `::test_production_requires_an_antivirus_command`; DP-11...DP-14, DP-19, DP-20 | — (D-04 resolved) |
| 17 | Deploy is single-flight | deployment-security: contract deployment is single-flight and recoverable; invest-contract-registry: read-only projection | 10.1-10.4 | implemented | `tests/test_deployment.py` (13); DS-07...DS-10, ICR-01...ICR-05 | — |
| 18 | Payments go to treasury; residue only through M-of-N sweep | signed-mint-quote: payments settle in the treasury; token-governance: sweep is a governed recovery | 3.5, 3.6, 13.9 | implemented | lunarxy-token `test_payment_routed_to_treasury`, `test_treasury_balance_delta_exact`, `test_sweep_residue_executes_with_threshold_and_event`, `test_recovery_before_the_timelock_is_refused`, `test_expired_recovery_is_refused_and_can_be_replaced`; SMQ-12...SMQ-16 | — (D-10 resolved) |
| 19 | Compliant-ID governance | compliance-registry: the registry is governed by M-of-N administrators | 14.1 | implemented | compliant-id `test_single_admin_cannot_change_registry`, `test_admin_change_timelocked_and_emitted`, `test_lost_administrator_recovery`, `test_issuer_change_adds_after_threshold_and_emits`, `test_issuer_change_requires_threshold`, `test_issuer_change_timelocked`, `test_issuer_change_stale_committee_rejected`, `test_issuer_change_revalidated_at_execution`; CR-04...CR-06, CR-18...CR-20 | — (D-12 resolved) |
| 20 | Issuer- and epoch-scoped certificates | compliance-registry: certificates are scoped to issuer and epoch | 14.2, 14.3 | implemented | compliant-id `test_removed_issuer_certificate_ignored`, `test_epoch_advance_invalidates_certificates`; CR-07, CR-08 | — |
| 21 | On-chain compliance is authoritative | compliance-registry: on-chain compliance is authoritative and fails closed; country participates | 3.7, 6.6, 14.4 | implemented | `tests/test_compliance.py` (6), `tests/test_signing.py::test_compliance_lookup_failure_returns_503`, lunarxy-token `test_registry_unreachable_denies_movement`; CR-09...CR-12, SMQ-21, SMQ-22 | D-08 (mitigated: startup fails closed; the mainnet registry deployment is still a prerequisite) |
| 22 | token enforces the registry on-chain | compliance-registry: token enforces the registry on-chain | 14.4, 14.5 | implemented | lunarxy-token `test_transfer_to_non_compliant_refused`, `test_mint_to_non_compliant_refused`, `test_registry_pause_blocks_token_movement`, `test_registry_address_change_requires_threshold`, `test_registry_change_executes_once_and_requires_an_admin`, `test_registry_change_expires`, `test_registry_change_stale_committee_rejected`, `test_registry_change_revalidates_the_target_at_execution`, `test_burn_by_non_compliant_holder_refused`, `test_burn_from_by_non_compliant_holder_refused`, `test_burn_denied_when_registry_paused`, `test_burn_denied_when_registry_unreachable`, `test_burn_denied_when_registry_not_configured`; CR-13...CR-17 | — (D-10 resolved) |
| 23 | Financial idempotency | financial-ledger: every financial command carries an idempotency key; quota is reserved conditionally | 4.5, 5.3-5.5 | implemented | `tests/test_idempotency.py` (8), `tests/test_quota.py` (5), `tests/test_distributions.py` (5); FL-07...FL-13, PL-11 | — |
| 24 | Alembic repaired with a baseline | deployment-security: schema changes run as versioned migrations before the API starts | 2.1-2.5 | implemented | `apitokenStellar/alembic/env.py`, `alembic/versions/` (14 revisions, baseline `64669b809089`), `api/v1/db_revision.py`, `main.py:59`, `docker/mysql/init/01-database-users.sh`; DS-11...DS-14 | — |
| 25 | One network selector | stellar-network-config: one selector derives every network-dependent value | 12.3, 3.6 | implemented | `apitokenStellar/config.py:40-67`, `tests/test_network_config.py` (20, including the D-08 mainnet checks); SNC-01...SNC-04 | D-08 (mitigated: mainnet refuses to start without an explicit RPC and registry) |
| 26 | Scoped project administrators | access-control: administrative authority is global or explicitly scoped | 9.1, 9.2 | implemented | `tests/test_access_control.py` (17); AC-01...AC-06 | — |
| 27 | Client quote-binding validation | signed-mint-quote: the client validates the quote before signing; governance-console: re-read before signing | 10.5, 12.4 | partially_implemented | `superWebStellar/src/services/stellar/purchaseAuthorization.ts` (`assertSignatureMatchesOrder`, called from `PaymentView.vue:565-571`) and `superWebStellar/tests/purchaseAuthorization.test.ts` (SMQ-17); `superWebAdminStellar/tests/governanceGuard.test.ts` (console re-read and hash binding); backend refuses a substituted treasury or token (`tests/test_signing.py:623,643`) | SMQ-18 typed confirmation (D-13 resolved) |
| 28 | Await on-chain confirmation | purchase-lifecycle: confirmation requires both on-chain and backend evidence | 4.6, 4.7 | implemented | `tests/test_receipts.py::test_successful_confirmation_credits_once`, `::test_success_without_a_consumed_quote_stays_uncredited`, `::test_on_chain_failure_marks_the_order_failed`; PL-15...PL-17 | test gap for PL-14 (manual) |
| 29 | Upgrade timelock | token-governance: upgrades are timelocked, expiring and auditable | 13.5 | implemented | lunarxy-token `test_upgrade_before_window_rejected`, `test_expired_upgrade_rejected`, `test_emergency_pause_independent_of_upgrade`; TG-11...TG-13 | — |
| 30 | Global pause coverage | token-governance: global pause covers every value-moving entry point | 13.6 | implemented | lunarxy-token `test_user_mint_blocked_when_paused`, `test_governance_still_available_while_paused`, `test_recovery_burn_while_paused`, `test_recovery_requires_the_whole_threshold`; TG-14...TG-16 | — (D-10 resolved) |
| 31 | Execution-time invariant revalidation | token-governance: execution revalidates invariants against current state | 13.4 | implemented | lunarxy-token `test_threshold_change_invalidates_open_approvals`, `test_execution_rechecks_preconditions`, `test_concurrent_governance_changes_serialized`; TG-08...TG-10 | — |
| 32 | Payment-token allowlist and balance delta | signed-mint-quote: only allowlisted payment tokens are accepted | 3.5 | implemented | lunarxy-token `test_non_allowlisted_token_rejected`, `test_fee_on_transfer_shortfall_rejected`, `test_treasury_balance_delta_exact`; SMQ-14...SMQ-16 | — |
| 33 | Portfolio IDOR | access-control: investor portfolio access is bound to the authenticated investor | 9.3 | implemented | `tests/test_access_control.py::test_investor_portfolio_ignores_foreign_user_filter`, `::test_invest_filter_does_not_widen_portfolio`, `::test_admin_portfolio_endpoint_requires_scope`; AC-07...AC-09 | — |
| 34 | CORS allowlist | session-security: CORS allows only explicitly listed origins | 8.4 | implemented | `tests/test_transport_hardening.py` (12); SS-12...SS-14 | — |
| 35 | Rate limiting and password reset | session-security: authentication attempts are rate limited and uniformly answered | 8.5 | implemented | `tests/test_rate_limit.py` (14), `tests/test_rate_limit_redis.py` (15), `tests/test_config_startup.py` (production store), `api/v1/services/rate_limit.py` (atomic Redis scripts), `docker-compose.prod.yml` (`redis` service); SS-15...SS-18 | — (D-02 resolved) |
| 36 | KYC document encryption | data-protection: KYC documents are encrypted and access-controlled | 11.5 | implemented | `tests/test_kyc_documents.py` (12), `tests/test_document_storage.py` (15), `api/v1/services/kyc_storage.py`, `api/v1/services/document_storage.py`, `api/v1/services/document_migration.py`, `vault/transit.py`; DP-15...DP-18 | — |
| 37 | Asynchronous confirmation | purchase-lifecycle: transaction confirmation is asynchronous and bounded | 4.6 | implemented | `tests/test_receipts.py::test_successful_confirmation_credits_once` (202 plus bounded timeout), `::test_malformed_hash_is_rejected_synchronously`, `::test_repeated_polls_do_not_duplicate_work`; PL-17...PL-19 | — |
| 38 | Deployment script hygiene | deployment-security: deployment scripts do not expose secrets | 12.8 | implemented | `tests/test_deploy_scripts.py` (10), `stellar_contracts/scripts/lib/secret-safety.sh`; DS-15...DS-17 | — |
| 39 | Container hardening | deployment-security: production containers are minimal and constrained | 12.2, 7.4 | implemented | `docker/backend.prod.Dockerfile`, `docker/tests/verify_prod_image.sh`, `tests/test_image_hygiene.py`; DS-18...DS-21 | — |
| 40 | Integer money model | financial-ledger: monetary values are integers in minor units | 5.1, 3.3 | implemented | `tests/test_money.py` (4), `tests/test_quotes.py::test_rounding_half_up_reproducible`, `tests/test_migrations_money_backfill.py`; FL-01, FL-02 | — |
| 41 | `signer_key_rotated` event | token-governance: signer rotation emits an auditable event | 13.2 | implemented | lunarxy-token `test_signer_key_rotated_event_contents`; TG-04 | — |
| 42 | Unified TTL policy | token-governance: TTLs are extended on write and cover quote lifetimes | 13.7 | implemented | lunarxy-token `test_nonce_ttl_covers_quote_validity_and_operational_window`, `test_archived_and_restored_nonce_cannot_replay`, `test_instance_ttl_started_in_constructor`; TG-17, TG-18 | — |
| 43 | Fail-closed nonce | signed-mint-quote: nonce verification fails closed | 3.4 | implemented | `tests/test_signing.py::test_nonce_rpc_failure_returns_503_and_no_signature`, `::test_unparseable_nonce_returns_503_and_logs`, `::test_nonce_read_retries_are_bounded`; SMQ-19, SMQ-20 | — |
| 44 | Remove sensitive console output | client-api-contract: sensitive values are never written to the console | 12.6 | implemented | `superWeb*/src/services/logger.ts`, `superWeb*/eslint-rules/no-sensitive-logging.js`, `superWeb*/tests/logging.test.ts`; CAC-11, CAC-12 | — |
| 45 | Administrator set bounds | token-governance: administrator set changes are bounded | 13.8 | implemented | lunarxy-token `test_eleventh_admin_proposal_rejected`, `test_admin_execution_rechecks_the_bound`, `test_admin_set_at_maximum_is_accepted`; TG-19, TG-20 | — |
| 46 | Child resource ownership | access-control: child resources verify their parent | 9.4 | implemented | `tests/test_access_control.py::test_child_under_foreign_parent_returns_404`, `::test_cross_parent_mutation_refused`, `::test_orphan_child_create_refused`; AC-10...AC-12 | — |
| 47 | `simple-token` is test-only | token-governance: simple-token is not a production token | 13.10 | implemented | `stellar_contracts/scripts/production-contracts.txt`, `scripts/lib/production-contracts.sh`, simple-token `test_not_listed_as_a_production_contract`; TG-21, TG-22 | — |
| 48 | Generic traceable errors | client-api-contract: error responses are generic and traceable; HTTP status reflects the outcome | 12.5, 12.7 | implemented | `tests/test_error_envelope.py` (5), `tests/test_invest_phases_status.py` (3); CAC-01...CAC-03, CAC-13, CAC-14 | — |
| 49 | `status_de` typo | client-api-contract: HTTP status codes reflect the outcome | 12.7 | implemented | `tests/test_invest_phases_status.py`; CAC-13, CAC-14 | — |
| 50 | Safe query and path encoding | client-api-contract: API calls encode identifiers and parameters safely | 12.4 | implemented | `superWeb*/src/services/apiPath.ts` plus `tests/apiClient.test.ts` in both apps; CAC-04...CAC-06 | — |
| 51 | Shared error interceptor | client-api-contract: the HTTP client normalizes all failures | 12.5 | implemented | `superWeb*/src/services/apiError.ts` plus `tests/apiError.test.ts` in both apps; CAC-07...CAC-10 | — |

**Counts:** 51 decisions — 50 `implemented`, 1 `partially_implemented` (27),
0 `deferred`, 0 `blocked`. Two deviations remain open (D-07, D-08); D-01, D-02, D-03,
D-04, D-05, D-06, D-09, D-10, D-11, D-12 and D-13 are kept below as resolved history and are not
counted. D-06 is resolved because at-rest encryption stopped being a checklist item: it has an
executable, host-independent test and a mandatory production gate, and it was verified PASS on the
deployment host (see that entry for the evidence). Its host-side limits are recorded there rather
than hidden. D-08 is mitigated
in code (mainnet fails closed at startup) and stays open because mainnet is deferred by product: no
mainnet registry and no reviewed RPC endpoint have been chosen. F2 is a recorded product decision
(superseded by the eight-argument constructor), not one of the D-xx entries, so it does not change this count. No decision is
marked `blocked` because none of the 51 depends on the 15.3 rehearsal for its implementation: every
one has contract, unit or integration evidence in the tree. The rehearsal is the system-level
acceptance gate, and its absence is recorded as D-07.

## Deviations

Every entry below is a real gap found by reading the code and the docs in this repository, not a
planned follow-up. Line numbers are from the files at the time of this appendix. Two are open
(D-07, D-08); D-01, D-02, D-03, D-04, D-05, D-06, D-09, D-10, D-11, D-12 and D-13 are retained below
as resolved history and are excluded from that count. D-06 closed when at-rest encryption stopped
being a checklist item and became an executable host check with a mandatory production gate; its
remaining host-side limits are stated in the entry, not deferred silently. D-08 is mitigated in code
— a mainnet process cannot start without an explicit RPC and registry — but stays open because
mainnet is deferred by product, not because the guard rail is in doubt: no deployment or RPC choice
has been made, so it is not resolved.

### D-01 — Custodial delivery to the investor wallet is not implemented

- **Decision:** 1. **Status:** resolved.
- **Evidence:** delivery is now a backend operation.
  `apitokenStellar/api/v1/services/custodial_delivery.py` validates the confirmed order, the paid
  receipt and a consistent position, checks the investor's active wallet binding and on-chain
  compliance, signs a token `transfer` from the investment treasury with the relayer key from
  Vault, waits for `SUCCESS`, and only then moves `available_amount` into `delivered_amount` with a
  conditional UPDATE. `custodial_delivery` (model + migration `b3e6d1f9c8a4`) records each movement
  with a per-network UNIQUE transaction hash. The admin endpoint is
  `POST /v1/private/marketplace/custodial_positions/{position_id}/deliver` (invest scope). The
  `held -> delivering` claim is a conditional UPDATE, so two operators cannot transfer the same
  entitlement; the debit itself now locks the position `FOR UPDATE` and computes the next
  `available`/`delivered`/status in Python, because MySQL evaluates a single-table `UPDATE`'s `SET`
  assignments left to right and the old `CASE` marked a full delivery as still `held`. An
  `Idempotency-Key` is required. `apitokenStellar/tests/test_custodial_delivery.py` (32 tests) covers
  full and partial delivery, per-key and per-tx idempotency, amount bounds, order-country compliance,
  settled-order/consistent-position checks, wallet binding re-checked before signing, compliance
  denial and outage, on-chain failure and unknown outcome, IntegrityError handling and single-flight
  concurrency; `tests/test_custodial_delivery_mysql.py` adds three opt-in MySQL tests for the
  delivered-state transition, the available-total invariant and duplicate-hash rollback.
- **Recorded as:** `docs/security-test-matrix.md` PL-07 is now `pytest`/`exists`.
- **Impact:** the "separate transfer" scenario is enforced by the backend instead of an operator
  transfer outside it; the ledger and the chain move in the same guarded operation.

### D-02 — (resolved 2026-12-03) Rate limiting was per process; there is no shared store

- **Decision:** 35. **Status:** resolved. This entry is not counted among the six open deviations.
- **Was:** `api/v1/services/rate_limit.py` kept every counter in a dictionary behind a lock ("This
  stack has no Redis, so the backend is in-process"). With N uvicorn workers or replicas the
  effective budget was about N times the documented table, and counters reset on restart.
- **Now:** when `RATE_LIMIT_REDIS_URL` is set, `AttemptLimiter` and `WindowLimiter` are backed by
  Redis and every decision is one Lua script: a fixed-window hit is `INCR` plus the first-hit
  expiry in the same script, and a failure record reads the state hash, prunes the window, applies
  the progressive backoff and writes the new block atomically. Two workers cannot both see the last
  allowed attempt, and counters survive a restart. The key namespace is
  `RATE_LIMIT_REDIS_KEY_PREFIX` (default `eara:rl:`); every key carries a TTL.
- **Production contract:** `config.py` refuses to start with `ENVIRONMENT=production` unless
  `RATE_LIMIT_REDIS_URL` is a `redis://`/`rediss://` URL, and refuses
  `RATE_LIMIT_REDIS_FALLBACK_IN_PROCESS=true`. An error while deciding (connection refused,
  timeout, `noeviction`) is a `503` with `server.Rate limit backend unavailable`, never a silent
  allow. Development and test keep the in-process store, and may fall back to it only with the
  explicit flag.
- **Deployment:** `docker-compose.prod.yml` adds a `redis` service (digest-pinned, password via
  `REDIS_PASSWORD`, no published port, only on the `internal: true` `redis-internal` network,
  healthcheck, persistence off, `noeviction`). `api` depends on it being healthy; the one-shot jobs
  get the URL because they import `config.py`. The development compose file exposes the same
  service behind the optional `rate-limit` profile.
- **Evidence:** `tests/test_rate_limit_redis.py` (15 tests: a window and a failure budget shared by
  two limiter instances, INCR+expiry, state TTL and success clearing, backoff growth and cap,
  quiet-window reset, no extension of an active block, 50 concurrent failures with no lost update,
  exactly the excess of concurrent window hits rejected, `503` for attempts and windows, an
  end-to-end login `503`, the explicit development fallback, production selects Redis with no
  fallback, and empty URL keeps the process store); `tests/test_config_startup.py`
  (`test_production_requires_a_shared_rate_limit_store`,
  `test_production_rejects_the_in_process_fallback`,
  `test_production_rejects_a_non_redis_store_url`); `docs/rate-limits.md`,
  `docs/environments.md`, `docs/production-containers.md`.
- **Residual:** the store is a new availability dependency for login, reset, registration and KYC
  uploads. That is the intended trade (fail closed) and is documented with the healthcheck and the
  `rate_limit.redis_unavailable` log line. The proxy layer remains the independent second layer,
  because it still enforces a budget when the API or Redis is down.

### D-03 — (resolved 2026-12-04) CSP retains no inline style allowance

- **Decisions:** 10, 14. **Status:** resolved.
- **Was:** the production policy carried `style-src-attr 'unsafe-inline'` on the premise that
  `:style` bindings and Materialize's `el.style.*` writes were governed by it. They are not: CSP's
  `style-src-attr` governs style attributes *parsed from markup*, while CSSOM writes and Vue's
  compiled `style="..."` attributes bypass it. The allowance protected nothing the policy needed,
  and the surface it does govern — markup rendered through `v-html` — was not covered by the claim.
- **Now:** both `csp.config.js` emit `style-src-attr 'none'`, with no `'unsafe-inline'` in any
  directive. The 16 string-valued `:style` bindings were converted to object form (4 were already
  objects), the two locale values that carried markup had their six `style=` attributes replaced by
  `.link-teal` / `.font-size-1-5rem`, and `tests/cspStyleSurface.test.ts` is a static gate that
  fails if `style=` in JSON/JS/TS/Vue-script, `setAttribute('style')`, `attr('style')` or `cssText`
  reappears. The remaining 428 static template `style="..."` attributes and 48 imperative
  `.style.*` writes are CSSOM and therefore maintainability/SSR debt, not a CSP surface; they were
  deliberately left in place.
- **Evidence:** `superWeb*/csp.config.js`; `superWeb*/tests/csp.test.ts` (asserts
  `style-src-attr 'none'` and no `'unsafe-inline'` in the production policy);
  `superWeb*/tests/cspStyleSurface.test.ts`; `superWebStellar/src/style/helper.css`;
  `docs/content-sanitization.md` (resolved section and corrected counts).
- **Residual / manual:** no test here runs a real browser. Full enforcement is a manual audit
  (DevTools console shows no `Refused to apply inline style` while exercising modals, dropdowns,
  tabs, toasts, date pickers and progress bars). Removing the 428 static attributes is an
  independent cleanup for maintainability/SSR, not a CSP prerequisite.

### D-04 — (resolved 2026-12-03) A mandatory antivirus was policy, not code enforcement

- **Decision:** 16. **Status:** resolved. This entry is not counted among the eight open deviations.
- **Was:** `config.py` defaulted to `ANTIVIRUS_COMMAND=""` and `ANTIVIRUS_REQUIRED=False`, and
  `api/v1/services/antivirus.py` failed closed only when the flag was already true. A production
  deployment that never set either value started normally and accepted unscanned uploads; "scanning
  is mandatory" lived only in `docs/uploads.md` and `docs/data-handling.md`.
- **Now:** `Settings.require_antivirus_in_production` (`apitokenStellar/config.py`) runs at import
  time, before the app is built. With `ENVIRONMENT=production` it raises when `ANTIVIRUS_REQUIRED` is
  not true, and then when `ANTIVIRUS_COMMAND` is empty or whitespace. The message names the missing
  variable and never echoes the command, which may carry a token. Development and test still accept
  an unconfigured hook, so a single-developer stack keeps starting without a scanner. The upload path
  is unchanged: a configured but missing, broken or timed-out scanner still refuses the file with
  `503`, and `ANTIVIRUS_REQUIRED=true` with no command still refuses it in non-production.
- **Evidence:** `tests/test_config_startup.py::test_production_requires_the_antivirus_flag`,
  `::test_production_requires_an_antivirus_command`,
  `::test_production_starts_with_a_configured_scanner`,
  `::test_test_environment_keeps_the_optional_hook`, and the pre-existing
  `tests/test_antivirus.py::test_required_without_scanner_blocks_the_file` for the runtime half.
  `Settings` now sets `hide_input_in_errors=True`, so a startup validation failure no longer prints
  the whole environment (including `JWT_SECRET_KEY`) in the traceback.
- **Residual:** the code enforces that a scanner is *configured*, not that the configured binary is
  reachable at boot; availability is checked per upload, which fails closed with `503`.
  `docker-compose.prod.yml` pins `ANTIVIRUS_REQUIRED=true` and requires `ANTIVIRUS_COMMAND` for the
  `api`, `api-migrate` and `api-init` services, so that stack cannot start unscanned.

### D-05 — (resolved 2026-12-03) Payment proofs and `users_documents_others` were plaintext

- **Decision:** 36. **Status:** resolved. This entry is not counted among the eleven open deviations.
- **Was:** payment proofs (`private/upload_files/earastellar/payment_proofs/<order_id>/`, written by
  `services/orders.py`) and supporting documents (`users_documents_others`, served base64 by
  `GET /v1/private/users/documents_others/{user_id}`) passed the shared upload validation but were
  plaintext on disk; only KYC documents were Transit-encrypted (`services/kyc_storage.py`).
- **Now:** `api/v1/services/document_storage.py` applies the same AES-256-GCM envelope and Vault
  Transit data-key wrapping under `DOCUMENT_STORAGE_ROOT` (`private/documents`), with `0700`/`0600`
  permissions and a sidecar. The authenticated header binds the document kind, owner, storage key and
  (for a proof) the order id, and `read_document` re-checks them after decryption, so a copied blob,
  an edited header or an order pointing at another order's file fails closed.
  `POST /v1/private/marketplace/buy_tokens/{order_id}/proof` now writes
  `documents/payment_proof/<user>/<uuid>.doc`; the new authenticated
  `GET /v1/private/marketplace/buy_tokens/{order_id}/proof` is the only read path. The
  `users_documents_others` list returns `file: null` plus a short-lived URL from
  `GET /v1/public/documents/others/{id}`; both stores append `payment_proof_access` /
  `user_document_access` rows. The additive migration `a4d9c2e7b1f3` records `storage_kind` and the
  plaintext digest, and `services/document_migration.py` rewrites legacy rows (including inline
  base64) idempotently, shredding the source only after a verified read-back and commit.
- **Evidence:** `tests/test_document_storage.py` (15 tests: encryption at rest, AAD/tamper, owner and
  scope denials, signed-URL expiry, legacy file and base64 migration, second-run idempotency,
  antivirus/size reuse, Vault-down 503, static-route absence, deletion), `docs/data-handling.md` §4.1,
  `alembic/versions/a4d9c2e7b1f3_document_storage_metadata.py`.
- **Residual:** legacy rows stay readable until the CLI runs, and the older
  `users_invest_documents_transfer` table (no write path in this codebase) still returns base64 from
  the portfolio helper. Those rows are outside this closure and are named in `docs/data-handling.md`.

### D-06 — At-rest log encryption is a verified host control, not a checklist item

- **Decision:** 15. **Status:** resolved. Verified PASS on the deployment host; the check is a
  mandatory gate before a production stack starts.
- **Was:** `docker-compose.yml` set no `logging:` options, so every container kept the json-file
  defaults with no size cap, and retention, access and encryption existed only as an operational
  requirement in `docs/data-handling.md` §1. Even after rotation was fixed, the at-rest half was prose:
  a reviewer had to trust that somebody had looked at the host.
- **Now:** three layers, each with an artifact.
  1. **Rotation and access** — both compose files define one `x-default-logging` anchor and apply it
     to every service (development `json-file` 20m × 5, nine services; production 50m × 5, four
     services). `docs/log-retention.md` states the 14-day local / 90-day collector policy, the
     byte caps that actually enforce the local half, the access model (`root` and the `docker` group,
     which is root-equivalent), and the export/redaction rules.
  2. **At-rest encryption** — `scripts/verify-log-encryption.sh` resolves `DockerRootDir` through
     `docker info`, resolves the backing device through `findmnt -T`, and decides dm-crypt from three
     independent signals: the `/dev/mapper/luks-*` name, `lsblk -no TYPE` / `lsblk -sno TYPE` (the
     parent stack, so LVM-on-LUKS and `/dev/dm-N` naming work), and `/sys/class/block/<dev>/dm/uuid`
     starting with `CRYPT-`. Read-only, no root, `--json` for automation, `--quiet` for exit-code-only
     use. Exit `0` PASS / `2` FAIL / `3` Docker unavailable / `64` usage; anything it cannot establish
     is a FAIL, never a pass.
  3. **Regression coverage** — `docker/tests/verify_log_encryption_test.sh` puts `docker`, `findmnt`
     and `lsblk` shims on `PATH` and asserts LUKS PASS, plain `/dev/sda1` FAIL with remediation,
     LVM-on-LUKS PASS, `/dev/dm-N` PASS, network storage FAIL, absent daemon exit `3`, missing
     `findmnt` fail-closed, `--quiet` silence, `--help`, bad-argument exit `64`, and valid JSON in the
     pass, fail and unavailable cases. 27 assertions; needs neither Docker nor root.
- **Evidence:**
  - Host: `docker info --format '{{.DockerRootDir}}'` returns `/home/docker_data/docker`;
    `findmnt -T /home/docker_data/docker` returns
    `/dev/mapper/luks-<uuid> ext4 /home`, and `df -T /home/docker_data`
    agrees. `/` is plain ext4, so the distinction is real on this host and not incidental.
  - Live run: `PASS  /home/docker_data/docker is on /dev/mapper/luks-<uuid>
    (ext4, mounted at /home), backed by dm-crypt/LUKS.` (exit `0`), with `--json` returning
    `"status":"pass","crypt":true`.
  - Test: `docker/tests/verify_log_encryption_test.sh` → all 27 checks pass.
  - Gate: `make verify-log-encryption` wraps the script and is documented in the Makefile header as a
    production/ops gate that is deliberately **not** part of `make verify` (dev and CI have no
    encrypted Docker root). `docs/environments.md` §7 step 10 and
    [`production-containers.md`](production-containers.md) make exit `0` a release precondition.
  - Docs: [`log-retention.md`](log-retention.md#5-encryption-at-rest) now carries the model
    (LUKS under `DockerRootDir`, plaintext to root while the mapping is open, rotation, collector TLS),
    the verification commands and exit-code table, the migration outline for moving `DockerRootDir`
    onto an encrypted volume, and the limits.
- **Residual (stated, not deferred):** the gate proves the filesystem, not that logs are unreadable
  while the host runs — they are plaintext to `root` and the `docker` group by design, and whole-volume
  LUKS gives no per-stream or per-invest isolation. Collector transport and at-rest encryption, host
  and export backups, and the boot-time unlock of the LUKS mapping remain operational controls. The
  90-day `security_audit_event` window still has no purge job; that is a MySQL-retention gap tracked in
  [`log-retention.md`](log-retention.md) §7, not an encryption gap, and it is not claimed closed here.

### D-07 — Task 15.3 (testnet rehearsal) is blocked

- **Decisions:** none directly; it is the system-level gate. **Status:** blocked (still pending).
- **Evidence:** `docs/testnet-rehearsal.md` (status block) — "Status: runbook, not executed in full", with the step
  script, evidence requirements and the blocker list; `openspec/changes/security-hardening/tasks.md`
  leaves 15.3 unchecked. Nothing in the F2 or mainnet decision round changes this: no rehearsal has
  been scheduled.
- **Impact:** no decision is `blocked` by it because each has contract or integration evidence, but the
  whole stack has never been exercised against a real network in one run. Any claim about end-to-end
  behaviour (deploy, bind, KYC, fiat and crypto purchase, governance, pause) is currently backed by
  unit and integration tests only.

### D-08 — Mainnet had a community RPC default and no Compliant-ID registry

- **Decisions:** 21, 22, 25. **Status:** deferred by product; mitigated in code
  (fail-closed) and still open — **not resolved**. Mainnet is not planned for the near future, so no
  RPC provider and no mainnet registry are chosen now.
- **Was:** `apitokenStellar/config.py` held `rpc_url = "https://mainnet.sorobanrpc.com"` for mainnet
  ("SDF does not run a public Soroban RPC for mainnet") and `compliant_id_contract_id = None`.
  Selecting mainnet therefore started successfully against a third-party endpoint the project does
  not control, with no registry: every compliance operation failed later, at request time.
- **Now:** the mainnet row has **no** RPC or registry value. `Settings.resolve_stellar_network()`
  requires `STELLAR_RPC_URL` and `COMPLIANT_ID_CONTRACT_ID` whenever `STELLAR_NETWORK=mainnet` and
  refuses to start when either is missing, when the RPC is not an `http(s)://` URL, when the registry
  is not a valid `C...` contract address, or when either is the testnet/futurenet value. All problems
  are reported together, for example:
  - `STELLAR_RPC_URL is required when STELLAR_NETWORK=mainnet: no public Soroban RPC is configured by default. Set it to the mainnet RPC endpoint you have chosen and verified.`
  - `COMPLIANT_ID_CONTRACT_ID is required when STELLAR_NETWORK=mainnet: deploy the Compliant-ID registry on mainnet and set its C... address. The backend does not start on mainnet without a registry.`
  - `COMPLIANT_ID_CONTRACT_ID is the testnet registry; deploy a mainnet registry and use its own address`
  - `STELLAR_RPC_URL is the testnet Soroban RPC endpoint; mainnet needs its own RPC`

  There is no fallback: no community host is baked into the table or the code, and a mainnet process
  never borrows the testnet registry. `testnet` and `futurenet` keep their defaults and still start
  with no extra configuration.
- **Evidence:** `apitokenStellar/config.py` (`STELLAR_NETWORKS["mainnet"]`,
  `Settings.resolve_stellar_network`), `tests/test_network_config.py`:
  `test_mainnet_has_no_default_rpc_or_registry` (asserts the row values are `None` and that
  `config.py` contains no community host), `test_mainnet_requires_an_explicit_rpc`,
  `test_mainnet_requires_an_explicit_registry`,
  `test_mainnet_starts_with_an_explicit_rpc_and_registry`,
  `test_mainnet_rejects_a_registry_that_is_not_a_contract`,
  `test_mainnet_rejects_an_invalid_rpc_url`,
  `test_mainnet_rejects_another_networks_endpoint_or_registry`,
  `test_derived_mainnet_values_are_consistent`,
  `test_testnet_still_starts_with_no_extra_configuration`, plus the existing SNC-01…SNC-04 tests.
  `docs/stellar-network.md` §1, §3, §4 and §5, `docs/environments.md`,
  `apitokenStellar/.env.example`.
- **Product decision:** mainnet is deferred, not dropped. The guard rail stays in force —
  a mainnet process still cannot start without an explicit RPC and registry — but choosing a provider
  and deploying the registry are out of scope for the near term, so this entry stays open and is not
  reclassified as resolved. Alchemy is a **verified candidate** for the RPC, not a decision: it has
  supported Stellar/Soroban RPC since April 2026, and the endpoint, uptime claim and SOC 2 status are
  recorded in [`stellar-network.md`](stellar-network.md) §5.1. The mainnet governance profile (5
  administrators, threshold 3, five distinct people) is recorded in
  [`compliance-model.md`](compliance-model.md) §2.6.
- **Impact, still open:** this is a guard rail, not mainnet readiness. A mainnet Compliant-ID registry
  with its own committee and a registered platform issuer must be deployed before the backend can be
  pointed at mainnet; the RPC endpoint must be chosen from a provider the project has a relationship
  with; both frontends must be rebuilt with the matching
  `VUE_APP_STELLAR_NETWORK_PASSPHRASE`/`VUE_APP_COMPLIANT_ID_CONTRACT_ADDRESS`; and the end-to-end
  rehearsal (D-07) has not run. Until then, a passing startup check only proves the configuration is
  coherent, not that mainnet works.


### D-09 — (resolved 2026-12-03) Signer-key curve validation was backend-only

- **Decision:** 5. **Status:** resolved. This entry is not counted among the seven open deviations.
- **Was:** `stellar_contracts/contracts/lunarxy-token/src/signer.rs:33-41` rejected only the all-zero
  key and said "Full curve validation is the backend's responsibility before it calls this." The
  rotation proposal stored the bytes the committee approved, so a non-canonical encoding, an off-curve
  value or a small-order point could be installed even though the host verifies signatures with it.
- **Now:** the contract validates the key itself before it is stored. `validate_signer_key` (same file)
  requires, in order: a non-zero key; a canonical encoding, i.e. a `y` coordinate below
  `p = 2^255 - 19`; a value that decompresses to a curve point; and a point that is not of small order
  (1, 2, 4 or 8). The first check is kept even though the all-zero value is an order-4 point, because
  it is the cheapest refusal and it survives a change of curve backend. The check runs in
  `propose_signer_rotation` and again in `execute_signer_rotation`, so a proposal can never install a
  key the executing code would reject. The M-of-N threshold, the timelock and expiry window, the
  proposal digest and the `signer_key_rotated` event are unchanged, and the existing governance tests
  still pin them.
- **Why a dependency:** the arithmetic is `curve25519-dalek` 4.1 with default features disabled
  (`no_std`, no allocator, no precomputed tables; only Edwards decompression and the cofactor check are
  linked). The contract WASM built by `stellar contract build` grew from 74,394 to 82,962 bytes
  (+8,568, +11.5%), which is 6.5% of the 131,072-byte network limit and leaves 48,110 bytes of
  headroom. Reimplementing the field and point arithmetic by hand would have been larger in review
  risk than in bytes.
- **Evidence:** lunarxy-token `test_signer_key_from_a_seed_is_accepted` (a real seed-derived key is
  accepted); `test_invalid_signer_key_rejected` (all-zero); `test_small_order_signer_keys_rejected`
  (all eight torsion encodings, generated from `EIGHT_TORSION`, with the identity, order-2 and all-zero
  encodings asserted to be in the set); `test_canonical_large_order_signer_key_is_accepted` (`y = 3`);
  `test_non_canonical_signer_key_encoding_rejected` (the same point encoded as `y = 3 + p`, which a
  permissive verifier reduces and accepts); `test_off_curve_signer_key_rejected` (`y = 2`, no square
  root); `test_execute_revalidates_the_stored_signer_key` (a proposal written straight into storage is
  still refused at execution). `test_signer_rotation_single_admin_refused` and
  `test_signer_key_rotated_event_contents` were moved to seed-derived keys so they exercise the new
  path instead of arbitrary `0x77`/`0x33` filler.
- **Residual:** a key made of a large-order point plus a torsion component is not small order and is
  accepted; rejecting it would need a full-order scalar multiplication (`is_torsion_free`), and
  standard Ed25519 key generation never produces one. The gate removes the malformed and low-order
  values that break or weaken verification, not every non-standard key.

### D-10 — (resolved 2026-12-03) Recovery had no timelock or expiry; the token's registry change auto-executed

- **Decisions:** 18, 22, 30. **Status:** resolved. This entry is not counted among the four open
  deviations.
- **Was:** `RecoveryProposal` carried no `execute_after` or `expires_at`, so the last approval that
  reached the threshold executed the burn or sweep on its own, with no review window.
  `compliance.rs` called `maybe_execute_registry_proposal` from both `propose_*` and `approve_*` and
  applied the new registry address as soon as the approval count reached the snapshot, so a registry
  change had no timelock at all; with `threshold = 1` a single administrator could change it.
- **Now:** both proposals carry a review window and neither commits on threshold.
  - `RecoveryProposal` and `ComplianceRegistryProposal` gained trailing `execute_after` (proposal
    time + `get_governance_timelock()`, 72 h by default) and `expires_at` (proposal time +
    `PROPOSAL_VALIDITY`, 7 days). `propose_recovery_burn` / `propose_sweep` and
    `propose_compliance_registry` set them and emit them on `RecoveryProposalCreated` /
    `ComplianceProposalCreated`; `get_recovery_proposal` and `get_compliance_proposal` return them.
  - `approve_*` only appends the approval. `execute_recovery` refuses before `execute_after`
    (`recovery timelock not elapsed`), after `expires_at` (`recovery proposal expired`), with fewer
    approvals than the snapshot, or when the committee epoch or threshold changed; it keeps the
    balance/destination revalidation and the reentrancy guard, and removes the proposal, so a second
    execution of the same digest finds nothing.
  - The registry change is now applied by the new `execute_compliance_registry(caller, proposal_hash)`
    entry point, which revalidates the committee, the digest (kind 10), the threshold, the timelock,
    the expiry and the target (still different from the configured registry, still answering
    `is_compliant`) immediately before writing, then emits `ComplianceRegistryChanged`.
    `maybe_execute_registry_proposal` is gone; `get_compliance_registry` is unchanged.
  - An expired proposal authorizes nothing and a new one may replace it without waiting for a
    cancel, exactly as `propose_upgrade` already did for upgrades.
  - The kind-9 digest now binds `execute_after` and `expires_at`, so an approver's signature covers
    the window they reviewed. `LAYOUT_VERSION` stays `1` on purpose: it is shared, and bumping it
    would invalidate a pending signer rotation (kind 8) and every other live digest. Kinds 1–8 and
    10 are byte-for-byte unchanged; kind 9 is new, and a golden vector is pinned in
    `test_golden_proposal_digests` (`09b56a34…`, derived independently from the SCVal XDR layout and
    cross-checked against the kinds 6, 7 and 10 vectors). Kind 10 keeps its body, so the console's
    registry digest still matches.
- **Evidence:** lunarxy-token `test_recovery_burn_while_paused`,
  `test_recovery_burn_available_while_not_paused`, `test_recovery_before_the_timelock_is_refused`,
  `test_expired_recovery_is_refused_and_can_be_replaced`, `test_recovery_requires_the_whole_threshold`,
  `test_recovery_stale_committee_is_refused`, `test_recovery_executes_exactly_once`,
  `test_recovery_approval_binds_to_the_reviewed_digest` (also rejects a shifted window),
  `test_sweep_residue_executes_with_threshold_and_event`, `test_recovery_reentrant_execution_rejected`,
  `test_registry_address_change_requires_threshold`,
  `test_registry_change_requires_the_whole_threshold`, `test_registry_change_expires`,
  `test_registry_change_executes_once_and_requires_an_admin`,
  `test_registry_change_stale_committee_rejected`,
  `test_registry_change_revalidates_the_target_at_execution`,
  `test_registry_change_approval_binds_to_the_digest`; `docs/governance-console.md`,
  `docs/compliance-model.md` §5.4.
- **Residual:** none from the console side as of the D-10 console update: `proposalDigest.ts`
  reproduces the new kind-9 body (`09b56a34…`), the recovery and registry panels show the window,
  and `execute_compliance_registry` is wired through the same re-read + digest guard as the other
  executes. Against a pre-D-10 contract it fails closed: kind 9 mismatches (`proposal hash
  mismatch`) and a recovery/registry proposal without a window is refused before signing
  (`window-unavailable`), which is what prevents the old registry contract's auto-execute at
  threshold from being authorised. Deploy the console and contract as a pair. The structs gained
  trailing fields, so an active recovery or registry proposal stored by the previous code cannot
  decode after an upgrade: cancel any open proposal before upgrading a live contract, the same rule
  the earlier proposal-struct changes already carry.

### D-11 — (resolved 2026-12-03) `burn` and `burn_from` did not consult the compliance registry

- **Decision:** 22. **Status:** resolved. This entry is not counted among the nine open deviations.
- **Was:** `contract.rs:258-284` — both burn entry points checked pause, non-negative amount and
  freeze, then spent the balance with no `compliance::require_compliant` call. `compliance.rs:1-9`
  listed the gated paths as transfer, transfer_from and the two mint entry points.
- **Now:** `burn` calls `compliance::require_compliant(&env, &from)` after the pause, amount and
  freeze checks and before `spend_balance` / `decrease_total_supply`. `burn_from` validates `from`
  (the holder position being destroyed) the same way; its `spender` is only an authorized caller, so
  it is not a holder and is not checked. The ordering keeps the pre-existing controls first: pause,
  amount and freeze still deny a compliant holder, and a denial leaves the balance, total supply and
  allowance untouched. The read fails closed on an unset, paused, unreachable or explicit-false
  registry, reusing the same helper as `transfer` and the mint paths.
- **Exception:** the M-of-N `execute_recovery` burn (and sweep) remain ungated by design. Recovery is
  the emergency path, so an external registry outage or its own pause must not block a
  committee-approved action; it still requires the administrator threshold and the reviewed proposal
  digest. The exception is documented in `compliance.rs`, `recovery.rs` and
  `docs/compliance-model.md`.
- **Evidence:** lunarxy-token `test_burn_by_compliant_holder_succeeds`,
  `test_burn_by_non_compliant_holder_refused`, `test_burn_from_by_non_compliant_holder_refused`,
  `test_burn_from_by_compliant_holder_succeeds`, `test_burn_denied_when_registry_paused`,
  `test_burn_denied_when_registry_unreachable`, `test_burn_denied_when_registry_not_configured`,
  `test_token_pause_still_blocks_a_compliant_burn`, `test_recovery_burn_is_exempt_from_compliance`;
  existing `test_frozen_account_cannot_burn` and `test_burn_blocked_when_paused` still pass.
  `docs/security-test-matrix.md` CR-17.

### D-12 — (resolved 2026-12-03) Compliant-ID issuer management was single-administrator

- **Decision:** 19. **Status:** resolved. This entry is not counted among the five open deviations.
- **Was:** `add_trusted_issuer` and `remove_trusted_issuer` were single-administrator calls with no
  threshold or timelock, so one compromised registry administrator could mint compliance records for
  arbitrary wallets by adding an issuer key. The 14.1 M-of-N machine covered the committee, pause,
  upgrade and rotation, not issuer grants.
- **Now:** `stellar_contracts/contracts/compliant-id/src/issuer.rs` implements one shared
  `IssuerProposal` slot driven by `propose_issuer_change(proposer, action, issuer)`,
  `approve_issuer_change(approver, proposal_hash)` and
  `execute_issuer_change(caller, proposal_hash)`, plus `cancel_issuer_change`,
  `get_issuer_proposal` and `get_issuer_proposal_hash`. The proposal snapshots the committee epoch
  and threshold, carries the 72 h `execute_after` timelock and the 7-day `PROPOSAL_VALIDITY` window,
  and binds to `CID-GOV` layout kind 5 (`action u32` + `issuer Address`). Execution re-checks the
  committee, the digest, the threshold, the timelock, the expiry and the current trusted set before
  writing, then emits `TrustedIssuerAdded`/`TrustedIssuerRemoved` and `IssuerChangeExecuted`.
  The single-admin entry points were removed from the contract ABI; every call site now uses the
  governance flow.
- **Backend:** `ensure_platform_issuer_trusted` no longer writes. It reads `is_trusted_issuer` and
  fails closed with 409 (missing grant, with the governance entry points in the message) or 503
  (registry unreadable). `compliance_maintenance.run` never calls `remove_trusted_issuer`; it reports
  each investor issuer as requiring an M-of-N proposal and only reissues records not already
  attributed to the platform issuer.
- **Evidence:** compliant-id `test_issuer_change_adds_after_threshold_and_emits`,
  `test_issuer_change_requires_threshold`, `test_issuer_change_timelocked`,
  `test_issuer_change_expires`, `test_issuer_change_stale_committee_rejected`,
  `test_issuer_change_hash_mismatch_rejected`, `test_issuer_change_duplicate_approval_rejected`,
  `test_issuer_change_proposal_slot_is_single`, `test_issuer_change_revalidated_at_execution`,
  `test_remove_issuer_change_revalidated_at_execution`, `test_cancel_issuer_change_only_by_proposer`,
  `test_issuer_digest_matches_the_console_golden_vectors` (the four kind-5 golden hashes, shared with
  the console);
  `apitokenStellar/tests/test_kyc_compliance.py::test_kyc_approval_fails_closed_when_platform_issuer_is_untrusted`,
  `::test_kyc_approval_fails_closed_when_registry_read_fails`;
  `apitokenStellar/tests/test_compliance_issuer_grants.py::test_run_reports_and_reissues_idempotently`,
  `::test_run_fails_closed_when_platform_issuer_is_untrusted`.
- **Operations:** `stellar_contracts/scripts/set-issuer.sh propose|approve|execute|status` drives the
  flow and reads the digest from the contract; no secret is passed on argv. The admin console is
  migrated: `CompliantIdService` exposes `proposeIssuerChange` / `approveIssuerChange` /
  `executeIssuerChange` / `cancelIssuerChange`, `CompliantIdAdminGovernance.vue` drives the review
  and the fail-closed guard, and `compliantIdDigest.ts` reproduces the kind-5 preimage. Digest
  parity is pinned on both sides: `superWebAdminStellar/tests/compliantIdGovernance.test.ts` asserts
  the four golden hashes off-chain, and compliant-id
  `test_issuer_digest_matches_the_console_golden_vectors` asserts the same four against
  `governance::issuer_hash`, so a layout change fails both suites instead of failing only when an
  operator signs.

### D-13 — (resolved 2026-12-03) The investor client validates the quote; typed confirmation is still missing

- **Decision:** 27. **Status:** resolved for the quote-binding half; the typed-confirmation half is an
  open gap tracked by SMQ-18. This entry is not counted among the eleven open deviations.
- **Was:** `PaymentView.vue` passed `sigResponse.data` straight into `stellarService.mintWithToken` with
  no comparison of `amount`, `total_payment`, `treasury` or `payment_token` against the values the page
  displayed, and `StellarService.ts` rejected only a response whose contract addresses were missing.
- **Now:** `superWebStellar/src/services/stellar/purchaseAuthorization.ts:129-168` builds the nine
  `user_mint_with_token` arguments in contract order, and `:179-240` (`assertSignatureMatchesOrder`)
  compares order id, contract, caller, amount, total, treasury, network, payment token and expiry against
  the freshly read order (`GET /buy_tokens/{order_id}`) and the displayed form, throwing before Freighter
  is asked to sign. `PaymentView.vue:565-571` aborts the flow on any mismatch.
  `superWebStellar/tests/purchaseAuthorization.test.ts` pins each refusal (substituted contract, amount,
  total, wallet, treasury, network, order, payment token, expiry).
- **Still open:** typed confirmation (SMQ-18). `PaymentView.vue:471` keeps the click-through modal
  ("Estas seguro de que quieres comprar..."), so the investor never types the amount or total. This is an
  informed-consent gap, not a substitution gap: the client now refuses a quote that differs from the order
  it displayed, and the contract still enforces the signed values.
- **Why the deviation closes:** the deviation was "the client cannot notice that the quote it is about to
  sign is not the one it showed the user". It can now, and the tests pin it. What remains is the separate
  confirmation step, which `docs/security-test-matrix.md` records as SMQ-18 `manual`/not implemented.

## Post-hardening adversarial review (2026-12-04)

A second, adversarial pass over the just-hardened surface found sixteen findings that the earlier
decision-by-decision review did not catch. All sixteen are addressed in `9d776b7` (governance) and
`f6db5e8` (custodial delivery, rate limiting, logging); the items that remain open are recorded as
residuals below and are not new decisions. None changes the status of the 51 decisions in the table
above.

### Corrected

| ID | What was wrong | Fix | Evidence |
|---|---|---|---|
| H-1 | A full delivery stayed `held` on MySQL: the single-table `UPDATE`'s `SET` assignments are evaluated left to right, so the `delivered` `CASE` read the already-decremented `available_amount` | The position is locked `FOR UPDATE` and the next `available`/`delivered`/status is computed in Python before one commit | `api/v1/services/custodial_delivery.py`; `tests/test_custodial_delivery_mysql.py` (3 opt-in tests) |
| H-2 | A wildcard `FORWARDED_ALLOW_IPS` trusted every proxy hop, so a client could spoof its address in the rate-limit key and audit log | `config.py` refuses `*` in production and requires an explicit proxy address or CIDR | `config.py::Settings.reject_wildcard_forwarded_ips`; `tests/test_config_startup.py::test_production_rejects_a_wildcard_forwarded_allow_ips` |
| H-3 | Delivery idempotency was optional, so a client could omit the header and repeat a delivery | `Idempotency-Key` is required (`400` without it); expired keys are purged by `process/purge_idempotency.py` | `api/v1/endpoints/private/marketplace.py`; `tests/test_custodial_delivery.py`, `tests/test_idempotency.py` |
| M-2 | Delivery did not re-check the order's country against the current compliance record | The delivery path enforces the order-country check before signing | `custodial_delivery.py`; `tests/test_custodial_delivery.py` |
| M-3 | The wallet binding was checked before the chain wait, not immediately before signing, so a rebind in between could send to the old wallet | The active binding is re-read and re-checked after the on-chain preparation and before the signature | `custodial_delivery.py`; `tests/test_custodial_delivery.py` |
| M-5 | A service log message could forge structured fields (`level`, `request_id`, `logger`) by embedding a JSON object in the message | Only the request and audit loggers are unwrapped; every other logger's message stays a string, so the allowlisted schema cannot be forged | `api/v1/logging_config.py`; `tests/test_request_logging.py::test_only_request_and_audit_loggers_are_unwrapped` |
| M-6 | `X-Request-ID` was echoed without validation, so an arbitrary client string entered logs and responses | The header is validated (length/charset) and replaced with a generated id when invalid | `main.py::access_log`; `tests/test_request_logging.py` |
| M-7 | Delivery logs included `str(exc)`; for a database error that repeats the failing SQL statement and its parameters | Delivery logging is structured with ids, the tx hash and a safe error class/code, never the raw exception | `api/v1/services/custodial_delivery.py` (`DELIVERY_LOGGER` calls); no dedicated test, the logger envelope is covered by `tests/test_request_logging.py` |
| L-1 | An `IntegrityError` on the delivery insert was reported as an unknown outcome instead of a duplicate/constraint outcome | `IntegrityError` is classified: a duplicate tx hash is idempotent, any other constraint failure is `500` and the ledger stays untouched | `custodial_delivery.py`; `tests/test_custodial_delivery.py` |
| F1 | An expired issuer proposal blocked the single proposal slot forever, so one administrator could freeze issuer changes | A proposal past `expires_at` can be replaced or cancelled by any administrator; active proposals stay proposer-only | `contracts/compliant-id/src/issuer.rs`; `test_expired_issuer_proposal_can_be_replaced_and_executed`, `test_cancel_expired_issuer_change_by_any_admin` |
| F4 | `approve_*` accepted approvals on an already-expired proposal | Approvals on an expired proposal are refused with `ProposalExpired`; recovery and registry behave the same | `test_issuer_approval_rejected_after_expiry`, `test_recovery_approval_rejected_after_expiry`, `test_registry_approval_rejected_after_expiry` |
| F5 | Replacing an expired proposal silently overwrote the previous intent | Replacement emits `IssuerProposalSuperseded` / `RecoveryProposalSuperseded` / `ComplianceProposalSuperseded` with the previous proposer and digest | `test_expired_issuer_proposal_replacement_emits_superseded_event`, `test_expired_recovery_replacement_emits_superseded_event`, `test_expired_registry_replacement_emits_superseded_event` |
| F6 | A non-proposer cancelling a valid issuer proposal got the wrong error (`NotAdmin`) | The issuer path returns `NotProposer`; other families keep `NotAdmin` | `contracts/compliant-id/src/issuer.rs`; `test_cancel_issuer_change_only_by_proposer` |
| F7 | `IssuerProposalCreated` did not expose the window or the committee snapshot, so an indexer could not audit the timelock | The event now carries `execute_after`, `expires_at`, `threshold_snapshot` and `committee_epoch` | `contracts/compliant-id/src/event.rs`; `test_issuer_proposal_created_emits_window_and_snapshot` |
| F10 | The governance documentation did not describe the post-D-10 registry execution and the issuer window/snapshot | `docs/governance-console.md` and `docs/compliance-model.md` were updated | this document plus `docs/governance-console.md` |
| F11 | The registry bootstrap had no end-to-end test (propose → approve → execute → use) | `test_registry_bootstrap_end_to_end` drives the whole path on a live registry stub | `contracts/lunarxy-token/src/test.rs` |

### Residual

| ID | Residual | State |
|---|---|---|
| M-1 | A delivery whose on-chain submission outcome is unknown stays `delivering` and needs manual reconciliation; it is deliberately not retried blindly | Open; documented in `docs/purchase-flow.md` §Delivery recovery |
| M-4 | Rate limiting uses Redis with `maxmemory-policy noeviction`; if Redis is unavailable the limiter fails closed rather than degrading, and the cardinality of keys is accepted as an operational bound | Accepted for this release; the policy is documented in `docs/rate-limits.md` |
| F2 | Originally: a fresh deployment had no compliance registry, so every transfer and mint failed closed until a full M-of-N proposal plus the 72 h timelock completed, and the constructor deliberately did not accept a registry address | **Superseded.** The constructor now takes the registry, the signer key and the payment-token allowlist (eight arguments), validated before anything is written, so a fresh token is usable at construction. Later changes still go through the M-of-N proposals and the timelocks. Residual: the constructor stores the registry as given and does not probe it, while `propose_compliance_registry` does; the backend derives the address from configuration to narrow that. A token upgraded from a revision without the new constructor has no registry and fails closed until the proposal executes. See [`deployment-lifecycle.md`](deployment-lifecycle.md) §9 and [`compliance-model.md`](compliance-model.md) §5.1 and §6 |
| F3 | An upgrade can execute while other proposal families are open; the contract does not force a clean slot, and the proposal structs document that open proposals must be cancelled before upgrading a live contract | Open; unenforced operational precondition |
| F8 | The proposal digest binds the layout and values but not the network or contract address, so the same digest can be replayed against a different deployment | Not exploitable on-chain: an approval still needs the committee's signatures and the proposal must exist in that contract's storage |
| F9 | `execute_compliance_registry` has no reentrancy guard, unlike `execute_recovery`; it calls the proposed registry (`is_compliant` probe) before writing, so a hostile registry could re-enter | Open; the change requires M-of-N approval, but the guard is missing |
| L-2/L-4/L-5/L-6 | Remaining low-severity review notes (defensive depth and cleanup items) | Open; none changes behaviour or leaks data |

D-07 (the 15.3 testnet rehearsal has not run) and D-08 (mainnet deferred by product, mitigated in
code, pending the deployments) remain open as recorded above. F2 is closed: option B was
superseded by the eight-argument constructor, so a fresh token is no longer inert; only a contract
upgraded from a revision without that constructor still waits for the registry proposal to execute.
D-03 and D-06 are resolved (see above).

## Coverage gaps that are not deviations

These have no automated test, but the code path exists; they are listed so a reviewer does not mistake
a green suite for proof.

| Item | Why it is manual | Where |
|---|---|---|
| PL-14 — a `failed` receipt is never promoted to `paid` silently | `confirmations.reconcile_by_hash` only resumes a recorded receipt through an explicit call and a fresh chain read; no test drives a failed-to-paid promotion | `docs/security-test-matrix.md` PL-14 |
| SS-01, SS-02 — no token in script-readable storage | browser inspection; the code is `src/store.ts` in both apps, which persists only non-credential state | `docs/security-test-matrix.md` SS-01, SS-02 |
| DP-07 (browser half) — inline script is refused by the browser | CSP is asserted statically in `csp.test.ts`; the injection check needs a browser | `docs/security-test-matrix.md` DP-07 |
| TG-22 — simple-token status documented | reading `contracts/simple-token/README.md` | `docs/security-test-matrix.md` TG-22 |
| GC-05, GC-06 — timelock and expiry on the console | exercised with proposal fixtures; upgrade, signer-rotation, recovery and compliance-registry proposals all carry `execute_after`/`expires_at` on-chain (`storage_types.rs:145-152,196-201`) | `docs/security-test-matrix.md` GC-05, GC-06 |

## Verification gates

| Gate | State | Consequence |
|---|---|---|
| 15.2 full regression (`make verify`) | passed 2026-12-04 after the post-hardening adversarial review: contracts 290 (72 `compliant-id` + 207 `lunarxy-token` + 11 `simple-token`), backend 550 passed / 4 skipped (3 MySQL opt-in), admin 228, investor 154, `make verify` exit 0 | Every `implemented` row is backed by a test that ran against this tree. Checks that need a person (SS-01/SS-02, DS-06, DS-11…DS-13, DS-22, DP-07's browser half, PL-14, TG-22, GC-05/GC-06, SMQ-18 and the compliance manual checks) were not executed. |
| 15.3 testnet rehearsal | blocked (D-07) | The end-to-end path has never run against a real network; system-level acceptance is pending. |
| 15.4 pre-mainnet key rotation | complete, not executed by design | `docs/pre-mainnet-key-rotation.md` inventories every exposed credential and no rotation was performed; mainnet launch is gated on running it. |

The 2026-12-04 row is the authoritative run and supersedes the 2026-12-03 D-08 run, which already
included D-12, D-09, D-02 and the D-10 closures. D-08 added 12 backend tests in
`tests/test_network_config.py` (8 -> 20), which was the 517 -> 529 difference; it changed no contract,
admin or investor file, so the other suites were unaffected by it.

The contract and admin counts are higher than the D-12 recording (270 -> 280 and 219 -> 228) because
the D-10 work landed after that run: commits `9a2ffbe` and `6537618` added ten `lunarxy-token` tests
(192 -> 202) and nine console tests (admin 219 -> 228). Those counts were already in the tree before
D-08 and are not caused by it.

The 2026-12-04 run adds the adversarial-review work: `9d776b7` added ten contract tests (five
`compliant-id`: 67 -> 72; five `lunarxy-token`: 202 -> 207), and `f6db5e8` added 20 backend test
functions that collect to 21 tests (529 -> 550 passed), moved three MySQL delivery tests into the
skipped count (1 -> 4 skipped), and changed no admin or investor test. This run also executes PL-07
(`tests/test_custodial_delivery.py`), so it no longer appears among the manual checks in the gate row.

The earlier accounting still holds: the D-02 closure added 18 backend tests (15 in
`tests/test_rate_limit_redis.py` and 3 production-store checks in `tests/test_config_startup.py`),
which was the 496 -> 514 difference; the D-12 closure added three backend tests (two in
`tests/test_kyc_compliance.py`, one in `tests/test_compliance_issuer_grants.py`), which was the
514 -> 517 difference, and ten compliant-id tests, which was the 56 -> 66 difference. The residual
closure added the kind-5 digest parity test, `test_issuer_digest_matches_the_console_golden_vectors`
(66 -> 67), and the 23 console tests in `superWebAdminStellar/tests/compliantIdGovernance.test.ts`
that accompany the migrated `CompliantIdAdminGovernance` panel. The WASM size in the "Why a
dependency" bullet of the D-09 entry is from `stellar contract build` in `contracts/lunarxy-token`
before and after that change.

## Method

The appendix was built by reading, not by trusting the task list: `proposal.md`, `design.md`,
`tasks.md` and the eleven spec files of the change; the internal audit of 2026-11-30 and its
triage of 2026-12-03 (summarised in [`security-audit-summary.md`](security-audit-summary.md)); `docs/security-test-matrix.md`; the contract
sources under `stellar_contracts/contracts/*/src`; the backend under `apitokenStellar/`; and both
frontends' `src/services` and `tests`. Test names were matched against the files that contain them.
Where a doc and the code disagreed, the code won and the doc was corrected in the same change
(`AGENTS.md`, `docs/deployment-lifecycle.md`, `stellar_contracts/docs/TEST_COVERAGE.md` and the matrix
rows corrected in this appendix). D-13 was re-checked against the shipped client code on 2026-12-03 and
closed; the appendix and the triage were updated together.

## Related documents

- `docs/security-test-matrix.md` — every spec scenario and decision mapped to a named test or a
  manual check.
- `docs/testnet-rehearsal.md` — the blocked 15.3 procedure and its evidence requirements.
- `docs/pre-mainnet-key-rotation.md` — the 15.4 checklist.
- `docs/compliance-model.md` — the compliance surface referenced by decisions 19-22.
