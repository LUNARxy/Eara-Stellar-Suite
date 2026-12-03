# Upload limits and antivirus

Implementation of OpenSpec `security-hardening` tasks 11.4 and 11.6, and of the
`data-protection` requirement "Uploads and PDF processing are bounded".

Every investor-supplied file (KYC images and PDFs, payment proofs, CMS media)
passes through one pipeline: `api/v1/base/base_files.py::_prepare_upload`
(published by `_create_file_in_folder`, encrypted by `_store_and_save_kyc_file`).
That is where all of the controls below live, so there is exactly one upload
path to audit.

## The pipeline, in the order it runs

| Step | Enforced by | Failure |
|---|---|---|
| 1. Declared body size | `BodySizeLimitMiddleware` (`services/uploads.py`) | `413` before any `receive()` |
| 2. Streamed body size | same middleware, counting chunks | `413` once the total crosses the limit |
| 3. Copy to `<name>.part` | `uploads.stream_upload_to_path` | `413`; partial file deleted |
| 4. Magic bytes, then libmagic | `uploads.validate_magic_bytes` | `422`; partial file deleted |
| 5. Antivirus (when configured) | `antivirus.scan_upload` | `422` infected / `503` no verdict |
| 6. PDF bounds in a worker | `pdf_inspector.validate_pdf_path` | `422` limit / `503` unavailable |
| 7. Image pixel bound + re-encode | `base_files._normalise_image` | `422` |
| 8. Publish (rename) | `os.replace` | — |

Nothing is written under its final name until all checks pass, and every
failure path unlinks the `*.part` file, so a rejected upload leaves no
temporary behind. The accepted MIME types are unchanged:
`image/jpeg`, `image/png`, `image/gif`, `application/pdf`, with the same
extensions stored as before.

### Why magic bytes and libmagic

Magic bytes are the cheap check that runs before any parser: 16 header bytes
compared against the four allowed signatures. `libmagic` still runs afterwards
because it already decided the stored `document_type`; a file passes only if
both agree and the result is allowed for the field it was uploaded to
(`image`, `document` or `both`).

## Exact limits

Defaults, all configurable through the environment (see `config.py`):

| Setting | Default | Meaning |
|---|---|---|
| `MAX_UPLOAD_BYTES` | `10485760` (10 MiB) | Whole request body, including form fields |
| `UPLOAD_IMAGE_MAX_PIXELS` | `40000000` | Decoded image bitmap, checked from the header |
| `UPLOAD_PDF_MAX_PAGES` | `50` | Pages declared by the document |
| `UPLOAD_PDF_MAX_PIXELS` | `120000000` | Total pixels at the render DPI |
| `UPLOAD_PDF_MAX_PAGE_SIDE_POINTS` | `14400` (200 in) | Longest side of any single page |
| `UPLOAD_PDF_MAX_EXPANSION_RATIO` | `100000` | Rendered bytes per uploaded byte |
| `UPLOAD_PDF_RENDER_DPI` | `200` | The DPI the pixel count is computed at |
| `UPLOAD_PDF_TIMEOUT_SECONDS` | `15` | Wall clock for one inspection |
| `UPLOAD_PDF_CONCURRENCY` | `2` | Worker slots |
| `UPLOAD_PDF_QUEUE_TIMEOUT_SECONDS` | `5` | How long an upload waits for a slot |
| `UPLOAD_PDF_WORKER_MEMORY_BYTES` | `536870912` (512 MiB) | `RLIMIT_AS` for the worker |

`MAX_UPLOAD_BYTES` must match `client_max_body_size` in
`docker/proxy/nginx.conf` (both `10m`). The proxy is the outer wall and answers
with its own HTML `413`; the application answers JSON with the same status just
below it. Changing one leaves the other as the effective limit.

## The PDF worker

`services/pdf_inspector.py`. A PDF is the only upload this service parses, so it
is the only one where a crafted file can cost unbounded CPU and memory.

- **Isolation.** One `spawn` child process per inspection, with `RLIMIT_CPU`
  (`timeout + 1s`) and `RLIMIT_AS` (`UPLOAD_PDF_WORKER_MEMORY_BYTES`) applied
  inside it. A hostile file can kill the child, not the API.
- **Time bound.** The parent waits on a pipe for `UPLOAD_PDF_TIMEOUT_SECONDS`
  and terminates the child on expiry, so a file that hangs poppler costs one
  timeout rather than a worker forever.
- **Bounded concurrency.** A `threading.BoundedSemaphore` caps simultaneous
  inspections. Beyond it, an upload waits `UPLOAD_PDF_QUEUE_TIMEOUT_SECONDS` and
  is then refused with `503` and `Retry-After: 5`; there is no unbounded queue.
- **Geometry.** The parent asks `pdfinfo -f 1 -l <max_pages>` for every page's
  size in a single call, so a large later page cannot hide behind a small first
  page. Missing geometry is a refusal, not a guess.
