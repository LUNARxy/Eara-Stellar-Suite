# Security test matrix

> **About identifiers.** The labels used in this document (decision numbers, `D-`, `C-`, `H-` finding ids and task numbers) are the project's internal tracking references. They are kept because tests and other documents cite them as stable labels. The OpenSpec change files they mention are not part of this repository.

Traceability for the `security-hardening` change: every scenario in `openspec/changes/security-hardening/specs/**/spec.md` and every one of the 51 decisions in `proposal.md` maps to a named automated test or an explicit manual check.

## How to read this file

- **ID** is stable; use it in reviews and in the final traceability appendix.
- **Verification** is either a test node (`path::test_name` or `contract:test_name`) or a manual procedure.
- **Kind** is the command family: `pytest`, `cargo test`, `node --test`, `lint`, or `manual` (the row
  names the script or procedure). `manual (Docker)` means a script in the row performs the check but
  needs a Docker daemon.
- **Status** is `exists` for tests present today, `planned` for a named test the owner task must add,
  and `manual` for a check a person performs and records.
- A `planned` row is a commitment, not evidence. When its task lands, flip it to `exists` and run it through `make verify`.

## Commands

```bash
cd apitokenStellar && uv run pytest tests/test_<area>.py::test_name
cd stellar_contracts && cargo test -p <lunarxy-token|compliant-id> test_name
cd superWebAdminStellar && yarn lint   # and the same in superWebStellar
cd superWebAdminStellar && yarn test   # governance, investor-data rendering, CSV, CMS sanitization and CSP
cd superWebStellar && yarn test        # CMS sanitization and CSP
make verify                            # full local set (cargo + pytest + lint + both unit suites)
```

Neither frontend has a browser test harness, but both have a Node-run unit suite (`yarn test`:
`tsc -p tsconfig.test.json && node --test .test-dist/tests/`), so governance-console,
investor-data-rendering, CSV-export, CMS-sanitization and CSP scenarios point at a real test node. The
rendering tests compile the SFC `<template>` block and render it with Vue's SSR renderer; the
sanitization tests install jsdom (`tests/dom.ts`) so DOMPurify runs against a real DOM. Anything that
needs a browser to enforce (the manual half of DP-07, and the browser pass recorded under D-03)
stays a manual check.

## Foundation (already implemented)

| Check | Verification | Kind | Status |
|---|---|---|---|
| Backend harness imports the app on SQLite | `apitokenStellar/tests/test_smoke.py::test_schema_is_created_by_migrations` | pytest | exists |
| Database connection is usable | `apitokenStellar/tests/test_smoke.py::test_database_connection_is_usable` | pytest | exists |
| OpenAPI document is served | `apitokenStellar/tests/test_smoke.py::test_openapi_document_is_served` | pytest | exists |
| Private routers reject anonymous requests | `apitokenStellar/tests/test_smoke.py::test_private_route_rejects_anonymous_requests` | pytest | exists |

## Access control

Spec: `specs/access-control/spec.md`

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| AC-01 | Scoped administrator cannot reach another invest | tests/test_access_control.py::test_scoped_admin_cannot_read_other_invest | pytest | exists | 9.2 |
| AC-02 | Superadmin is not limited by scope | tests/test_access_control.py::test_superadmin_reads_any_invest | pytest | exists | 9.1 |
| AC-03 | Missing scope denies | tests/test_access_control.py::test_missing_scope_denies | pytest | exists | 9.1 |
| AC-04 | Scoped administrator cannot deploy another invest | tests/test_access_control.py::test_scoped_admin_cannot_deploy_other_invest | pytest | exists | 9.2 |
| AC-05 | Scoped administrator cannot run governance elsewhere | tests/test_access_control.py::test_scoped_admin_cannot_run_governance_elsewhere | pytest | exists | 9.2 |
| AC-06 | Cross-tenant attempt is recorded and rejected | tests/test_access_control.py::test_cross_tenant_attempts_are_audited | pytest | exists | 9.2 |
| AC-07 | Investor cannot read another investor's position | tests/test_access_control.py::test_investor_portfolio_ignores_foreign_user_filter | pytest | exists | 9.3 |
| AC-08 | Investment filter alone does not widen access | tests/test_access_control.py::test_invest_filter_does_not_widen_portfolio | pytest | exists | 9.3 |
| AC-09 | Administrative read uses a scoped endpoint | tests/test_access_control.py::test_admin_portfolio_endpoint_requires_scope | pytest | exists | 9.3 |
| AC-10 | Mismatched parent returns not found | tests/test_access_control.py::test_child_under_foreign_parent_returns_404 | pytest | exists | 9.4 |
| AC-11 | Cross-parent mutation is refused | tests/test_access_control.py::test_cross_parent_mutation_refused | pytest | exists | 9.4 |
| AC-12 | Orphaned child cannot be created | tests/test_access_control.py::test_orphan_child_create_refused | pytest | exists | 9.4 |

## Client API contract

Spec: `specs/client-api-contract/spec.md`

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| CAC-01 | Validation failure names the field, not the value | `tests/test_error_envelope.py::test_validation_failure_names_the_field_not_the_value` | pytest | exists | 12.5 |
| CAC-02 | Unexpected failure returns a traceable generic error | `tests/test_error_envelope.py::test_unhandled_error_is_generic_and_traceable` | pytest | exists | 12.5 |
| CAC-03 | Secret is never echoed | `tests/test_error_envelope.py::test_validation_failure_names_the_field_not_the_value` (the submitted marker is asserted absent from the body), `tests/test_error_envelope.py::test_database_failure_never_leaks_sql_or_parameters` | pytest | exists | 12.5 |
| CAC-04 | Special characters are encoded | `superWeb*/tests/apiClient.test.ts::encodes &, ?, /, # and space in a free-text segment`, `::encodes every special character and drops empty values` | `node --test` | exists | 12.4 |
| CAC-05 | Malformed identifier is rejected locally | `superWeb*/tests/apiClient.test.ts::rejects a malformed identifier instead of building a path`, `::refuses to build a request for a malformed identifier` | `node --test` | exists | 12.4 |
| CAC-06 | Requests bypass no shared client | `superWeb*/tests/apiClient.test.ts::no service builds a URL by hand` (static scan of `src/services`), `::uses structured params and apiPath everywhere` | `node --test` | exists | 12.4 |
| CAC-07 | Server error is surfaced with its message | `superWeb*/tests/apiError.test.ts::keeps the server message, code and request id` | `node --test` | exists | 12.5 |
| CAC-08 | Network failure is distinguished | `superWeb*/tests/apiError.test.ts::distinguishes a network failure and keeps its message`, `::normalizes a network failure raised by the transport` | `node --test` | exists | 12.5 |
| CAC-09 | Timeout is distinguished | `superWeb*/tests/apiError.test.ts::distinguishes a timeout by code`, `::distinguishes a timeout by message when the code is absent` | `node --test` | exists | 12.5 |
| CAC-10 | Both frontends behave the same | The same `apiClient.test.ts` and `apiError.test.ts` suites run in `superWebAdminStellar/` and `superWebStellar/`; `make verify` runs both | `node --test` | exists | 12.5 |
| CAC-11 | Signature is not logged | `superWeb*/tests/logging.test.ts::never prints a signature it is given under a sensitive key`, `::every source file except the logger avoids the console` | `node --test` | exists | 12.6 |
| CAC-12 | Lint blocks sensitive logging | `superWeb*/tests/logging.test.ts::rejects the signature response itself` (runs the real `eslint-rules/no-sensitive-logging` rule over a violation fixture and clean code) | `node --test` | exists | 12.6 |
| CAC-13 | Missing parent resource returns 404 | `tests/test_invest_phases_status.py::test_update_missing_invest_returns_404` | pytest | exists | 12.7 |
| CAC-14 | Invalid input is not reported as not found | `tests/test_invest_phases_status.py::test_update_inverted_dates_returns_400`, `::test_create_inverted_dates_returns_400` | pytest | exists | 12.7 |

## Compliance registry

