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
style-src 'self'; style-src-elem 'self'; style-src-attr 'none';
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
| `style-src 'self'` + `style-src-attr 'none'` | inline `<style>` elements stay `'self'`; style attributes parsed from markup are blocked. Template `style="..."` attributes and `:style` bindings are applied through the CSSOM, which this directive does not govern, so the UI is unaffected. See below. |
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
`unsafe-inline`/`unsafe-eval` in `script-src`, that `style-src-attr` is `'none'`
with no `'unsafe-inline'` anywhere, that `index.html` has no inline script or
style attribute, and that it carries the meta tag.

## Resolved (D-03): `style-src-attr 'none'`

Both apps now emit `style-src 'self'; style-src-elem 'self'; style-src-attr 'none'`, with no
`'unsafe-inline'` in any directive. The earlier "accepted decision" rested on a false premise:
`style-src-attr` only governs style attributes *parsed from markup*. It does not govern CSSOM writes
(`el.style.x = …`, `el.style.cssText = …`), and Vue applies both static `style="..."` attributes and
`v-bind:style` bindings through the CSSOM after compilation. Blocking the attribute slot therefore
does not break them — the 428 static attributes were never a CSP surface.

What `style-src-attr` does govern is markup that arrives as a string and is parsed by `innerHTML`:
the locale values rendered through `v-html`. The closure was:

- 16 string-valued `:style` bindings converted to object form; 4 were already objects. Behaviour is
  identical, because Vue writes both forms through the CSSOM.
- the two locale values that carried markup (`views.community` and
  `views.Nuestro sistema integra la wallet de Metamask_`, in `en.json`/`es.json`) had their six
  `style=` attributes replaced with `class="font-size-1-5rem"` / `class="link-teal"`, defined in
  `superWebStellar/src/style/helper.css`. Neither key is currently bound to a `v-html` sink, so the
  change is preventive and the gate below covers them.
- `tests/cspStyleSurface.test.ts` (both apps) fails if `style=` reappears in a JSON string, in
  JS/TS code or a Vue `<script>` block, or if `setAttribute('style', …)`, `attr('style', …)` or
  `cssText` reappears. It deliberately does not flag static `<template style="...">` attributes.

### Residual: maintainability/SSR debt, not CSP

428 static `style="..."` attributes (206 admin / 222 investor) and 48 imperative `.style.*` writes
(31/17) survive. They are applied through the CSSOM, so they are not governed by this policy; they
remain maintainability and SSR debt and were intentionally not refactored for D-03.

### Manual verification

No test in this repository runs a real browser. Full enforcement is a manual audit: load both
apps, open DevTools → Console, and confirm there are no `Refused to apply inline style` violations
while exercising every modal, dropdown, tab, toast, date picker and progress bar. The static gate
proves the source is clean; only the browser proves the delivered policy and the vendored libraries
agree.

### Evidence

| Source | Inline style dependency (CSSOM, not governed) |
|---|---|
| `superWebAdminStellar/src` | 206 static `style="…"`, 9 `:style` bindings (now all object form), 31 imperative `.style.*` writes |
| `superWebStellar/src` | 222 static `style="…"`, 11 `:style` bindings (now all object form), 17 imperative `.style.*` writes |
| `materialize-css` (both) | 54 CSSOM writes (`.style.display`, `.style.transform`, `.style.opacity`, …) driving modals, dropdowns, toasts and the date picker |
| locale JSON → `v-html` | 0 `style=` left; 2 keys converted to classes; guarded by `cspStyleSurface.test.ts` |

Corrected from the earlier draft of this document, which reported 445 static attributes and claimed
`style-src-attr` governed CSSOM. The current count is 428, and CSP does not intercept CSSOM writes.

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
`unsafe-inline` in `script-src`; `style-src-attr 'none'` in both policies;
`tests/cspStyleSurface.test.ts` green in both apps; `grep -c '<script' dist/index.html`
shows only external scripts.

`tests/cspStyleSurface.test.ts` is the static half of D-03: it fails on `style=`
inside JSON, JS/TS or Vue `<script>` code and on `setAttribute('style')`,
`attr('style')` or `cssText`. It does not inspect built output and does not run a
browser.

Manual, recorded in `docs/security-test-matrix.md` DP-07: load a built app with
the `Content-Security-Policy` header (or the meta tag) active, paste
`<script>alert(1)</script>` through a CMS field, confirm the browser refuses the
inline script in the console, and confirm there are no `Refused to apply inline
style` violations while exercising modals, dropdowns, tabs and progress bars.
That browser pass is the remaining manual verification; it is not automated
here.