- **Cleanup.** The worker never writes: it only reads the `*.part` file. The
  upload path owns that file and deletes it on any rejection.

The expansion ratio is a secondary guard. It is calibrated well above a real
document (a scanned A4 page sits near 60; a dense vector page reaches ~10 000),
so it fires on the case that matters: a file too small to be a document that
still declares an enormous area. Absolute memory is bounded independently by
`UPLOAD_PDF_MAX_PIXELS`.

Cost: one `spawn` per PDF upload (roughly 0.3–0.5 s). KYC documents are low
volume, and the alternative — inspecting hostile files in the request thread —
is the finding this closes.

`validate_pdf_path` blocks the calling thread for up to the timeout, so it must
be reached from a synchronous endpoint (FastAPI runs those in its threadpool).
Every current upload endpoint is `def`, not `async def`; keep it that way.

## Antivirus

`services/antivirus.py` is a hook, not a scanner. This stack has no antivirus it
can assume, so scanning is an explicit deployment decision.

```dotenv
# Example: a local clamd daemon.
ANTIVIRUS_COMMAND=clamdscan --no-summary --infected
ANTIVIRUS_REQUIRED=true
ANTIVIRUS_TIMEOUT_SECONDS=60
```

- `ANTIVIRUS_COMMAND` is split with `shlex`; the file path is appended as the
  last argument and no shell is involved. Empty means "not configured".
- Exit codes follow `clamscan`/`clamdscan`: `0` clean, `1` infected, anything
  else is a scanner failure.
- An in-process scanner can be plugged in instead with
  `antivirus.register_scanner(callable)`; the callable receives the path and
  returns `ScanResult`, or raises `ScanRejected` / `ScanUnavailable`.

**Fail closed.** A scanner that is missing, times out, crashes or returns an
unexpected status is a failure, not a pass: the upload is refused with `503`.
`ANTIVIRUS_REQUIRED=true` with no command configured also refuses uploads with
`503`, so a deployment cannot silently lose the check.

### When the hook is mandatory

| Environment | Requirement |
|---|---|
| Local, single developer, not reachable from another host | Optional. Leave both empty. |
| Local stack shared with anyone, or reachable over the LAN | Required: set `ANTIVIRUS_COMMAND` and `ANTIVIRUS_REQUIRED=true`. |
| `ENVIRONMENT=test` | Required by policy; the code keeps the optional hook so test stacks without a scanner still start. |
| `ENVIRONMENT=production` | Enforced: startup fails unless `ANTIVIRUS_REQUIRED=true` and `ANTIVIRUS_COMMAND` is non-empty. |

The rule behind the table: scanning is mandatory as soon as an uploaded file
leaves the trust boundary of the operator's own workstation, which includes
every stored document that staff will open later. In production that rule is a
startup check (`Settings.require_antivirus_in_production` in `config.py`), not
only an operator instruction; the upload-time `503` in `scan_upload` remains the
runtime backstop.

## Tests

| Scenario | Test |
|---|---|
| Oversized upload rejected before reading (DP-11) | `tests/test_uploads.py::test_oversized_upload_rejected_before_body_read` |
| Chunked upload stops mid-stream | `tests/test_uploads.py::test_oversized_chunked_upload_aborts_midstream` |
| End-to-end `413` through the app | `tests/test_uploads.py::test_oversized_multipart_request_is_413_end_to_end` |
| Magic-byte mismatch (DP-12) | `tests/test_uploads.py::test_magic_bytes_mismatch_rejected` |
| Pathological PDF bounds and cleanup (DP-13) | `tests/test_uploads.py::test_pathological_pdf_limits_and_temp_cleanup` |
| Worker isolation and timeout | `tests/test_uploads.py::test_pdf_worker_runs_isolated_and_returns_stats` |
| Bounded concurrency (DP-14) | `tests/test_uploads.py::test_bounded_concurrency_rejects_when_slots_are_full` |
| Hook invoked on upload (11.6) | `tests/test_antivirus.py::test_hook_is_invoked_on_upload_when_configured` |
| Infected/failed scan blocks the file | `tests/test_antivirus.py::test_infected_file_is_blocked_and_removed` |
| Scan runs before the PDF parser | `tests/test_antivirus.py::test_pdf_is_scanned_before_it_reaches_the_inspector` |

No test writes a genuinely large file: the limits are shrunk instead, which is
what makes each case fast and deterministic.

## Operational notes

- The proxy must terminate uploads larger than the limit. Without it, the
  application still refuses the body, but the bytes have already crossed the
  network.
- `pdfinfo` comes from `poppler-utils`, already required for KYC previews. If it
  is missing, PDF uploads fail with `503` rather than being stored uninspected.
- `users.get_image_from_pdf` and `base_user._get_user` still render a PDF with
  `pdf2image`; they now only ever see files that passed the bounds above. Their
  own rendering remains a first-page-only conversion.
