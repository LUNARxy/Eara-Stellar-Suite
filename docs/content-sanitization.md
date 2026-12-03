# Content sanitization, KYC text and Content Security Policy

Implementation notes for OpenSpec `security-hardening` task 11.3, and the
frontend half of the KYC download contract from task 11.5.

The rule this document records is *defence in depth*: markup is filtered when it
is written, filtered again when it is served, and filtered a third time when it
is rendered, and a Content Security Policy sits under all three. Any single
layer failing is a bug; the other two are expected to hold.

## What is allowed where

| Data | Store rule | Render rule |
|---|---|---|
| CMS rich text: `invest.summary`, `description`, `proposal_to_investors` (+`_EN`), `invest_news.summary`, `invest_documents.description`, `invest_team.description`, `invest_questions.comment`, `invest_media.description`, `invest_status_description.description` | HTML allowlist (`sanitize_html`) | `<SafeHtml>` → DOMPurify with the same allowlist |
| KYC rejection reasons (`kyc_no_valid_reason`, `_EN`, bank reasons) | plain text (`to_plain_text`) | `{{ }}` interpolation |
| Investor profile values (name, address, IBAN, …) | plain text column | `{{ }}` interpolation (task 11.1) |
| KYC document bytes | never inlined | short-lived signed URL (`docs/kyc-protection.md`) |
| Static UI translations (`$t(...)`) | build artifact | `v-html` is still used for these; they are code, not stored payload |

### Backend: `apitokenStellar/api/v1/services/html_sanitizer.py`

Pure functions, no configuration, covered by
`apitokenStellar/tests/test_html_sanitizer.py` and, end to end, by
`tests/test_cms_sanitization.py`.

Tags kept (unwrapped otherwise, text preserved):

```
a b blockquote br caption code dd del div dl dt em figcaption figure
h1 h2 h3 h4 h5 h6 hr i img ins li ol p pre s small span strong sub sup
table tbody td tfoot th thead tr u ul
```

Dropped with their content (active or document-level):

```
script style iframe frame frameset object embed applet form input button
textarea select option template svg math link meta base video audio source
marquee template noscript …
```

Attributes — per tag, no global attribute, no `style`, no `class`, no `id`, no
`data-*`, no `on*`:

| Tag | Attributes |
|---|---|
| `a` | `href`, `title` |
| `img` | `src`, `alt`, `title`, `width`, `height` |
| `td` | `colspan`, `rowspan` |
| `th` | `colspan`, `rowspan`, `scope` |
| `ol` | `start` |

URLs accept `http`, `https`, `mailto`, `tel` and scheme-less relative paths.
`javascript:`, `data:`, `vbscript:`, `file:` and protocol-relative `//host` are
refused. The scheme probe strips control characters and whitespace first, so
`java\tscript:` and `JAVASCRIPT:` are caught. Entities are already decoded by the
parser, so `&#106;avascript:` is caught too.

`to_plain_text` runs the same tree walk with `keep_content=False`, then takes the
text: `<b>Documento</b> ilegible` becomes `Documento ilegible`, and
`<script>alert(1)</script>` becomes `alert(1)` — displayed as characters, never
parsed. Control characters are removed, whitespace runs collapse, and the result
is capped at the column length.

Call sites: the write endpoints (`invest.py`, `invest_news.py`,
`invest_documents.py`, `invest_team.py`, `invest_questions.py`,
`invest_media.py`, `invest_status_description.py`, `users.py`) and the read
projections (`base_invest._get_invest_data`, the six `list` endpoints,
`base_user._get_user_data_all`, `users.read_user_me_kyc_valid`). Read paths use
`sqlalchemy.orm.attributes.set_committed_value`, so sanitizing a served row never
schedules an `UPDATE`.

### Frontend: `src/services/sanitizeHtml.ts` + `src/components/SafeHtml.vue`

Both apps (they are forks; the files are identical). `SafeHtml` is the only place
in either app where `v-html` is bound to dynamic content:

```vue
<SafeHtml class="text-justify" :html="data_item.description" />
<SafeHtml tag="p" :html="item_news.summary" />
```