Spec: `specs/compliance-registry/spec.md`

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| CR-01 | Approval does not create a global issuer | tests/test_kyc_compliance.py::test_kyc_approval_writes_platform_attributed_record (asserts no issuer was added and the investor wallet is not in the trusted set) | pytest | exists | 6.1 |
| CR-02 | Platform issuer writes the record | tests/test_kyc_compliance.py::test_kyc_approval_writes_platform_attributed_record (the signing key resolves to the platform public key, never the investor wallet) | pytest | exists | 6.2 |
| CR-03 | Existing investor grants are reported for governed removal and records reissued | tests/test_compliance_issuer_grants.py::test_run_reports_and_reissues_idempotently (plus `::test_dry_run_plans_without_writing`, `::test_run_fails_closed_when_platform_issuer_is_untrusted`, `::test_unreadable_registry_fails_closed`); the job never revokes, so the fixture registry confirms the reported plan | pytest | exists | 6.3 |
| CR-04 | Single administrator cannot change the registry | compliant-id:test_single_admin_cannot_change_registry | cargo test | exists | 14.1 |
| CR-05 | Administrator change is timelocked and emitted | compliant-id:test_admin_change_timelocked_and_emitted | cargo test | exists | 14.1 |
| CR-06 | Lost administrator can be recovered | compliant-id:test_lost_administrator_recovery (plus `test_remove_admin_respects_minimum_set`) | cargo test | exists | 14.1 |
| CR-07 | Removed issuer's certificate is ignored | compliant-id:test_removed_issuer_certificate_ignored | cargo test | exists | 14.2 |
| CR-08 | Epoch advance invalidates old certificates | compliant-id:test_epoch_advance_invalidates_certificates (plus `test_epoch_advance_o1_with_many_records`) | cargo test | exists | 14.3 |
| CR-09 | Cached approval does not override chain | tests/test_compliance.py::test_cached_kyc_does_not_override_chain | pytest | exists | 6.6 |
| CR-10 | Registry failure denies | tests/test_compliance.py::test_registry_failure_denies | pytest | exists | 6.6 |
| CR-11 | Country mismatch is denied | tests/test_compliance.py::test_country_mismatch_denied | pytest | exists | 6.6 |
| CR-12 | Approval uses the country-aware check | tests/test_compliance.py::test_approval_uses_country_aware_check | pytest | exists | 6.6 |
| CR-13 | Transfer to a non-compliant address is refused | lunarxy-token:test_transfer_to_non_compliant_refused (plus `test_transfer_by_non_compliant_holder_refused`, `test_transfer_from_non_compliant_sender_refused`, `test_transfer_from_non_compliant_recipient_refused`) | cargo test | exists | 14.4 |
| CR-14 | Mint to a non-compliant recipient is refused | lunarxy-token:test_mint_to_non_compliant_refused (plus `test_mint_with_token_to_non_compliant_refused`) | cargo test | exists | 14.4 |
| CR-15 | Registry pause blocks token movement | lunarxy-token:test_registry_pause_blocks_token_movement (plus `test_registry_unreachable_denies_movement`, `test_registry_not_configured_denies_movement`, `test_registry_without_pause_entry_point_still_enforces_compliance`) | cargo test | exists | 14.4 |
| CR-16 | Registry address change is governed | lunarxy-token:test_registry_address_change_requires_threshold (plus `test_registry_change_requires_the_whole_threshold`, `test_registry_change_expires`, `test_registry_change_executes_once_and_requires_an_admin`, `test_registry_change_stale_committee_rejected`, `test_registry_change_revalidates_the_target_at_execution`, `test_registry_change_approval_binds_to_the_digest`, `test_registry_change_requires_admin`, `test_registry_change_cancel_only_by_proposer`, `test_registry_approval_rejected_after_expiry`, `test_expired_registry_replacement_emits_superseded_event`, `test_registry_bootstrap_end_to_end`) | cargo test | exists | 14.5 (D-10) |
| CR-17 | Burn paths require compliance | lunarxy-token:test_burn_by_non_compliant_holder_refused (plus `test_burn_by_compliant_holder_succeeds`, `test_burn_from_by_non_compliant_holder_refused`, `test_burn_from_by_compliant_holder_succeeds`, `test_burn_denied_when_registry_paused`, `test_burn_denied_when_registry_unreachable`, `test_burn_denied_when_registry_not_configured`, `test_token_pause_still_blocks_a_compliant_burn`, `test_recovery_burn_is_exempt_from_compliance`) | cargo test | exists | 14.4 |
| CR-18 | Issuer add/remove requires the M-of-N threshold and the 72 h timelock | compliant-id:test_issuer_change_adds_after_threshold_and_emits, `::test_issuer_change_requires_threshold`, `::test_issuer_change_timelocked`, `::test_issuer_change_expires`, `::test_expired_issuer_proposal_can_be_replaced_and_executed`, `::test_cancel_expired_issuer_change_by_any_admin`, `::test_issuer_approval_rejected_after_expiry` | cargo test | exists | 14.1 |
| CR-19 | Issuer change is digest-bound, committee-scoped and revalidated at execution | compliant-id:test_issuer_change_hash_mismatch_rejected, `::test_issuer_change_duplicate_approval_rejected`, `::test_issuer_change_stale_committee_rejected`, `::test_issuer_change_proposal_slot_is_single`, `::test_issuer_change_revalidated_at_execution`, `::test_remove_issuer_change_revalidated_at_execution`, `::test_cancel_issuer_change_only_by_proposer`, `::test_expired_issuer_proposal_replacement_emits_superseded_event`, `::test_issuer_proposal_created_emits_window_and_snapshot`; digest parity pinned on both sides by `::test_issuer_digest_matches_the_console_golden_vectors` and `superWebAdminStellar/tests/compliantIdGovernance.test.ts` (same four kind-5 golden hashes) | cargo test, node | exists | 14.1 |
| CR-20 | The backend never grants or revokes issuer authority itself | tests/test_kyc_compliance.py::test_kyc_approval_fails_closed_when_platform_issuer_is_untrusted, `::test_kyc_approval_fails_closed_when_registry_read_fails`, tests/test_compliance_issuer_grants.py::test_run_reports_and_reissues_idempotently | pytest | exists | 6.3 |

Documentation cross-check for task 14.6 (not a spec scenario, so no matrix ID): re-read
[`compliance-model.md`](compliance-model.md) against `compliant-id/src/{contract,admin,governance,
issuer,upgrade,storage_types}.rs`, `scripts/set-issuer.sh`, `lunarxy-token/src/{compliance,contract}.rs`
and `apitokenStellar/api/v1/services/{compliance,compliance_maintenance}.py`. Entry-point names, error
variants, the 3–5 bound, the 72 h timelock, the 7-day validity, the `MIN_COMPLIANCE_LEVEL = 1` floor
and the fail-closed matrix are the claims most likely to drift; a diff is a documentation bug and the
code wins.


Behavioral checks for the compliance surface that no spec scenario names explicitly. They are tracked
here so they are not lost; the semantic description is in [`compliance-model.md`](compliance-model.md).

| Check | Verification | Kind | Status | Task |
|---|---|---|---|---|
| Constructor rejects an out-of-bounds or duplicate administrator set | `compliant-id:test_constructor_rejects_too_few_admins`, `::test_constructor_rejects_too_many_admins`, `::test_constructor_rejects_zero_threshold`, `::test_constructor_rejects_duplicate_admins` | cargo test | exists | 14.1 |
| Issuer write path enforces level, expiry and issuer authority | `compliant-id:test_set_compliance`, `::test_set_compliance_not_trusted_issuer`, `::test_set_compliance_invalid_level`, `::test_set_compliance_invalid_expiration`, `::test_set_compliance_update_existing` | cargo test | exists | 14.2 |
| Suspend preserves the record and requires an existing one | `compliant-id:test_suspend_user`, `::test_suspend_user_not_found`, `::test_suspend_user_not_trusted_issuer` | cargo test | exists | 14.3 |
| Revoke advances the epoch and requires an existing record | `compliant-id:test_revoke_user`, `::test_revoke_user_not_found` | cargo test | exists | 14.3 |
| Reads deny on not-verified, expired, absent or restricted-country records | `compliant-id:test_is_compliant_verified`, `::test_is_compliant_not_verified`, `::test_is_compliant_no_record`, `::test_is_compliant_expired`, `::test_check_compliance_with_country_restricted`, `::test_check_compliance_with_country_not_compliant`, `::test_check_compliance_with_country_no_record`, `::test_check_compliance_with_country_expired` | cargo test | exists | 14.2 |
| Approvals are digest-bound and committee changes invalidate open proposals | `compliant-id:test_proposal_hash_mismatch_rejected`, `::test_duplicate_approval_rejected`, `::test_committee_change_invalidates_open_proposals` | cargo test | exists | 14.1 |
| Token's compiled compliance floor is level 1 | `lunarxy-token:test_min_compliance_level_is_one` | cargo test | exists | 14.4 |
| Multiple issuers can write for the same subject | `compliant-id:test_multiple_issuers`, `::test_full_lifecycle` | cargo test | exists | 14.2 |
| Paused registry still accepts revoke/suspend (deny-only writes) | Code inspection: `suspend_user` / `revoke_user` have no `read_paused` gate; `test_pause_and_unpause_require_threshold` covers the read denial and the `set_compliance` refusal but not these two | manual | manual | 14.6 |
| Backend read failure and stale-wallet records deny | `apitokenStellar/tests/test_compliance.py::test_record_read_failure_denies`, `::test_stale_wallet_is_not_used` | pytest | exists | 6.6 |
| KYC approval without a country is refused | `apitokenStellar/tests/test_kyc_compliance.py::test_kyc_approval_without_country_is_refused` | pytest | exists | 6.2 |
| Registry failure aborts a KYC approval instead of recording it locally | `apitokenStellar/tests/test_kyc_compliance.py::test_registry_failure_aborts_approval` | pytest | exists | 6.2 |
| Issuer-grant remediation CLI dry run exits cleanly | `apitokenStellar/tests/test_compliance_issuer_grants.py::test_cli_dry_run_exit_code` | pytest | exists | 6.3 |
| Deploy script requires an explicit administrator set and threshold | Manual: `stellar_contracts/scripts/deploy-compliant-id.sh deploy` with neither `--admins` nor `--admin-keys`, then with `--admins` and no `--threshold`; both fail before building | manual | manual | 14.6 |

