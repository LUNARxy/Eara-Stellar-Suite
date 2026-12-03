# KYC document protection

Implementation of OpenSpec `security-hardening` task 11.5 and of the
`data-protection` requirement "KYC documents are encrypted and
access-controlled".

Scope: every document in `users_data_documents` — identity fronts/backs,
selfies, passports, residence cards, company certificates and IBAN proofs. The
upload itself (size, magic bytes, antivirus, PDF/image bounds) is task 11.4 and
lives in [uploads.md](uploads.md); this document covers what happens *after* a
file is validated.

## What is stored, and where

| Item | Location | Permissions |
|---|---|---|
| Ciphertext | `KYC_STORAGE_ROOT/<user_id>/<uuid>.kyc` (default `private/kyc`) | `0700` dirs, `0600` file |
| Metadata sidecar | same directory, `<uuid>.kyc.meta` | `0600` |
| Upload work file (plaintext) | `KYC_STORAGE_ROOT/.tmp/` | `0700` dir, `0600` file, shredded before the response |
| Database | `users_data_documents.file = "kyc/<user_id>/<uuid>.kyc"` | — |

The sidecar holds `file_type`, MIME, plaintext size, SHA-256 of the plaintext,
`created_at`, `retention_until` and the Transit key name. It never holds document
content or key material.

There is **no static mount** for `private/` or for the KYC root. The only read
path is the signed endpoint below.

In the local stack the root is a named volume (`kyc-documents`) mounted over
`/app/private/kyc`, on top of the `./apitokenStellar:/app` bind mount. A copy or
archive of the checkout therefore does not contain the documents. Outside
compose, point `KYC_STORAGE_ROOT` at the dedicated volume yourself.

## Encryption

Per-file envelope encryption over Vault Transit:

1. `POST transit/datakey/plaintext/<key>` — Vault mints a random AES-256 data
   key and returns it twice: plaintext and wrapped by `eara-kyc-documents`.
2. The file is encrypted with AES-256-GCM under that data key. The plaintext key
   lives in memory for the duration of one file and is zeroed afterwards.
3. The wrapped key, the key name, the MIME type and the owner id go into the
   file header, which is authenticated as GCM additional data.
4. The plaintext copy in `.tmp` is overwritten with zeros and unlinked.

On read, the header is parsed, the wrapped key is unwrapped by Vault, the GCM tag
is verified and the plaintext digest is compared with the sidecar before the
bytes are served.

### On-disk format

```
MAGIC "EARAKYC1" | uint32 header length | header JSON | 12-byte nonce
| ciphertext (same size as plaintext) | 16-byte GCM tag
```

### Fail closed

`vault/transit.py` raises `TransitUnavailable` for an unreachable, sealed or
denying Vault and for a missing key. There is no local-key fallback:

* upload → `503 server.KYC storage is unavailable`, no row, no file;
* download → `503 server.KYC document storage is unavailable`, audited as a
  failure;
* a tampered header/body → `500`, audited; nothing is served.

The key can be created lazily with `ensure_key()` (idempotent create, never an
overwrite), but the Transit engine itself is enabled by
`docker/vault/entrypoint.sh` in the local stack. In a real deployment the
operator enables the engine and creates the key; the application token must not
have `sys` capabilities.

## Signed download URLs

| Property | Value |
|---|---|
| Issuance | `GET /v1/private/kyc/documents/{id}/url` (bearer; admin, or the investor for their own file) |
| Download | `GET /v1/public/kyc/documents/{id}?uid=&r=&purpose=&exp=&sig=` |
| Lifetime | `KYC_SIGNED_URL_TTL_SECONDS`, default 300 s, hard ceiling 900 s |
| Signed claims | format `v1`, document id, owner user id, requester id, requester role (`admin`/`user`), purpose (`kyc_document_view`), expiry |
| Signature | HMAC-SHA256, key derived from `JWT_SECRET_KEY` with the domain label `eara-kyc-download-v1` |
| Response | bytes with `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Content-Disposition: inline` |

The URL is relative on purpose: an absolute URL would have to trust the request
`Host` header, which the caller controls. Clients prefix their configured API
base URL.

A valid URL is not a blank cheque: the requester id and role are re-read from the
database on every request, so a deactivated administrator or investor stops
working immediately; an investor can only read their own document.

Every denial answers `403` (`401` only when the signed principal no longer
exists), including an unknown document id, so an unauthenticated caller cannot
use the status code to enumerate which documents exist.

### Frontend contract (applied)

`GET /v1/private/users/user` no longer inlines KYC bytes. Each
`list_documents` item returns:

```json
{
  "id": 12,
  "file_type": 3,
  "document_type": "image",
  "file": null,
  "download_url": "/v1/public/kyc/documents/12?uid=1&r=admin&purpose=kyc_document_view&exp=...&sig=...",
  "download_expires_at": "2026-12-02T20:31:00+00:00"
}
```