DOMPurify runs with `ALLOWED_TAGS`/`ALLOWED_ATTR` mirroring the backend,
`ALLOW_DATA_ATTR: false`, and an `ALLOWED_URI_REGEXP` that accepts only
`http`/`https`/`mailto`/`tel` or a scheme-less path. A hook additionally removes
`src`/`href` values starting with `data:`/`blob:`/`filesystem:`, because
DOMPurify permits `data:` URIs on media tags even with a restrictive regexp.

Fail-closed: with no DOM (SSR, plain Node) or on a sanitizer error, the component
renders nothing rather than the payload.

`tests/cmsSanitization.test.ts` (both apps) renders the real `SafeHtml` template
with script, `on*`, `javascript:`, iframe, style, SVG, MathML, form and
data-URI payloads, then parses the output with jsdom and fails if it contains an
executable element, an `on*` attribute, a `style`/`srcset`/`formaction`
attribute or a dangerous URL scheme.

## Content Security Policy

Built by `csp.config.js`, injected into `public/index.html` as
`<meta http-equiv="Content-Security-Policy">` via `VUE_APP_CSP` (Vue CLI exposes
`VUE_APP_*` to the template). The production policy for a deployment whose API is
`https://api.example.com`:

```
default-src 'self';
script-src 'self';
style-src 'self'; style-src-elem 'self'; style-src-attr 'unsafe-inline';
img-src 'self' data: blob: https://api.example.com;
font-src 'self' data:;
connect-src 'self' https://api.example.com https://horizon-testnet.stellar.org https://soroban-testnet.stellar.org;
media-src 'self'; object-src 'none'; frame-src 'none';
worker-src 'self' blob:; manifest-src 'self';
base-uri 'self'; form-action 'self'
```

Per-directive rationale:

| Directive | Why |
|---|---|
| `script-src 'self'` | no inline script, no `eval`. The two inline `<script>` bootstraps (service-worker registration, an empty `beforeinstallprompt` listener) moved to `src/main.ts` / `src/services/serviceWorker.ts` so this could hold. |
| `style-src 'self'` + `style-src-attr 'unsafe-inline'` | see below. |
| `img-src … data: blob:` | the admin file picker previews with `URL.createObjectURL` (`blob:`); CMS images come from the API or the white-label host. |
| `connect-src` | API plus Horizon/RPC, which the Stellar SDK calls from the browser. No wildcard; origins come from the same `VUE_APP_*` values the client uses. |
| `object-src`/`frame-src 'none'` | no plugin or frame surface. |
| `base-uri`/`form-action` | stop a base-tag or form-action hijack. |
| `frame-ancestors` | **not** in the meta policy: a `<meta>` CSP cannot express it. The equivalent header in `docker/proxy/nginx.conf` carries `frame-ancestors 'none'`; add the same block to the SPA vhost when one exists. |

Development builds additionally get `'unsafe-eval'` (Vue CLI eval source maps),
`style-src-elem 'unsafe-inline'` (vue-style-loader) and `ws:`/`wss:`
(HMR), only when `NODE_ENV !== 'production'`. `make verify` and
`yarn build` exercise the production policy.

`tests/csp.test.ts` (both apps) asserts the production policy has no
`unsafe-inline`/`unsafe-eval` in `script-src`, that the inline allowance exists
only for style attributes, that `index.html` has no inline script or style
attribute, and that it carries the meta tag.

## Accepted decision: `style-src-attr 'unsafe-inline'`

The acceptance criterion is a CSP with no inline script allowance. That is met, and **not** met for
style attributes: the exception is deliberate and was explicitly accepted (option A below) rather
than waived silently. Scripts stay policy-only, the inline allowance is scoped to style attributes,
`<style>` elements stay `'self'`, and the residual risk is carried knowingly. The exit plan (option
B) is a separate change.

### Evidence