## Data protection

Spec: `specs/data-protection/spec.md`

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| DP-01 | Markup in a profile field is displayed literally | `superWebAdminStellar/tests/investorDataRendering.test.ts::investor data is rendered as text` plus the markup-safety guard over every admin view | `node --test` | exists | 11.1 |
| DP-02 | CSV export does not build DOM | `superWebAdminStellar/tests/csv.test.ts::buildCsv` | `node --test` | exists | 11.2 |
| DP-03 | Backend rejects unsafe profile content | `tests/test_cms_sanitization.py::test_kyc_rejection_reason_is_plain_text` (markup in a KYC reason is normalized to text before storage); the plain-text rule itself in `tests/test_html_sanitizer.py::test_kyc_text_never_keeps_markup` | pytest | exists | 11.3 |
| DP-04 | Script tag is stripped | `tests/test_html_sanitizer.py::test_cms_payloads_are_stripped` (script, style, iframe, SVG, MathML, form cases), `tests/test_cms_sanitization.py::test_stored_row_without_print_is_sanitized_on_serve` (serve path) and `superWeb*/tests/cmsSanitization.test.ts::CMS sanitizer removes executable payloads` + `SafeHtml renders hostile CMS content without executable nodes` | pytest + `node --test` | exists | 11.3 |
| DP-05 | Event-handler attribute is stripped | `tests/test_html_sanitizer.py::test_cms_payloads_are_stripped` (`onclick`, `onerror`, `onload`, `onmouseover`, `javascript:` and `java\tscript:` cases) and the same `cmsSanitization.test.ts` render proof, which rejects any `on*` attribute in the sanitized DOM | pytest + `node --test` | exists | 11.3 |
| DP-06 | KYC text is never interpreted as HTML | `tests/test_html_sanitizer.py::test_kyc_text_never_keeps_markup`, `tests/test_cms_sanitization.py::test_kyc_rejection_reason_is_plain_text`, and `superWeb*/tests/cmsSanitization.test.ts::KYC text is interpolated, never bound to an HTML sink` (static rule over both apps: any `v-html` bound to a KYC field fails) | pytest + `node --test` | exists | 11.3 |
| DP-07 | CSP blocks inline script | `superWeb*/tests/csp.test.ts::production CSP` (no `unsafe-inline`/`unsafe-eval` in `script-src`, no inline script or style attribute in `index.html`) plus a built-bundle check (`grep -o 'script-src [^;]*' dist/index.html` → `script-src 'self'`). Manual: inject an inline script past sanitization in both apps and confirm the browser refuses it | `node --test` + manual | exists | 11.3 |
| DP-08 | Bearer token never appears in logs | tests/test_request_logging.py::test_authorization_header_and_login_body_never_reach_the_log | pytest | exists | 7.3 |
| DP-09 | Sensitive body is not logged | tests/test_request_logging.py::test_kyc_and_payment_bodies_never_reach_the_log | pytest | exists | 7.3 |
| DP-10 | Error logging is redacted | tests/test_request_logging.py::test_request_log_has_only_allowlisted_fields (the record's key set is pinned to the seven allowlisted fields, so no header, query or body can be added) | pytest | exists | 7.3 |
| DP-11 | Oversized upload is rejected before reading | tests/test_uploads.py::test_oversized_upload_rejected_before_body_read (plus `test_oversized_chunked_upload_aborts_midstream` and `test_oversized_multipart_request_is_413_end_to_end`) | pytest | exists | 11.4 |
| DP-12 | Malformed file is rejected early | tests/test_uploads.py::test_magic_bytes_mismatch_rejected | pytest | exists | 11.4 |
| DP-13 | Pathological PDF is bounded | tests/test_uploads.py::test_pathological_pdf_limits_and_temp_cleanup | pytest | exists | 11.4 |
| DP-14 | Worker exhaustion is contained | tests/test_uploads.py::test_bounded_concurrency_rejects_when_slots_are_full; Manual: concurrent upload soak against the bounded worker; confirm the queue limit holds and memory stays bounded | pytest | exists | 11.4 |
| DP-15 | Document is unreadable at rest | tests/test_kyc_documents.py::test_ciphertext_unreadable_without_vault_key (plus `test_upload_path_stores_ciphertext_and_no_plaintext` and `test_upload_fails_closed_when_vault_is_down`) | pytest | exists | 11.5 |
| DP-16 | Direct static access fails | tests/test_kyc_documents.py::test_static_kyc_path_forbidden; Manual: confirm the deployed proxy has no `private/` location | pytest | exists | 11.5 |
| DP-17 | Access is time-limited and audited | tests/test_kyc_documents.py::test_signed_url_expires_and_audits_access (plus `test_signed_url_does_not_work_for_another_principal` and `test_profile_returns_signed_urls_instead_of_bytes`) | pytest | exists | 11.5 |
| DP-18 | Retention deletes the document | tests/test_kyc_documents.py::test_retention_deletes_document (plus `test_retention_keeps_unexpired_documents` and `test_backup_is_encrypted_and_restores`); Manual: delete expired backup archives per the retention policy in docs/kyc-protection.md | pytest + manual | exists | 11.5 |
| DP-19 | Upload is scanned when a scanner is configured | tests/test_antivirus.py::test_hook_is_invoked_on_upload_when_configured | pytest | exists | 11.6 |
| DP-20 | A failed or rejecting scan blocks the file | tests/test_antivirus.py::test_infected_file_is_blocked_and_removed (plus `test_scanner_failure_blocks_the_file` and `test_required_without_scanner_blocks_the_file`) | pytest | exists | 11.6 |
| DP-21 | Style attribute slot is closed | `superWeb*/tests/csp.test.ts::blocks markup style attributes and leaves only CSSOM writes` (asserts `style-src 'self'`, `style-src-elem 'self'`, `style-src-attr 'none'` and no `'unsafe-inline'` anywhere) plus `tests/test_html_sanitizer.py::test_cms_payloads_are_stripped` (`style=` removed, `<style>` dropped with content) and the `cmsSanitization.test.ts` render proof, which rejects any surviving `style` attribute | pytest + `node --test` | exists | 11.3 |
| DP-22 | No inline style allowance remains | `superWeb*/tests/csp.test.ts::production CSP` (the same policy used for DP-07/DP-21: `script-src 'self'`, no `unsafe-inline`, no `unsafe-eval`, `style-src-attr 'none'`), so there is no style allowance left; the CSSOM writes that remain are not governed by CSP and are documented as maintainability/SSR debt in `docs/content-sanitization.md` | `node --test` | exists | 11.3 |
| DP-23 | Source has no markup style surface | `superWeb*/tests/cspStyleSurface.test.ts` (fails on `style=` in JSON/JS/TS/Vue-script, `setAttribute('style')`, `attr('style')` or `cssText`; ignores static `<template style="...">` attributes, which are CSSOM) | `node --test` | exists | 11.3 |

Documentation cross-check for task 11.7 (not a spec scenario, so no matrix ID): re-read
`docs/data-handling.md` against `apitokenStellar/config.py` (upload, antivirus and KYC settings),
`docker/proxy/nginx.conf` (`client_max_body_size 10m`) and the seven-field record built in `main.py`.
Every number and flag must agree; a diff is a documentation bug, and the doc is the source reviewers
are expected to trust.

## Deployment security

Spec: `specs/deployment-security/spec.md`

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| DS-01 | Missing production secret stops startup | tests/test_config_startup.py::test_missing_jwt_secret_fails_startup | pytest | exists | 7.1 |
| DS-02 | Test key is rejected in production | tests/test_config_startup.py::test_production_rejects_test_secret | pytest | exists | 7.1 |
| DS-03 | Default administrator is not created | tests/test_admin_bootstrap.py::test_missing_credentials_create_no_account, `::test_default_or_weak_password_is_refused` | pytest | exists | 7.2 |
| DS-04 | API token cannot read unrelated secrets | `docker/tests/verify_vault_policies.sh` (`api cannot read unrelated secrets`, `seed cannot read unrelated secrets`, `deploy cannot read unrelated secrets`) | manual (Docker) | exists | 12.1 |
| DS-05 | Root token is not required at runtime | `docker/tests/verify_vault_policies.sh` (`no root token is written to the shared data volume`, the three policy-set checks); Manual: `docker inspect` each runtime container and confirm no root Vault token or `VAULT_DEV_TOKEN` value is a root token | manual (Docker) | exists | 12.1 |
| DS-06 | Denied read is explicit | Code inspection: `vault/vault_client.py` maps a denied operation to `SecretPermissionError` and has no fallback path; `docker/tests/verify_vault_policies.sh` proves Vault denies. No Python test covers the exception mapping today | manual | manual | 12.1 |
| DS-07 | Concurrent deploys produce one contract | tests/test_deployment.py::test_concurrent_deploys_claim_once | pytest | implemented | 10.1 |
| DS-08 | Retry reuses the signer | tests/test_deployment.py::test_retry_reuses_stored_signer | pytest | implemented | 10.2 |
| DS-09 | Orphaned deployment is reconciled | tests/test_deployment.py::test_reconcile_orphaned_deployment | pytest | implemented | 10.3 |
| DS-10 | Console reflects backend state only | tests/test_deployment.py::test_client_cannot_set_deploy_state | pytest | implemented | 10.4 |
| DS-11 | Pending migration blocks startup | Manual: `api/v1/db_revision.py::assert_database_is_current` runs at import; start against a database whose `alembic_version` is behind and confirm the process exits with `Database schema is not at the expected Alembic revision` (documented in `apitokenStellar/README.md`) | manual | manual | 2.3 |
| DS-12 | Application user cannot change schema | Manual: as the application MySQL user, run CREATE TABLE and ALTER TABLE; both are denied | manual | manual | 2.5 |
| DS-13 | Empty database is built by migrations | Manual: `docker compose up` against an empty MySQL volume; `api-migrate` runs `python -m alembic upgrade head` and the API starts (commands in `apitokenStellar/README.md`) | manual | manual | 2.2 |
| DS-14 | Schema creation is not implicit | Code inspection: no `Base.metadata.create_all()` remains in `main.py` or any import path; `tests/test_smoke.py::test_schema_is_created_by_migrations` asserts the tables exist after the migrated fixture (no test asserts the absence of DDL on import) | manual + pytest | exists | 2.4 |
| DS-15 | Secret does not appear in process arguments | tests/test_deploy_scripts.py::test_no_secret_in_process_arguments | pytest | exists | 12.8 |
| DS-16 | Tracing is disabled around secrets | tests/test_deploy_scripts.py::test_xtrace_disabled_around_secret_use | pytest | exists | 12.8 |
| DS-17 | Temporary secret material is removed | tests/test_deploy_scripts.py::test_temp_secret_files_removed_on_exit_and_failure | pytest | exists | 12.8 |
| DS-18 | Container runs unprivileged | `docker/tests/verify_prod_image.sh` (runtime probe: `id -u` is 10001, `CapEff: 000…0`, `NoNewPrivs: 1`) | manual (Docker) | exists | 12.2 |
| DS-19 | Root filesystem is read-only | `docker/tests/verify_prod_image.sh` (writes to `/app` and `/usr/local/bin` fail; `/tmp` succeeds) | manual (Docker) | exists | 12.2 |
| DS-20 | Image contains no development material | `docker/tests/verify_prod_image.sh` (`find` for `.env`, logs, uploads, keys, `root-token` is empty; no gcc/git/curl/wget) | manual (Docker) | exists | 7.4 |
| DS-21 | Build context is restricted | tests/test_image_hygiene.py::test_dockerignore_excludes_secrets_logs_uploads, `::test_dockerfile_copies_an_explicit_allowlist` | pytest | exists | 7.4 |
| DS-22 | Mainnet launch is gated on rotation | Manual: `docs/pre-mainnet-key-rotation.md` is complete (K-01–K-22 plus the redeploy items) and no entry has been executed; re-verify before launch | manual | manual | 15.4 |
| DS-23 | Development keys are not reused | tests/test_config_startup.py::test_production_rejects_test_secret, `::test_production_rejects_compose_default_secret` | pytest | exists | 7.1 |

Documentation cross-check for task 12.9 (not a spec scenario, so no matrix ID): the operational docs for
this phase are [`stellar-network.md`](stellar-network.md), [`production-containers.md`](production-containers.md)
and [`api-client-conventions.md`](api-client-conventions.md), plus the corrected
[`environments.md`](environments.md). Each was re-read against `apitokenStellar/config.py`
(`STELLAR_NETWORKS`, `resolve_stellar_network`, `_native_sac_contract_id`),
`docker-compose.prod.yml`, `docker/backend.prod.Dockerfile`, `docker/vault/policies/*.hcl`,
`docker/tests/verify_prod_image.sh`, `docker/tests/verify_vault_policies.sh`,
`apitokenStellar/api/v1/error_envelope.py`, `apitokenStellar/main.py` and both apps'
`src/services/{Http-common,apiPath,apiError,logger}.ts` and `eslint-rules/no-sensitive-logging.js`.
A diff between a doc and those files is a documentation bug; the code wins.

## Financial ledger

Spec: `specs/financial-ledger/spec.md`

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| FL-01 | Float input is refused | tests/test_money.py::test_to_minor_rejects_invalid_inputs | pytest | implemented | 5.1 |
| FL-02 | Boundary conversion is explicit | tests/test_money.py::test_to_minor_quantizes_half_up_once | pytest | implemented | 5.1 |
| FL-03 | Negative claim is rejected | tests/test_wallet_ledger.py::test_insufficient_debit_does_not_change_balance | pytest | implemented | 5.2 |
| FL-04 | Zero and non-finite values are rejected | tests/test_money.py::test_to_minor_rejects_invalid_inputs | pytest | implemented | 5.1 |
| FL-05 | Concurrent debits cannot overdraw | tests/test_wallet_ledger.py::test_concurrent_debits_cannot_overdraw | pytest | implemented | 5.2 |
| FL-06 | Database rejects a negative balance | tests/test_wallet_ledger.py::test_database_rejects_a_negative_balance | pytest | implemented | 5.2 |
| FL-07 | Repeated command returns the original result | tests/test_idempotency.py::test_repeated_command_returns_original_and_runs_once | pytest | implemented | 5.3 |
| FL-08 | Duplicate distribution is refused | tests/test_distributions.py::test_duplicate_distribution_is_refused | pytest | implemented | 5.5 |
| FL-09 | Quota cannot be oversold | tests/test_quota.py::test_last_unit_cannot_be_oversold | pytest | implemented | 5.4 |
| FL-10 | Reservation and order commit together | tests/test_quota.py::test_failed_order_write_rolls_back_reservation | pytest | implemented | 5.4 |
| FL-11 | Retry reuses computed amounts | tests/test_distributions.py::test_retry_skips_paid_items_and_never_recalculates | pytest | implemented | 5.5 |
| FL-12 | Completed items are not paid twice | tests/test_distributions.py::test_paid_distribution_is_not_processed_twice | pytest | implemented | 5.5 |
| FL-13 | One ledger movement per payment/distribution path | tests/test_ledger_paths.py (fiat, wallet validation, close project); test_receipts.py, test_idempotency.py, test_distributions.py | pytest | implemented | 5.6 |

## Governance console

Spec: `specs/governance-console/spec.md`. Design and deploy notes: `docs/governance-console.md`.

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| GC-01 | Approval carries the reviewed hash | `lunarxy-token:test_golden_proposal_digests`, `lunarxy-token:test_proposal_hash_is_stable_across_approvals`; `superWebAdminStellar/tests/governanceGuard.test.ts::matches the golden vectors shared with the contract` | cargo test, node | exists | 10.5 |
| GC-02 | Changed proposal is refused | `lunarxy-token:test_stale_hash_from_a_replaced_upgrade_proposal_is_rejected`, `lunarxy-token:test_approve_admin_proposal_rejects_a_different_proposal`; `governanceGuard.test.ts::refuses an approval when the proposal hash changed after it was displayed` | cargo test, node | exists | 10.5 |
| GC-03 | Displayed values come from a fresh read | `governanceGuard.test.ts::refuses when the on-chain hash drifted from the displayed values even without a field diff` (the review is rebuilt from a contract read taken at signing time) | node | exists | 10.5 |
| GC-04 | Mismatch aborts signing | `governanceGuard.test.ts::refuses an approval when the proposal hash changed after it was displayed`, `::refuses when the contract does not return a digest`, `::refuses when the proposal is gone` | node | exists | 10.5 |
| GC-05 | Execution is unavailable before the window | `governanceGuard.test.ts::shows the remaining timelock and blocks execution before the window` | node | exists | 10.5 |
| GC-06 | Expired proposal cannot be executed | `governanceGuard.test.ts::refuses an expired proposal`, `::reports a proposal past its expiry as expired` | node | exists | 10.5 |

The console reads `execute_after` / `expires_at` from the proposal it is reviewing. Upgrade and
signer-rotation proposals carry both (`storage_types.rs:145-152,196-201`); admin, threshold and
unpause proposals do not, so GC-05 and GC-06 are exercised with proposal fixtures rather than a
live window. The approval-hash binding itself is enforced on-chain and covered by the contract tests above.

## Invest contract registry

Spec: `specs/invest-contract-registry/spec.md`

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| ICR-01 | Client reads the recorded state | tests/test_deployment.py::test_invest_payload_reports_recorded_deploy_state | pytest | implemented | 10.4 |
| ICR-02 | Client cannot mark an invest deployed | tests/test_deployment.py::test_client_cannot_set_deploy_state | pytest | implemented | 10.4 |
| ICR-03 | Failed deployment is reported as failed | tests/test_deployment.py::test_failed_deployment_served_as_failed | pytest | implemented | 10.4 |
| ICR-04 | Contract id is recorded once | tests/test_deployment.py::test_contract_id_recorded_once | pytest | implemented | 10.3 |
| ICR-05 | Mismatch is detected | tests/test_deployment.py::test_reconcile_reports_wasm_mismatch | pytest | implemented | 10.3 |

## Purchase lifecycle

Spec: `specs/purchase-lifecycle/spec.md`

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| PL-01 | Fiat order reaches confirmed | tests/test_orders.py::test_proof_upload_then_approval_confirms, `::test_fiat_issue_uses_user_mint_and_records_position` | pytest | exists | 4.1 |
| PL-02 | Fiat order cannot skip verification | tests/test_orders.py::test_reject_transition_and_no_skipping, `::test_order_cannot_be_approved_without_proof` | pytest | exists | 4.1 |
| PL-03 | Administrator mint is not a purchase path | tests/test_orders.py::test_no_purchase_path_calls_administrator_mint | pytest | exists | 4.2 |
| PL-04 | Crypto purchase credits the paying wallet | tests/test_orders.py::test_crypto_signature_is_237_byte_tag2_and_credits_wallet | pytest | exists | 4.3 |
| PL-05 | Crypto purchase is not treated as a fiat order | tests/test_orders.py::test_crypto_signature_is_237_byte_tag2_and_credits_wallet (the order stays `crypto/submitted` and no custodial position exists) | pytest | exists | 4.3 |
| PL-06 | Reconciliation detects an over-allocated position | tests/test_reconciliation.py::test_over_allocated_report_blocks_new_positions | pytest | exists | 4.8 |
| PL-07 | Delivery from treasury is a separate transfer | tests/test_custodial_delivery.py (32 tests: full and partial delivery move only `available_amount` into `delivered_amount`; per-key and per-tx-hash idempotency with a mandatory `Idempotency-Key`; amount bounds; order-country compliance; confirmed order, paid receipt and consistent position; active wallet binding re-checked before signing; on-chain compliance and registry outage; on-chain failure and unknown outcome leave the ledger untouched; single-flight `held -> delivering` claim; invest scope) plus `tests/test_custodial_delivery_mysql.py` (3 opt-in MySQL tests: delivered-state transition, available-total invariant and duplicate-hash rollback) | pytest | exists | 4.2 |
| PL-08 | Unrelated transaction is rejected | tests/test_receipts.py::test_verifier_rejects_each_mismatched_field, `::test_parser_rejects_non_mint_functions` | pytest | exists | 4.4 |
| PL-09 | Wrong network is rejected | tests/test_receipts.py::test_verifier_rejects_wrong_network | pytest | exists | 4.4 |
| PL-10 | Amount discrepancy is rejected | tests/test_receipts.py::test_mismatched_amount_is_rejected_without_credit | pytest | exists | 4.4 |
| PL-11 | Replayed hash does not double-credit | tests/test_receipts.py::test_successful_confirmation_credits_once, `::test_transaction_hash_is_unique_across_orders` | pytest | exists | 4.5 |
| PL-12 | Concurrent submissions credit once | tests/test_receipts.py::test_two_workers_cannot_both_claim_the_receipt, `::test_processing_lease_blocks_duplicate_work` | pytest | exists | 4.5 |
| PL-13 | Interrupted payment resumes | tests/test_receipts.py::test_processing_lease_blocks_duplicate_work (a stale `processing` lease is resumed, not duplicated) | pytest | exists | 4.6 |
| PL-14 | Failed payment does not become paid silently | Manual: a `failed` receipt is never promoted automatically; `reconcile_by_hash` only resumes a recorded receipt through an explicit call and a fresh chain read (`api/v1/services/confirmations.py`). No test drives a failed -> paid promotion today | manual | manual | 4.7 |
| PL-15 | Success without backend receipt stays pending | tests/test_receipts.py::test_reconcile_unknown_hash_has_no_receipt, `::test_reconcile_by_hash_resumes_pending` | pytest | exists | 4.7 |
| PL-16 | On-chain failure marks the order failed | tests/test_receipts.py::test_on_chain_failure_marks_the_order_failed | pytest | exists | 4.7 |
| PL-17 | Submission returns pending | tests/test_receipts.py::test_successful_confirmation_credits_once (asserts the `202` acknowledgement and the `order_id` clients poll) | pytest | exists | 4.6 |
| PL-18 | Malformed hash is rejected synchronously | tests/test_receipts.py::test_malformed_hash_is_rejected_synchronously | pytest | exists | 4.6 |
| PL-19 | Repeated polls do not duplicate work | tests/test_receipts.py::test_repeated_polls_do_not_duplicate_work | pytest | exists | 4.6 |

## Session security

Spec: `specs/session-security/spec.md`

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| SS-01 | Refresh token is not readable by script | Manual: inspect `localStorage` keys `earastellar` / `earastellar_admin`, `sessionStorage` and `document.cookie` in both apps after login; the only token-shaped value is `csrf_token` (not a credential), `eara_refresh` is `HttpOnly` and absent from `document.cookie`, and no `token`/`token_refresh` key is written | manual | manual | 8.1 |
| SS-02 | Access token is not persisted | Manual: log in and reload both apps; DevTools shows one boot `GET /v1/public/login/access_token_refresh` (with `X-CSRF-Token`) and the access token is never read from storage | manual | manual | 8.1 |
| SS-03 | Refresh rotates the token | tests/test_session_security.py::test_refresh_rotates_the_cookie_and_invalidates_the_previous_one | pytest | exists | 8.2 |
| SS-04 | Reuse revokes the session | tests/test_session_security.py::test_reused_refresh_token_revokes_the_whole_family | pytest | exists | 8.2 |
| SS-05 | Refresh token as bearer is rejected | tests/test_session_security.py::test_refresh_cookie_is_not_accepted_as_a_bearer_credential, tests/test_session_security.py::test_legacy_refresh_jwt_is_not_a_bearer_credential | pytest | exists | 8.3 |
| SS-06 | Access token at refresh is rejected | tests/test_session_security.py::test_access_token_is_not_accepted_by_the_refresh_endpoint | pytest | exists | 8.3 |
| SS-07 | Revoked session cannot refresh | tests/test_session_security.py::test_logout_revokes_the_session_server_side | pytest | exists | 8.2 |
| SS-08 | Deactivated account's token stops working | tests/test_session_security.py::test_deactivated_account_token_stops_working | pytest | exists | 8.3 |
| SS-09 | Role change invalidates older tokens | tests/test_session_security.py::test_token_version_change_invalidates_older_tokens | pytest | exists | 8.3 |
| SS-10 | Refresh consults the database | tests/test_session_security.py::test_refresh_reads_current_kyc_instead_of_the_old_claim | pytest | exists | 8.3 |
| SS-11 | Sensitive action rechecks eligibility | tests/test_session_security.py::test_sensitive_action_requires_valid_kyc, ...::test_sensitive_action_requires_a_bound_wallet, ...::test_sensitive_action_rejects_a_stale_wallet_binding | pytest | exists | 8.3 |
| SS-12 | Unknown origin is refused | tests/test_transport_hardening.py::test_unknown_origin_gets_no_cors_approval | pytest | exists | 8.4 |
| SS-13 | Preflight is answered only for allowed origins | tests/test_transport_hardening.py::test_preflight_lists_only_the_permitted_methods_and_headers | pytest | exists | 8.4 |
| SS-14 | Cross-site form post is refused | tests/test_transport_hardening.py::test_cross_site_refresh_without_csrf_is_refused, tests/test_transport_hardening.py::test_cross_site_logout_without_csrf_leaves_the_session_open | pytest | exists | 8.4 |
| SS-15 | Repeated failures trigger backoff | tests/test_rate_limit.py::test_repeated_failures_trigger_backoff, ...::test_backoff_grows_and_is_capped; shared store: tests/test_rate_limit_redis.py::test_failure_budget_is_shared_between_two_instances, ...::test_backoff_grows_and_is_capped_on_redis, ...::test_concurrent_failures_are_not_lost | pytest | exists | 8.5 |
| SS-16 | Unknown account looks like a wrong password | tests/test_rate_limit.py::test_unknown_account_matches_wrong_password | pytest | exists | 8.5 |
| SS-17 | Reset token is single-use and expiring | tests/test_rate_limit.py::test_reset_token_single_use_and_expiry, ...::test_a_new_request_invalidates_the_previous_token | pytest | exists | 8.5 |
| SS-18 | Limits apply at two layers | tests/test_rate_limit.py::test_proxy_config_provides_an_independent_limit; manual: after the API limiter is idle, the proxy must still return 429 (see docs/rate-limits.md) | pytest + manual | exists | 8.5 |

## Signed mint quote

Spec: `specs/signed-mint-quote/spec.md`

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| SMQ-01 | Missing or unknown quote is rejected | tests/test_quotes.py::test_unknown_quote_rejected | pytest | exists | 3.3 |
| SMQ-02 | Quote is consumed once | tests/test_quotes.py::test_quote_consumed_once | pytest | exists | 3.3 |
| SMQ-03 | Expired quote is rejected | tests/test_quotes.py::test_expired_quote_rejected | pytest | exists | 3.3 |
| SMQ-04 | Multi-token purchase charges the full total | tests/test_quotes.py::test_multi_token_total_is_exact | pytest | exists | 3.3 |
| SMQ-05 | Rounding is explicit and reproducible | tests/test_quotes.py::test_rounding_half_up_reproducible | pytest | exists | 3.3 |
| SMQ-06 | Invalid amount is refused | tests/test_quotes.py::test_invalid_amount_refused | pytest | exists | 3.3 |
| SMQ-07 | Signature covers every field | tests/test_signing.py::test_every_field_changes_the_digest, `::test_preimage_matches_the_contract_golden_vector` (golden vector shared with the contract helper) | pytest | exists | 3.4 |
| SMQ-08 | Legacy signature format is rejected | lunarxy-token:test_v2_rejects_legacy_preimage | cargo test | exists | 3.1 |
| SMQ-09 | Cross-caller submission is rejected | lunarxy-token:test_v2_rejects_cross_caller | cargo test | exists | 3.1 |
| SMQ-10 | Cross-contract submission is rejected | lunarxy-token:test_v2_rejects_cross_contract | cargo test | exists | 3.1 |
| SMQ-11 | Cross-network submission is rejected | lunarxy-token:test_v2_rejects_cross_network | cargo test | exists | 3.1 |
| SMQ-12 | Payment is routed to treasury | lunarxy-token:test_payment_routed_to_treasury | cargo test | exists | 3.5 |
| SMQ-13 | Substituted treasury invalidates the signature | lunarxy-token:test_substituted_treasury_rejected | cargo test | exists | 3.6 |
| SMQ-14 | Non-allowlisted token is refused | lunarxy-token:test_non_allowlisted_token_rejected | cargo test | exists | 3.5 |
| SMQ-15 | Fee-on-transfer shortfall is detected | lunarxy-token:test_fee_on_transfer_shortfall_rejected | cargo test | exists | 3.5 |
| SMQ-16 | Balance delta is measured | lunarxy-token:test_treasury_balance_delta_exact | cargo test | exists | 3.5 |
| SMQ-17 | Mismatched quote blocks signing | `superWebStellar/tests/purchaseAuthorization.test.ts::refuses a substituted contract`, `::refuses a different token amount`, `::refuses a different total payment`, `::refuses another wallet, treasury, network or order`, `::refuses a payment token that does not match a non-native order` (the client compares the signed values with `GET /buy_tokens/{order_id}` and the displayed purchase before Freighter signs); the backend and the preimage still refuse a substituted treasury or token (`tests/test_signing.py::test_substituted_treasury_refuses_to_sign`, `::test_substituted_payment_token_refuses_to_sign`) | `node --test` | exists | 12.4 |
| SMQ-18 | Typed confirmation is required | Not implemented (pending): the payment view displays the total and submits through the click-through confirm modal at `superWebStellar/src/views/dashboard/PaymentView.vue:471`; there is no typed confirmation step | manual | manual | 12.4 |
| SMQ-19 | RPC failure produces no signature | tests/test_signing.py::test_nonce_rpc_failure_returns_503_and_no_signature | pytest | exists | 3.4 |
| SMQ-20 | Unparseable nonce produces no signature | tests/test_signing.py::test_unparseable_nonce_returns_503_and_logs | pytest | exists | 3.4 |
| SMQ-21 | Non-compliant wallet is denied | tests/test_signing.py::test_non_compliant_wallet_denied_before_signing | pytest | exists | 3.7 |
| SMQ-22 | Registry unavailable blocks signing | tests/test_signing.py::test_compliance_lookup_failure_returns_503 | pytest | exists | 3.7 |

## Stellar network config

Spec: `specs/stellar-network-config/spec.md`

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| SNC-01 | Endpoints follow the selector | tests/test_network_config.py::test_selector_derives_testnet_values | pytest | exists | 12.3 |
| SNC-02 | Changing the selector changes everything | tests/test_network_config.py::test_network_change_updates_all_values | pytest | exists | 12.3 |
| SNC-03 | Mixed mainnet and testnet values fail startup | tests/test_network_config.py::test_mixed_network_startup_fails (parametrised over the four legacy settings) | pytest | exists | 12.3 |
| SNC-04 | Missing network value fails startup | tests/test_network_config.py::test_missing_or_unknown_network_fails | pytest | exists | 12.3 |
| SNC-05 | Signature from another network is invalid | lunarxy-token:test_cross_network_signature_rejected | cargo test | exists | 3.1 |
| SNC-06 | Transaction uniqueness is network-scoped | tests/test_schema_constraints.py::test_transaction_hash_is_scoped_to_network | pytest | exists | 2.6 |
| SNC-07 | Client checks the wallet network | `superWeb*/tests/walletNetwork.test.ts` (accepts the expected network, refuses another network and treats an unreadable network as a refusal); called before anything is signed at `superWebStellar/src/services/stellar/StellarService.ts:154` | `node --test` | exists | 12.3 |

## Token governance

Spec: `specs/token-governance/spec.md`

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| TG-01 | Direct administrator mint is unavailable | lunarxy-token:test_admin_mint_unavailable | cargo test | exists | 13.1 |
| TG-02 | Supply cap is enforced on signed mint | lunarxy-token:test_supply_cap_enforced_on_signed_mint | cargo test | exists | 13.1 |
| TG-03 | Single administrator cannot rotate the signer | lunarxy-token:test_signer_rotation_single_admin_refused | cargo test | exists | 13.2 |
| TG-04 | Rotation emits an auditable event | lunarxy-token:test_signer_key_rotated_event_contents | cargo test | exists | 13.2 |
| TG-05 | Invalid signer key is refused | lunarxy-token:test_invalid_signer_key_rejected (plus `test_small_order_signer_keys_rejected`, `test_non_canonical_signer_key_encoding_rejected`, `test_off_curve_signer_key_rejected`, `test_canonical_large_order_signer_key_is_accepted`, `test_signer_key_from_a_seed_is_accepted`, `test_execute_revalidates_the_stored_signer_key`) | cargo test | exists | 13.2 |
| TG-06 | Changed proposal cannot execute with old approvals | lunarxy-token:test_changed_proposal_cannot_execute_with_old_approvals | cargo test | exists | 13.3 |
| TG-07 | Substituted proposal is rejected | lunarxy-token:test_substituted_proposal_rejected | cargo test | exists | 13.3 |
| TG-08 | Threshold change invalidates open approvals | lunarxy-token:test_threshold_change_invalidates_open_approvals | cargo test | exists | 13.4 |
| TG-09 | Execution rechecks current preconditions | lunarxy-token:test_execution_rechecks_preconditions | cargo test | exists | 13.4 |
| TG-10 | Governance changes are serialized | lunarxy-token:test_concurrent_governance_changes_serialized | cargo test | exists | 13.4 |
| TG-11 | Upgrade before the window is refused | lunarxy-token:test_upgrade_before_window_rejected | cargo test | exists | 13.5 |
| TG-12 | Expired upgrade cannot execute | lunarxy-token:test_expired_upgrade_rejected | cargo test | exists | 13.5 |
| TG-13 | Emergency pause is independent | lunarxy-token:test_emergency_pause_independent_of_upgrade | cargo test | exists | 13.5 |
| TG-14 | Paused contract blocks transfers and mints | lunarxy-token:test_user_mint_blocked_when_paused | cargo test | exists | 13.6 |
| TG-15 | Governance still works while paused | lunarxy-token:test_governance_still_available_while_paused | cargo test | exists | 13.6 |
| TG-16 | Burn during pause requires recovery approval | lunarxy-token:test_recovery_burn_while_paused (plus `test_recovery_burn_available_while_not_paused`, `test_recovery_requires_the_whole_threshold`, `test_recovery_reentrant_execution_rejected`, `test_sweep_residue_executes_with_threshold_and_event`) | cargo test | exists | 13.6 |
| TG-17 | Nonce TTL outlives quote validity | lunarxy-token:test_nonce_ttl_covers_quote_validity_and_operational_window | cargo test | exists | 13.7 |
| TG-18 | Archived and restored state cannot replay | lunarxy-token:test_archived_and_restored_nonce_cannot_replay | cargo test | exists | 13.7 |
| TG-19 | Eleventh administrator is refused | lunarxy-token:test_eleventh_admin_proposal_rejected | cargo test | exists | 13.8 |
| TG-20 | Execution rechecks the bound | lunarxy-token:test_admin_execution_rechecks_the_bound | cargo test | exists | 13.8 |
| TG-21 | Production deployment excludes simple-token | simple-token:test_not_listed_as_a_production_contract | cargo test | exists | 13.10 |
| TG-22 | Test-only status is documented | Manual: read stellar_contracts/contracts/simple-token/README.md and confirm it states test-only status and the conditions for product use | manual | manual | 13.10 |
| TG-23 | Recovery is timelocked, expiring and single-shot | lunarxy-token:test_recovery_before_the_timelock_is_refused, `::test_expired_recovery_is_refused_and_can_be_replaced`, `::test_recovery_approval_rejected_after_expiry`, `::test_expired_recovery_replacement_emits_superseded_event`, `::test_recovery_requires_the_whole_threshold`, `::test_recovery_stale_committee_is_refused`, `::test_recovery_executes_exactly_once`, `::test_recovery_approval_binds_to_the_reviewed_digest` (the window is part of the kind-9 digest), `::test_golden_proposal_digests` (pinned kind-9 vector) | cargo test | exists | 13.6 (D-10) |

## Wallet identity

Spec: `specs/wallet-identity/spec.md`

| ID | Scenario | Verification | Kind | Status | Task |
|---|---|---|---|---|---|
| WI-01 | Valid signature binds the wallet | tests/test_wallet_binding.py::test_valid_signature_binds_wallet | pytest | exists | 6.4 |
| WI-02 | Signature from another key is refused | tests/test_wallet_binding.py::test_signature_from_another_key_is_refused | pytest | exists | 6.4 |
| WI-03 | Challenge is single-use and expiring | tests/test_wallet_binding.py::test_challenge_is_single_use, `::test_expired_challenge_is_refused` | pytest | exists | 6.4 |
| WI-04 | Second wallet cannot be added alongside the first | tests/test_wallet_binding.py::test_two_active_wallets_are_impossible, `::test_wallet_bound_to_another_account_is_refused` | pytest | exists | 6.5 |
| WI-05 | Rebinding is audited | tests/test_wallet_binding.py::test_rebinding_is_audited_and_resets_kyc (the history row records the old wallet and the `wallet_rebind` reason) | pytest | exists | 6.5 |
| WI-06 | Rebinding resets KYC | tests/test_wallet_binding.py::test_rebinding_is_audited_and_resets_kyc | pytest | exists | 6.5 |
| WI-07 | Prior wallet's KYC is not inherited | tests/test_wallet_binding.py::test_rebinding_is_audited_and_resets_kyc (a KYC-valid account returns to `kyc_valid = 0` after rebinding) | pytest | exists | 6.6 |
| WI-08 | Ownership precedent is not reused | tests/test_wallet_binding.py::test_wallet_bound_to_another_account_is_refused | pytest | exists | 6.4 |

## Decision coverage (51 decisions)

Each row cites at least one scenario ID above, so a decision cannot be orphaned even when its implementation spans several tasks.

| Decision | Topic | Covered by | Tasks |
|---|---|---|---|
| 1 | Hybrid custodial/self-service model | PL-01, PL-02, PL-04, PL-06, PL-07 | 4.1, 4.2, 4.3, 4.8 |
| 2 | Persisted quote and exact total | SMQ-01, SMQ-02, SMQ-03, SMQ-04, SMQ-05 | 3.3, 3.6, 5.1 |
| 3 | Preimage contents | SMQ-07, SMQ-09, SMQ-10, SMQ-11 | 3.1, 3.4 |
| 4 | Canonical order/receipt, uniqueness | PL-08, PL-10, PL-11, PL-12 | 4.4, 4.5 |
| 5 | No admin mint; governed signer key | TG-01, TG-03, TG-04, PL-03 | 3.2, 13.1, 13.2 |
| 6 | KYC does not grant issuer authority | CR-01, CR-02, CR-03 | 6.1, 6.2, 6.3 |
| 7 | Signed wallet binding | WI-01, WI-02, WI-03, WI-06 | 6.4, 6.5, 6.6 |
| 8 | Atomic integer ledger | FL-01, FL-02, FL-05, FL-06, FL-07, FL-13 | 5.1, 5.2, 5.3, 5.6 |
| 9 | Secrets hardening without rotation now | DS-01, DS-02, DS-03, DS-20, DS-22 | 7.1, 7.2, 7.4, 12.1, 15.4 |
| 10 | Stored XSS investor to admin | DP-01, DP-02, DP-03 | 11.1, 11.2, 11.3 |
| 11 | Cookie refresh, memory access | SS-01, SS-02, SS-14 | 8.1, 8.2, 8.4 |
| 12 | JWT reflects current state | SS-08, SS-09, SS-10 | 8.3, 6.5 |
| 13 | Governance TOCTOU | GC-01, GC-02, TG-06 | 10.5, 13.3 |
| 14 | CMS/KYC sanitization | DP-04, DP-05, DP-06, DP-07, DP-21, DP-22, DP-23 | 11.3 |
| 15 | Structured allowlisted logs | DP-08, DP-09, DP-10 | 7.3, 12.6 |
| 16 | Upload/PDF limits | DP-11, DP-12, DP-13, DP-14 | 11.4, 11.6 |
| 17 | Deploy concurrency | DS-07, DS-08, DS-09, DS-10 | 10.1, 10.2, 10.3, 10.4 |
| 18 | Payments to treasury; M-of-N sweep | SMQ-12, SMQ-13, SMQ-16 | 3.5, 3.6, 13.9 |
| 19 | Compliant-ID governance | CR-04, CR-05, CR-06, CR-18, CR-19, CR-20 | 14.1 |
| 20 | Issuer/epoch certificates | CR-07, CR-08 | 14.2, 14.3 |
| 21 | On-chain authoritative compliance | CR-09, CR-10, SMQ-21, CR-13 | 3.7, 6.6, 14.4 |
| 22 | Token registry enforcement | CR-13, CR-14, CR-15, CR-16, CR-17 | 14.4, 14.5 |
| 23 | Financial idempotency | FL-07, FL-08, FL-09, FL-10, FL-11, FL-12, FL-13, PL-11 | 4.5, 5.3, 5.4, 5.5, 5.6 |
| 24 | Alembic repair and baseline | DS-11, DS-12, DS-13, DS-14 | 2.1, 2.2, 2.3, 2.4, 2.5 |
| 25 | Single network selector | SNC-01, SNC-02, SNC-03, SNC-04 | 12.3, 3.6 |
| 26 | Scoped project admin | AC-01, AC-02, AC-03, AC-04, AC-05 | 9.1, 9.2 |
| 27 | Client quote binding validation | GC-01, CAC-04, SMQ-17 | 10.5, 12.4 |
| 28 | Await on-chain confirmation | PL-15, PL-16, PL-17 | 4.6, 4.7 |
| 29 | Upgrade timelock | TG-11, TG-12 | 13.5 |
| 30 | Global pause coverage | TG-14, TG-15, TG-16 | 13.6 |
| 31 | Execution-time invariant revalidation | TG-08, TG-09, TG-10 | 13.4 |
| 32 | Payment-token allowlist and balance delta | SMQ-14, SMQ-15, SMQ-16 | 3.5 |
| 33 | Portfolio IDOR | AC-07, AC-08, AC-09 | 9.3 |
| 34 | CORS allowlist | SS-12, SS-13 | 8.4 |
| 35 | Rate limiting and reset | SS-15, SS-16, SS-17, SS-18 | 8.5 |
| 36 | KYC document encryption | DP-15, DP-16, DP-17, DP-18 | 11.5 |
| 37 | Async confirmation contract | PL-17, PL-18, PL-19 | 4.6 |
| 38 | Deployment script hygiene | DS-15, DS-16, DS-17 | 12.8 |
| 39 | Container hardening | DS-18, DS-19, DS-20 | 12.2, 7.4 |
| 40 | Integer money model | FL-01, FL-02, SMQ-05 | 5.1, 3.3 |
| 41 | signer_key_rotated event | TG-04 | 13.2 |
| 42 | Unified TTL policy | TG-17, TG-18 | 13.7 |
| 43 | Fail-closed nonce | SMQ-19, SMQ-20 | 3.4 |
| 44 | Remove sensitive console output | CAC-11, CAC-12 | 12.6 |
| 45 | Administrator set bounds | TG-19, TG-20 | 13.8 |
| 46 | Child resource ownership | AC-10, AC-11, AC-12 | 9.4 |
| 47 | simple-token test-only | TG-21, TG-22 | 13.10 |
| 48 | Generic traceable errors | CAC-01, CAC-02, CAC-03, CAC-13, CAC-14 | 12.5, 12.7 |
| 49 | status_de typo | CAC-13, CAC-14 | 12.7 |
| 50 | Safe query/path encoding | CAC-04, CAC-05 | 12.4 |
| 51 | Shared error interceptor | CAC-07, CAC-08, CAC-09, CAC-10 | 12.5 |

## Decision checks without a spec scenario

Four checks require a direct test that no scenario names explicitly. They are tracked here so they
are not lost:

| Check | Verification | Kind | Status | Task |
|---|---|---|---|---|
| Missing invest returns 404, not a side-effect status | `apitokenStellar/tests/test_invest_phases_status.py::test_update_missing_invest_returns_404` | pytest | exists | 12.7 |
| Invalid dates return 400, not 404 | `apitokenStellar/tests/test_invest_phases_status.py::test_update_inverted_dates_returns_400`, `::test_create_inverted_dates_returns_400` | pytest | exists | 12.7 |
| Root `.dockerignore` excludes secrets, logs and uploads | `apitokenStellar/tests/test_image_hygiene.py::test_dockerignore_excludes_secrets_logs_uploads` | pytest | exists | 7.4 |
| Production startup requires a configured, mandatory antivirus (D-04) | `apitokenStellar/tests/test_config_startup.py::test_production_requires_the_antivirus_flag`, `::test_production_requires_an_antivirus_command`, `::test_production_starts_with_a_configured_scanner`, `::test_test_environment_keeps_the_optional_hook` | pytest | exists | 11.6 |

## Coverage verification

The matrix is complete when all three checks pass from the repository root:

```bash
# 1. One ID row per spec scenario plus the four extra checks (expect 208 today:
#    204 scenarios, plus DP-19/DP-20 for task 11.6, FL-13 for task 5.6 and CR-17
#    for the burn compliance gate).
grep -cE '^\| [A-Z]{2,3}-[0-9]{2} \|' docs/security-test-matrix.md

# 2. One row per decision (expect 51).
grep -cE '^\| [0-9]{1,2} \|' docs/security-test-matrix.md

# 3. Every scenario title from the specs appears verbatim in the matrix.
python3 - <<'PY'
import re
from pathlib import Path
specs = Path('openspec/changes/security-hardening/specs')
matrix = Path('docs/security-test-matrix.md').read_text()
missing = []
for spec in sorted(specs.glob('*/spec.md')):
    for line in spec.read_text().splitlines():
        if line.startswith('#### Scenario: '):
            title = line.split(': ', 1)[1].strip()
            if f'| {title} |' not in matrix:
                missing.append(f'{spec.parent.name}: {title}')
print(f'scenarios missing from matrix: {len(missing)}')
for item in missing:
    print(' -', item)
PY
```

Last verified: 2026-12-03 — 204/204 scenarios mapped, 51/51 decisions mapped (208 ID rows including
the four extra non-scenario checks). Rows CAC-01…CAC-14, SNC-01…SNC-04 and the deployment-security
rows now cite the tests and scripts that exist; task 12.9's documentation cross-check is recorded in
the Deployment security section. The Compliance registry rows CR-01…CR-16 were re-pointed at the tests
that actually exist (the backend ones moved from `tests/test_compliance.py` placeholders to
`test_kyc_compliance.py` / `test_compliance_issuer_grants.py`) and 14.6's cross-check is recorded in
that section.
Corrected 2026-12-03 during task 15.5: SMQ-18 states that the typed-confirmation check is **not
implemented** (the row then recorded the intended behaviour as a manual check); SNC-07 points at the
wallet-network guard and its test, and the GC-05/GC-06 note no longer claims the contract carries no
window.

Updated 2026-12-03 after the four investor-side follow-ups (M-01, M-02, M-05, M-06) landed: SMQ-17 now
cites the implemented client binding (`superWebStellar/tests/purchaseAuthorization.test.ts`, called from
`PaymentView.vue` before Freighter signs), so only SMQ-18 remains of decision 27. Post-fix regression on
the same tree: contracts 244 (56/177/11), backend 416 passed / 1 skipped, admin 196, investor 154,
`make verify` green. Row counts are unchanged — no scenario was added or removed — so the totals above
(207 ID rows, 204 scenarios, 51 decisions) still hold.

Updated 2026-12-03 after D-01 landed: PL-07 is now an automated row backed by
`apitokenStellar/tests/test_custodial_delivery.py` (26 tests), and decision 1 is `implemented`. No ID row
was added or removed, so the totals above still hold. Regression on this tree: contracts 244
(56/177/11), backend 492 passed / 1 skipped, admin 196, investor 154, `make verify` green.

Updated 2026-12-03 after D-11 resolved: `burn` and `burn_from` now require the holder to be compliant,
so decision 22 is `implemented`. CR-17 was added as a fourth non-scenario check (208 ID rows, 204
scenarios, 51 decisions). Contracts regression on this tree: 253 tests — 56 `compliant-id`, 186
`lunarxy-token`, 11 `simple-token`. The backend and frontend suites were not re-run for this
contract-only change.

Updated 2026-12-03 after D-04 resolved: production startup now refuses `ANTIVIRUS_REQUIRED` false or an
empty `ANTIVIRUS_COMMAND`, so decision 16 is `implemented`. The four startup tests were added to
`tests/test_config_startup.py` and recorded in "Decision checks without a spec scenario". No ID row and
no scenario were added, so the totals above still hold. Backend regression on this tree: 496 passed /
1 skipped.

Updated 2026-12-03 after D-09 resolved: the `lunarxy-token` contract now validates the proposed signer
key itself (canonical encoding, on-curve, not small order) at proposal and at execution, instead of
leaving that to the backend. TG-05 now cites the six new tests plus the rewritten all-zero one. No
scenario and no ID row were added, so the totals above still hold. Contracts regression on this tree:
259 tests — 56 `compliant-id`, 192 `lunarxy-token`, 11 `simple-token`; the backend and frontend suites
were not re-run for this contract-only change.

The full per-decision review is `docs/security-traceability.md`.

Updated 2026-12-04 after the post-hardening adversarial review (`9d776b7` and `f6db5e8`): CR-16,
CR-18, CR-19 and TG-23 now cite the expired-approval, supersede-event and window/snapshot tests, and
PL-07 reflects the mandatory `Idempotency-Key`, the order-country check and the three opt-in MySQL
delivery tests. No scenario or decision row was added or removed, so the totals above (208 ID rows,
204 scenarios, 51 decisions) still hold. Regression on this tree: contracts 290 (72 `compliant-id`,
207 `lunarxy-token`, 11 `simple-token`), backend 550 passed / 4 skipped (3 of them MySQL opt-in),
admin 228, investor 154, `make verify` exit 0.