Both Vue apps used to read `doc.file` as base64
(`superWebAdminStellar/src/components/ProfileDocuments.vue`,
`superWebStellar/src/components/ProfileDocuments.vue`). They now prefix
`download_url` with `VUE_APP_BASEURL`, re-sign once through
`GET /v1/private/kyc/documents/{id}/url` when a preview fails (expired URL, 403
or 404), and fall back to a retry message so the KYC view never breaks. See
[content-sanitization.md](content-sanitization.md#kyc-document-rendering-115-frontend-half)
for the exact behaviour. The URL is relative on purpose and must not be cached:
re-request it instead.

PDFs are no longer rendered server-side to a JPEG for inline display. The signed
endpoint returns the PDF; the client embeds or links to it. The other
`doc.file` consumer, `users_documents_others`, is no longer base64 either: since
D-05 those supporting documents are enveloped under `private/documents` and
served by the signed `/v1/public/documents/others/{id}` route. See
[data-handling.md](data-handling.md#41-payment-proofs-and-supporting-documents).

## Audit

Every outcome of the signed endpoint — and every retention deletion — appends a
`security_audit_event` row:

| Field | Content |
|---|---|
| `event` | `kyc_document_access` |
| `outcome` | `success`, `denied` or `failure` |
| `user_id` | requester (`users.id` or `users_admins.id`) when the signature was valid |
| `resource` | `kyc_document` |
| `resource_id` | `users_data_documents.id`, i.e. which document |
| `detail` | `decrypted`, `legacy_plaintext`, `expired`, `wrong_purpose`, `bad_signature`, `unknown_principal`, `out_of_scope`, `not_found`, `missing_file`, `vault_unavailable`, `corrupt_document`, `retention_deleted:<storage key>` |
| `ip_address`, `user_agent`, `request_id`, `date_created` | from the request |

The granted path fails closed if the row cannot be written: a document is not
served without a record of the access.

## Retention and deletion

`KYC_RETENTION_DAYS` (default 1825) is stamped into the sidecar at upload time as
`retention_until`. The purge is a job:

```bash
cd apitokenStellar
uv run python -m api.v1.services.kyc_retention purge --dry-run
uv run python -m api.v1.services.kyc_retention purge
```

Deletion overwrites the ciphertext with zeros, unlinks the blob and the sidecar,
drops the `users_data_documents` row and audits `retention_deleted`.

The overwrite is the strongest portable action available. On copy-on-write or
wear-levelled storage it is not a physical guarantee, which is why the retention
window — not the overwrite — is the real control.

### Backups

```bash
uv run python -m api.v1.services.kyc_backup create /backups/kyc-2026-12-02.kycbak
uv run python -m api.v1.services.kyc_backup restore /backups/kyc-2026-12-02.kycbak
```

The archive is a tar of the KYC root encrypted with a fresh AES-256-GCM data key
that Vault Transit wraps into the archive header. It is useless without Vault,
exactly like the live files. Restore uses `0700`/`0600` and refuses to overwrite
existing files unless `--overwrite` is passed.

Archives are immutable, so the retention purge cannot rewrite one. The
operational rule is:

1. backups expire on their own schedule (delete archives older than the retention
   window, or keep them only as long as the policy allows);
2. after any restore, run `kyc_retention purge` so documents already past their
   retention are removed again.

That pair is what the spec's "deleted from storage and from backups according to
the retention policy" means in practice.

## Legacy plaintext files

Rows created before this task point at `private/upload_files/...` and are still
plaintext. They remain readable (the signed endpoint serves them and audits
`legacy_plaintext`) so an in-flight review is not broken, but they must be
migrated:

```bash
uv run python -m api.v1.services.kyc_retention migrate-legacy --dry-run
uv run python -m api.v1.services.kyc_retention migrate-legacy
```

The migration encrypts each file, rewrites the row to the `kyc/...` key and
shreds the original. Run it before the first production review.

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `KYC_STORAGE_ROOT` | `private/kyc` | Must be a dedicated volume in production |
| `KYC_TRANSIT_MOUNT` | `transit` | Transit engine mount point |
| `KYC_TRANSIT_KEY_NAME` | `eara-kyc-documents` | Wrapping key; created once by the dev entrypoint |
| `KYC_SIGNED_URL_TTL_SECONDS` | `300` | 30–900; values outside the range fail at startup |
| `KYC_RETENTION_DAYS` | `1825` | Minimum 1 |

Key rotation is a Transit operation (`transit/keys/<name>/rotate`). Old files keep
their key version inside the wrapped blob, so they still decrypt; new files use
the active version. Do not delete the old versions until a re-encryption pass has
run.
