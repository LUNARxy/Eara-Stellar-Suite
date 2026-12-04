# Data handling rules

Implementation of OpenSpec `security-hardening` task 11.7 and of the `data-protection` spec. One page
that states what the platform records, what it stores, for how long, and which control enforces each
rule. The detailed design lives in the linked documents; the numbers below are the defaults in
`apitokenStellar/config.py` and `docker/proxy/nginx.conf`, so **changing a limit means changing it
here too** (and the test-matrix row that pins it).

## Rules at a glance

| Area | Rule | Enforced by | Reference |
|---|---|---|---|
| Request logs | Seven allowlisted fields; no headers, query, body, token or signature | `access_log` middleware in `main.py` | §1 below |
| Container logs | `json-file` with `max-size`/`max-file` on every compose service; 14-day host window, 90-day collector window | `docker-compose.yml`, `docker-compose.prod.yml` | [log-retention.md](log-retention.md) |
| CMS HTML | Allowlist on write, sanitized again on serve and on render; no `style` attribute, no `<style>` | `services/html_sanitizer.py`, `SafeHtml.vue` | [content-sanitization.md](content-sanitization.md) |
| KYC text | Plain text, never bound to an HTML sink | `to_plain_text` + `{{ }}` interpolation | [content-sanitization.md](content-sanitization.md) |
| CSP | `script-src 'self'`; `style-src-attr 'none'`; no `'unsafe-inline'` anywhere | `csp.config.js` + `<meta>` in `public/index.html` | [content-sanitization.md](content-sanitization.md#content-security-policy) |
| Uploads | 10 MiB body, magic bytes, isolated PDF worker, bounded concurrency | `BodySizeLimitMiddleware`, `services/uploads.py`, `services/pdf_inspector.py` | [uploads.md](uploads.md) |
| Antivirus | Pluggable hook; required and configured in production at startup | `services/antivirus.py`, `config.py` | [uploads.md](uploads.md#antivirus) |
| KYC documents | Envelope-encrypted per file, `0600`/`0700`, no static route | `services/kyc_storage.py`, `vault/transit.py` | [kyc-protection.md](kyc-protection.md) |
| KYC access | Short-lived signed URL, re-checked principal, audited | `public_kyc.py`, `security_audit_event` | [kyc-protection.md](kyc-protection.md#signed-download-urls) |
| KYC retention | `KYC_RETENTION_DAYS` stamped at upload, purge job | `services/kyc_retention.py` | [kyc-protection.md](kyc-protection.md#retention-and-deletion) |
| KYC backups | Transit-encrypted archive, operator-side expiry | `services/kyc_backup.py` | [kyc-protection.md](kyc-protection.md#backups) |
| Payment proofs | Envelope-encrypted per file, `0600`/`0700`, authenticated download only | `services/document_storage.py`, `marketplace.py` | §4.1 below |
| Supporting documents | Envelope-encrypted, short-lived signed URL, audited | `services/document_storage.py`, `public_documents.py` | §4.1 below |

## 1. Logging: allowlist, not redaction

Every HTTP request produces exactly one JSON record on the `eara.request` logger, and that record has
exactly seven keys — nothing else is read from the request:

| Field | Content |
|---|---|
| `request_id` | inbound `X-Request-ID` when it matches `[A-Za-z0-9_-]{8,64}`, otherwise a generated `uuid4().hex`; echoed back in the response header |
| `method` | HTTP method |
| `path` | `request.url.path` — the **path only**, never the query string |
| `status` | response status (`500` on an unhandled exception) |
| `latency_ms` | wall clock, rounded to 2 decimals |
| `user_id` | `users.id` when authentication resolved a user, otherwise `null` |
| `error_code` | `server.*` suffix, `validation_error`, `http_error`, `unhandled`, or `null` when the request did not raise |

Not collected, therefore not leaked: `Authorization` and `Cookie` headers, login/KYC/upload/payment
bodies, refresh or reset tokens, mint signatures, base64 document payloads and banking fields. There
is no redaction pass to get wrong — the fields are built from scratch. Application code must keep
using `LOGGER` with identifiers, not payloads; a record that needs a value should carry its id.

- Validated by `apitokenStellar/tests/test_request_logging.py`
  (`test_request_log_has_only_allowlisted_fields`,
  `test_authorization_header_and_login_body_never_reach_the_log`,
  `test_kyc_and_payment_bodies_never_reach_the_log`).
- The validation-error handler returns `loc`, `msg` and `type` per field and never the value.

`eara.request` and `eara.audit` are the only loggers whose message is unwrapped into the JSON object
(`api/v1/logging_config.py`). Every other logger — including `eara.delivery` — gets the envelope
`timestamp`/`level`/`logger`/`message`, so a service cannot forge `level`, `request_id` or any other
top-level field by logging a JSON string; its text stays under `message`
(`test_only_request_and_audit_loggers_are_unwrapped`). Delivery records carry position and transaction
ids, never `str(exc)` from a database error, whose text repeats the statement and its parameters.

### Where records go, and where the rest of the control lives

The application writes to stdout (uvicorn's default) and opens no log file: `log.txt` in the backend
directory is a leftover artifact, not a sink. `gunicorn.conf.py` configures a rotating file handler
but nothing in this repository starts gunicorn with it (see `AGENTS.md`).

Rotation, retention, access and encryption of the container stream are configured at the deployment
layer and documented in [log-retention.md](log-retention.md):

| Concern | Current state |
|---|---|
| Rotation | Every service in both compose files sets `logging: json-file` with `max-size`/`max-file` (20 MiB × 5 development, 50 MiB × 5 production). The cap is enforced by Docker; no container can grow its log without bound. |
| Retention | 14 days for the local host buffer, 90 days in the central collector. The driver rotates by size and cannot delete by age, so only the collector enforces a calendar window. |
| Access | No per-service ACL: `root` and members of the `docker` group can read every log file, and that group is root-equivalent. The files are `0600` under a `0700` tree and no HTTP route serves them. |
| Encryption | Not implemented by the driver, which writes plaintext. At-rest encryption is a host control (LUKS on the volume holding `DockerRootDir`, verified by `scripts/verify-log-encryption.sh`, a mandatory production gate) and a collector control (TLS in transit, encrypted store). The host half is an operator control with an executable check; the collector half stays a collector-configuration requirement. |
| Audit trail | Security-relevant events (login, password reset, registration, KYC submission, invest scope, KYC document access) are also appended to `security_audit_event` in MySQL, independent of the log stream. That table has no automatic purge job. |

The application side of the spec sentence is complete: the record shape is allowlisted and tested.
The operational side is configured where configuration is possible (rotation, size bounds), gated
where it can be checked (at-rest encryption) and documented where it cannot (`security_audit_event`
age-based retention, the collector's policy). Do not treat the local compose size caps as a calendar
retention policy — they bound bytes, not days. See
[log-retention.md](log-retention.md#5-encryption-at-rest) for the exact split between what the
repository enforces and what the host must provide.

## 2. CMS and KYC content

Stored markup is filtered three times: on write (backend allowlist), on serve (the same filter applied
to existing rows with `set_committed_value`, so no `UPDATE` is scheduled), and on render
(`<SafeHtml>` → DOMPurify with the same allowlist). KYC text — rejection reasons and bank reasons —
is normalized to plain text and rendered with `{{ }}`. Only the tags/attributes listed in
[content-sanitization.md](content-sanitization.md) survive; `style`, `class`, `id`, `data-*` and
`on*` are never allowed, and dropped active elements take their content with them.

The CSP is delivered as a `<meta http-equiv>` built by `csp.config.js` in both apps:
`script-src 'self'`, `style-src 'self'`, `style-src-elem 'self'`, `style-src-attr 'none'`,
`object-src 'none'`, `frame-src 'none'`, `base-uri 'self'`, `form-action 'self'`. There is no
`'unsafe-inline'` in any directive. `style-src-attr` governs style attributes *parsed from markup*,
which is the `v-html` locale surface; both apps keep it free of `style=` and a static gate
(`tests/cspStyleSurface.test.ts`) enforces that. The 428 static `style="..."` template attributes,
20 `:style` bindings (now object form) and 48 imperative `.style.*` writes are applied through the
CSSOM, which CSP does not intercept, so they are maintainability/SSR debt rather than a CSP surface.
See [content-sanitization.md](content-sanitization.md#resolved-d-03-style-src-attr-none).
`frame-ancestors` is not expressible in a meta policy; the API/proxy example in
`docker/proxy/nginx.conf` carries it and the API's own `default-src 'none'` header.

## 3. Uploads and limits

One pipeline for every investor-supplied file (`base_files._create_file_in_folder` /
`_prepare_upload`, with the KYC variant encrypting afterwards). Order: declared size → streamed size →
copy to `<name>.part` → magic bytes → libmagic → antivirus (when configured) → PDF/image bounds →
atomic rename. A failure unlinks the partial file.

| Setting | Default | Meaning |
|---|---|---|
| `MAX_UPLOAD_BYTES` | `10485760` (10 MiB) | Whole request body; mirrors `client_max_body_size 10m` in the proxy |
| `UPLOAD_IMAGE_MAX_PIXELS` | `40000000` | Header-declared bitmap size |
| `UPLOAD_PDF_MAX_PAGES` | `50` | Declared pages |
| `UPLOAD_PDF_MAX_PIXELS` | `120000000` | Total pixels at the render DPI |
| `UPLOAD_PDF_MAX_PAGE_SIDE_POINTS` | `14400` (200 in) | Longest side of one page |
| `UPLOAD_PDF_MAX_EXPANSION_RATIO` | `100000` | Rendered bytes per uploaded byte |
| `UPLOAD_PDF_RENDER_DPI` | `200` | DPI used for the pixel count |
| `UPLOAD_PDF_TIMEOUT_SECONDS` | `15` | Wall clock per inspection |
| `UPLOAD_PDF_CONCURRENCY` | `2` | Worker slots |
| `UPLOAD_PDF_QUEUE_TIMEOUT_SECONDS` | `5` | Wait for a slot before `503` |
| `UPLOAD_PDF_WORKER_MEMORY_BYTES` | `536870912` (512 MiB) | `RLIMIT_AS` for the spawned worker |

Accepted types: `image/jpeg`, `image/png`, `image/gif`, `application/pdf`, each field restricted to
`image`, `document` or `both`. `MAX_PROOF_BYTES` (payment proofs, `services/orders.py`) is the same
10 MiB, checked before the shared pipeline.

Antivirus is a hook, not a bundled scanner: `ANTIVIRUS_COMMAND` (empty = not configured),
`ANTIVIRUS_REQUIRED` (default `false`), `ANTIVIRUS_TIMEOUT_SECONDS` (default `60`). Exit `0` clean,
`1` infected, anything else is a scanner failure. Fail closed: a missing, timed-out, crashing or
unexpected-status scanner refuses the upload with `503`, and `ANTIVIRUS_REQUIRED=true` with no command
refuses every upload.

Production enforces the policy at startup: with `ENVIRONMENT=production`, `config.py`
(`Settings.require_antivirus_in_production`) raises before the app is built when
`ANTIVIRUS_REQUIRED` is not true or `ANTIVIRUS_COMMAND` is empty, so the API does not come up and
store unscanned documents. The error names the missing variable and never the command, which may
contain a token. `development` and `test` keep the optional hook, so a single-developer stack still
starts without a scanner; the upload-time `503` remains the runtime backstop in every environment.
Because every production process imports `config.py`, the API, the Alembic job and the bootstrap job
all need both variables in their environment; `docker-compose.prod.yml` pins `ANTIVIRUS_REQUIRED=true`
and interpolates a required `ANTIVIRUS_COMMAND` into all three services, so the stack refuses to come
up without a scanner.

## 4. KYC documents

| Item | Rule |
|---|---|
| Encryption | Per-file AES-256-GCM data key, wrapped by Vault Transit (`KYC_TRANSIT_KEY_NAME`, default `eara-kyc-documents`); header authenticated as GCM AAD; no local-key fallback |
| Storage | `KYC_STORAGE_ROOT` (default `private/kyc`), `0700` dirs / `0600` files, sidecar metadata, plaintext work file in `.tmp` shredded |
| Static exposure | None: no `private/` mount and no static route; the only read path is the signed endpoint |
| Signed URL | `KYC_SIGNED_URL_TTL_SECONDS` default `300`, enforced range `30–900` at startup; HMAC-SHA256 claims bound to document, owner, requester, role, purpose and expiry |
| Re-validation | Requester id and role re-read from the database on every request, so deactivation and rebinding apply immediately |
| Download headers | `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` |
| Audit | Every outcome (success/denied/failure) and every retention deletion appends `security_audit_event(event='kyc_document_access')`; the grant path fails closed if the row cannot be written |
| Retention | `KYC_RETENTION_DAYS` default `1825` (min `1`), stamped as `retention_until` at upload, deleted by `uv run python -m api.v1.services.kyc_retention purge` |
| Backups | `uv run python -m api.v1.services.kyc_backup create\|restore`; tar encrypted with a fresh key wrapped by the same Transit key; archives expire on the operator's schedule, and a restore is followed by a purge |
| Legacy | Rows still pointing at `private/upload_files/…` are plaintext and served as `legacy_plaintext` until `kyc_retention migrate-legacy` runs |

The two stores that were still plaintext after 11.5 — fiat payment proofs and `users_documents_others` — are covered next.

### 4.1 Payment proofs and supporting documents

These two stores were the D-05 gap. They now use the same envelope construction as KYC files, under
their own root, with a domain-separated download signature:

| Item | Rule |
|---|---|
| Encryption | Per-file AES-256-GCM data key wrapped by Vault Transit (`DOCUMENT_TRANSIT_KEY_NAME`, default `eara-kyc-documents`); header authenticated as GCM AAD |
| AAD binding | The authenticated header carries `kind`, `owner_id`, `binding_id` (the order id for a proof) and the storage key; reads re-check them, so a copied blob, a swapped order row or an edited header fails closed |
| Storage | `DOCUMENT_STORAGE_ROOT` (default `private/documents`), `0700` dirs / `0600` files, sidecar metadata, plaintext work file in `.tmp` shredded |
| Static exposure | None: no `private/` mount and no static route |
| Payment proof upload | `POST /v1/private/marketplace/buy_tokens/{order_id}/proof` validates through the shared 11.4/11.6 pipeline, encrypts, stores `documents/payment_proof/<user>/<uuid>.doc`, writes `proof_storage_kind='encrypted'` and `proof_sha256` |
| Payment proof read | `GET /v1/private/marketplace/buy_tokens/{order_id}/proof`, owner or administrator with invest scope, `no-store` headers, audited as `payment_proof_access` |
| Supporting-document upload | `POST /v1/private/users/documents_others/{user_id}` encrypts and stores `documents/user_document/<user>/<uuid>.doc`; the row keeps `storage_kind='encrypted'` and `content_sha256` |
| Supporting-document read | The list returns `file: null` plus a short-lived `download_url`; `GET /v1/public/documents/others/{id}` verifies the HMAC, re-reads the principal, and audits `user_document_access`. `DOCUMENT_SIGNED_URL_TTL_SECONDS` defaults to `300` (enforced `30–900`) |
| Delete | The ciphertext is overwritten and unlinked before the row is dropped |
| Legacy migration | `uv run python -m api.v1.services.document_migration payment-proofs\|user-documents\|all [--dry-run]`; idempotent, and a plaintext file is shredded only after the encrypted copy is read back, digest-checked and committed |
| Legacy read | Rows not starting with `documents/` remain readable (`legacy_file` or `legacy_base64` in the audit detail) until the migration runs |

The Transit key defaults to the KYC key because `docker/vault/policies/api.hcl` grants read on
`transit/keys/*` but not create: a new key name needs an operator to provision it first. The two
stores remain separable by their magic (`EARADOC1`), root and signing label.

**Out of scope:** the older `users_invest_documents_transfer` table has no write path in this
codebase; its legacy rows are still read as base64 by the portfolio helper. They are not covered by
this change and should be retired or migrated with the client that consumes them.

## 5. Verification

```bash
cd apitokenStellar
uv run pytest tests/test_request_logging.py tests/test_html_sanitizer.py tests/test_cms_sanitization.py
uv run pytest tests/test_uploads.py tests/test_antivirus.py tests/test_config_startup.py tests/test_kyc_documents.py
uv run pytest tests/test_document_storage.py
uv run python -m api.v1.services.document_migration all --dry-run
cd ../superWebAdminStellar && yarn test   # csp, cmsSanitization
cd ../superWebStellar && yarn test       # csp, cmsSanitization
cd .. && make verify
```

Manual checks recorded in [security-test-matrix.md](security-test-matrix.md): DP-07 (browser rejects
an inline script), DP-16 (deployed proxy has no `private/` location), DP-18 (expired backup archives
are deleted per policy) and the DP-14 upload soak.