| Source | Inline style dependency |
|---|---|
| `superWebAdminStellar/src` | 215 static `style="…"` attributes, 9 `:style` bindings, 31 imperative `.style.*` writes |
| `superWebStellar/src` | 230 static `style="…"`, 11 `:style` bindings, 17 imperative `.style.*` writes |
| `materialize-css` (both) | 54 CSSOM writes (`.style.display`, `.style.transform`, `.style.opacity`, …) driving modals, dropdowns, toasts and the date picker |

`:style` compiles to a style attribute, and a CSSOM write (`el.style.x = …`) is
governed by `style-src-attr` in CSP3. With `style-src 'self'` and no allowance,
progress bars, card background images, tabs and every Materialize modal would
render broken. There is no nonce/hash escape hatch for an arbitrary-value style
attribute.

### Options

| Option | Cost | Residual risk |
|---|---|---|
| **A (shipped)** `style-src 'self'; style-src-elem 'self'; style-src-attr 'unsafe-inline'` | none | style injection (CSS exfiltration, layout spoofing); no script execution. Browsers without `style-src-attr` support (Chrome <75, Safari <15.4) fall back to `style-src` and lose the inline styles. |
| **B** Refactor all 445 static `style=` attributes, 20 `:style` bindings and 48 imperative writes into classes, and replace or fork Materialize's 54 CSSOM writes | large, ongoing; a fork of the UI library | none for style; `style-src 'self'` becomes possible |
| **C** `style-src 'self' 'unsafe-inline'` | none | same as A but also allows `<style>` elements — strictly worse. Not used. |

A is the narrowest policy that keeps the product usable today: the allowance is
scoped to the attribute slot, `<style>` elements stay `'self'`, and scripts stay
strict. Moving to B is the exit plan; it needs its own change because it touches
two forked apps and a vendored UI library.

## KYC document rendering (11.5 frontend half)

`GET /v1/private/users/user` no longer inlines KYC bytes. Each
`list_documents` item is:

```json
{
  "id": 12,
  "file_type": 3,
  "document_type": "image",
  "file": null,
  "download_url": "/v1/public/kyc/documents/12?uid=1&r=admin&purpose=kyc_document_view&exp=…&sig=…",
  "download_expires_at": "2026-12-02T20:31:00+00:00"
}
```

Both `ProfileDocuments.vue` files now:

1. prefix `download_url` with `VUE_APP_BASEURL` (the backend returns a relative
   path on purpose — an absolute one would trust the request `Host` header);
2. set the preview `img` from that URL instead of `data:image/png;base64,…`;
3. on `@error` (expired 403/404, or the file is gone) re-sign **once** through
   `GET /v1/private/kyc/documents/{id}/url` and swap the `src`;
4. if that also fails, show a translation keyed message with a retry link, so the
   KYC view keeps working and the operator knows to reload;
5. render a separate "open document" link, which is what a PDF needs (the signed
   endpoint serves the PDF itself — it is no longer rasterised server-side).

Other consumers of KYC `doc.file`: only the two `ProfileDocuments.vue`. The
*separate* table, `users_documents_others`, used to be served as base64 by
`GET /v1/private/users/documents_others/{user_id}`; since D-05 it is enveloped
under `private/documents`, the list returns a short-lived `download_url` instead
of `file`, and the bytes come from `/v1/public/documents/others/{id}`. That
closure is recorded in [data-handling.md](data-handling.md#41-payment-proofs-and-supporting-documents);
the frontend consumer still needs its own switch to the URL.

## Verification

```bash
cd apitokenStellar && uv run pytest tests/test_html_sanitizer.py tests/test_cms_sanitization.py
cd superWebAdminStellar && yarn test && yarn build && grep -o 'script-src [^;]*' dist/index.html
cd superWebStellar && yarn test && yarn build && grep -o 'script-src [^;]*' dist/index.html
make verify
```

Expected: every suite green; `script-src 'self'` in both built documents; no
`unsafe-inline` in `script-src`; `grep -c '<script' dist/index.html` shows only
external scripts.

Manual, recorded in `docs/security-test-matrix.md` DP-07: load a built app with
the `Content-Security-Policy` header (or the meta tag) active, paste
`<script>alert(1)</script>` through a CMS field, confirm the browser refuses the
inline script in the console.
