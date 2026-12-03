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
| CMS HTML | Allowlist on write, sanitized again on serve and on render; no `style` attribute, no `<style>` | `services/html_sanitizer.py`, `SafeHtml.vue` | [content-sanitization.md](content-sanitization.md) |
| KYC text | Plain text, never bound to an HTML sink | `to_plain_text` + `{{ }}` interpolation | [content-sanitization.md](content-sanitization.md) |
| CSP | `script-src 'self'`; inline allowance only in `style-src-attr` | `csp.config.js` + `<meta>` in `public/index.html` | [content-sanitization.md](content-sanitization.md#content-security-policy) |
| Uploads | 10 MiB body, magic bytes, isolated PDF worker, bounded concurrency | `BodySizeLimitMiddleware`, `services/uploads.py`, `services/pdf_inspector.py` | [uploads.md](uploads.md) |
| Antivirus | Pluggable hook; fail closed when required | `services/antivirus.py` | [uploads.md](uploads.md#antivirus) |
| KYC documents | Envelope-encrypted per file, `0600`/`0700`, no static route | `services/kyc_storage.py`, `vault/transit.py` | [kyc-protection.md](kyc-protection.md) |
| KYC access | Short-lived signed URL, re-checked principal, audited | `public_kyc.py`, `security_audit_event` | [kyc-protection.md](kyc-protection.md#signed-download-urls) |
| KYC retention | `KYC_RETENTION_DAYS` stamped at upload, purge job | `services/kyc_retention.py` | [kyc-protection.md](kyc-protection.md#retention-and-deletion) |
| KYC backups | Transit-encrypted archive, operator-side expiry | `services/kyc_backup.py` | [kyc-protection.md](kyc-protection.md#backups) |

## 1. Logging: allowlist, not redaction

Every HTTP request produces exactly one JSON record on the `eara.request` logger, and that record has
exactly seven keys — nothing else is read from the request:

| Field | Content |
|---|---|
| `request_id` | inbound `X-Request-ID`, or a generated `uuid4().hex`; echoed back in the response header |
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

### Where records go, and what is *not* implemented

The application writes to stdout (uvicorn's default) and opens no log file: `log.txt` in the backend
directory is a leftover artifact, not a sink. `gunicorn.conf.py` configures a rotating file handler
but nothing in this repository starts gunicorn with it (see `AGENTS.md`).

Retention, access control and encryption are **deployment responsibilities and are not configured in
this repository**:

| Concern | Current state |
|---|---|
| Retention | `docker-compose.yml` sets no `logging:` driver options, so the local stack keeps container logs with the json-file driver's defaults (no size cap). Production must set `max-size`/`max-file` and a collector-side retention window. |
| Access | No log ACL is defined here; the collector's access policy is the control. |
| Encryption | Not implemented at the application layer; rely on TLS to the collector and at-rest encryption of the log store. |
| Audit trail | Security-relevant events (login, password reset, registration, KYC submission, invest scope, KYC document access) are also appended to `security_audit_event` in MySQL, independent of the log stream. That table has no automatic purge job. |

This is the remaining gap behind the spec sentence "retention, access and encryption SHALL be
defined": the rules exist as an operational requirement, not as code. Do not treat the local compose
defaults as a retention policy.

## 2. CMS and KYC content

Stored markup is filtered three times: on write (backend allowlist), on serve (the same filter applied
to existing rows with `set_committed_value`, so no `UPDATE` is scheduled), and on render
(`<SafeHtml>` → DOMPurify with the same allowlist). KYC text — rejection reasons and bank reasons —
is normalized to plain text and rendered with `{{ }}`. Only the tags/attributes listed in
[content-sanitization.md](content-sanitization.md) survive; `style`, `class`, `id`, `data-*` and
`on*` are never allowed, and dropped active elements take their content with them.

The CSP is delivered as a `<meta http-equiv>` built by `csp.config.js` in both apps:
`script-src 'self'`, `style-src 'self'`, `style-src-elem 'self'`, `style-src-attr 'unsafe-inline'`,
`object-src 'none'`, `frame-src 'none'`, `base-uri 'self'`, `form-action 'self'`. The single
`'unsafe-inline'` is scoped to style attributes and accepted with a recorded residual risk (CSS-only
injection; no script execution) because 445 static `style=` attributes, 20 `:style` bindings, 48
imperative writes and 54 Materialize CSSOM writes depend on it. See
[content-sanitization.md](content-sanitization.md#accepted-decision-style-src-attr-unsafe-inline).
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
refuses every upload. Policy is that scanning is required for `ENVIRONMENT=test`,
`ENVIRONMENT=production` and any local stack reachable from another host, **but the code does not
derive it from `ENVIRONMENT`**: the operator has to set `ANTIVIRUS_COMMAND` and
`ANTIVIRUS_REQUIRED=true`. A deployment that forgets them stores unscanned files without a warning.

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

**Not encrypted by 11.5:** payment proofs (`private/upload_files/earastellar/payment_proofs/<order_id>/`,
written by `services/orders.py`) and supporting documents (`users_documents_others`, base64 via
`GET /v1/private/users/documents_others/{user_id}`). They pass the same upload validation but are
plaintext on disk. Treat the `private/` volume as sensitive, keep it out of images and backups that
are not encrypted, and do not add a static route to it. Payment proofs have no HTTP read path today —
only `proof_uploaded` is exposed — so the files are read from the volume by an operator.

## 5. Verification

```bash
cd apitokenStellar
uv run pytest tests/test_request_logging.py tests/test_html_sanitizer.py tests/test_cms_sanitization.py
uv run pytest tests/test_uploads.py tests/test_antivirus.py tests/test_kyc_documents.py
cd ../superWebAdminStellar && yarn test   # csp, cmsSanitization
cd ../superWebStellar && yarn test       # csp, cmsSanitization
cd .. && make verify
```

Manual checks recorded in [security-test-matrix.md](security-test-matrix.md): DP-07 (browser rejects
an inline script), DP-16 (deployed proxy has no `private/` location), DP-18 (expired backup archives
are deleted per policy) and the DP-14 upload soak.
