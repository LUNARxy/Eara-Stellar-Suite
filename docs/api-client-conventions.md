# Frontend API client conventions

Both Vue apps (`superWebAdminStellar`, `superWebStellar`) talk to the API through one shared client
per app. This page describes the rules that client enforces, the error envelope it expects and the
logging rules around it. It applies to both apps: they are forks of the same codebase, and a change to
any of these files normally has to be made twice.

Source files, identical in both apps unless noted:

| File | Role |
|---|---|
| `src/services/Http-common.ts` | The axios instance, base URL, auth/CSRF headers, the single response interceptor. Differs between apps only in the white-label header and redirect path. |
| `src/services/apiPath.ts` | Identifier validation, path building, query serialisation. |
| `src/services/apiError.ts` | One normalized `ApiError` for every failure. |
| `src/services/logger.ts` | The redacting logger. |
| `eslint-rules/no-sensitive-logging.js` | The lint rule that rejects direct console output of secrets. |
| `tests/apiClient.test.ts`, `tests/apiError.test.ts`, `tests/logging.test.ts` | The proof for each rule below. |

## 1. One client, no hand-built URLs

`Http-common.ts` exports `http`, created with:

- `baseURL: process.env.VUE_APP_BASEURL` (inlined at build time);
- `paramsSerializer: { serialize: serializeParams }`, so every query value is
  `encodeURIComponent`-encoded;
- `withCredentials: true`, because the refresh token is an `HttpOnly` cookie.

Every call in `src/services` must go through `http`. The response interceptor is also where a `401`
is retried once after a cookie refresh; a call made outside the client would skip both the auth and
the normalized error path.

`tests/apiClient.test.ts` includes a static guard (`no service builds a URL by hand`) that scans
`src/services` for string-built URLs and direct axios/fetch use. Adding a bypass fails the test.

### Paths and identifiers

`apiPath.ts` builds path segments; nothing concatenates them in a service:

| Helper | Accepts |
|---|---|
| `idSegment` | `id` — digits only, up to 20 |
| `slugSegment` | `slug` — lower-case alphanumerics separated by `-` or `_` |
| `hashSegment` | `hash` — 64 hex characters |
| `numberSegment` | `numeric` — integer or decimal amount |
| `walletSegment` | `wallet` — StrKey `G…` |
| `textSegment` | free text — encoded, control characters refused |

A value that does not match is refused locally with `InvalidIdentifierError` (a subclass of
`InvalidPathSegmentError`). The error names the **field**, never the value, so it is safe to display.

### Query parameters

Query values are passed as a structured `params` object to `http.get`/`post`/…, never appended to the
URL. `serializeParams` encodes keys and values, so `&`, `?`, `/`, `#` and space stay inside the value
they belong to and cannot add a parameter. `null`/`undefined` values are dropped; arrays repeat the
key (`id=1&id=2`).

```ts
// Correct
http.get(apiPath('v1', 'private', 'invest', 'by_id', idSegment(investId)))
http.get(apiPath('v1', 'private', 'invest', 'list'), { params: { search: value } })

// Wrong: no format check, no encoding, bypasses the interceptor's contract
http.get('v1/private/invest/by_id/' + investId)
```

## 2. Error envelope from the server

`apitokenStellar/api/v1/error_envelope.py` is the only error body shape. Every error carries:

| Key | Meaning |
|---|---|
| `error_code` | Stable, log-safe machine identifier (`invest_not_found`). |
| `message` | Safe human-readable text; for a raised `HTTPException` it is the existing translation key. |
| `request_id` | Correlation id, identical to the `X-Request-ID` response header. |
| `detail` | Kept for the current UI contract; for an `HTTPException` it equals `message`. |
| `fields` | Optional, validation only: `[{ "field": "password", "reason": "…" }]`, never the value. |

`main.py` registers a handler for each failure class:

| Failure | Status | Body |
|---|---|---|
| `HTTPException` | as raised | envelope; `request_id` is the one the access log used (from `X-Request-ID` when the client sent one) |
| `RequestValidationError` | `422` | envelope with `fields`; the submitted value is never echoed |
| `SQLAlchemyError` | `503` | envelope; no SQL, no parameters |
| Unhandled `Exception` | `500` | generic envelope with a `request_id`; no traceback |
| Body over the size limit | `413` | the same envelope, emitted by the middleware |

`submitted_strings()` collects every string in the submitted body and `redact()` removes them from the
message, so a secret that a handler happens to mention cannot come back in the response. Stack traces,
SQL and request bodies exist only in redacted server logs.

## 3. Error normalisation in the client

The response interceptor never rejects with the raw axios error. It calls `normalizeApiError` and
rejects with an `ApiError`:

| Kind | When | Fields |
|---|---|---|
| `server` | a response arrived with an error status | `status`, `error_code`, `request_id`, `fields`, `message` (server `message`, then `detail`) |
| `network` | no response arrived (request never reached the server) | `status: null`, default message `Network request failed` |
| `timeout` | axios aborted (`ECONNABORTED`/`ETIMEDOUT`/`ESOCKETTIMEDOUT`, or its “timeout of …ms exceeded” message) | `status: null`, default message `Request timed out` |

Rules:

- `kind` is the only reliable way to tell the three apart. A timeout has no response and must never be
  treated as success.
- The server's own message is preserved when it exists, capped at 300 characters.
- Only `message`/`detail` are surfaced from the body; a validation payload cannot echo a value through
  the UI.
- `response` and `config` are carried over unchanged because existing views read
  `error.response.data.detail` and the session interceptor reads `error.response.config`.

Both apps behave the same; `tests/apiError.test.ts` in each app exercises server, network and timeout
through the real client.

## 4. Logging

`logger.ts` is the only module allowed to call `console.*` in `src/`. It redacts:

- values under sensitive key names (`signature`, `sigData`, `private_key`, `access_token`, …), matched
  as whole words so `design` and `signal` survive;
- credential-shaped text (`Authorization: Bearer …`, JWT, `S…` seed, PEM blocks, 64-byte hex);
- depth, breadth and text length, so a full payload is truncated instead of dumped;
- errors to `name`, `message` and `code` only — never the stack.

`logger.debug` is suppressed in a production build; `info`/`warn`/`error` still print.

The `no-sensitive-logging` rule rejects a direct `console.*` call whose argument is, or contains, one
of those values. It is loaded in two places so it cannot be skipped:

- `yarn lint` — `vue-cli-service lint --rulesdir eslint-rules` (see `package.json`);
- the build-time lint — `eslint-webpack-plugin` gets `rulePaths: [eslint-rules]` in `vue.config.js`.

`tests/logging.test.ts` runs the real rule over violation and clean fixtures and also asserts that no
file under `src/` except `logger.ts` calls `console.*`.

## 5. Verification

```bash
cd superWebAdminStellar   # then the same in superWebStellar
yarn test                 # apiClient, apiError, logging + the rest of the unit suite
yarn lint
```

Matrix rows: CAC-01…CAC-12 cover this page. `CAC-04`, `CAC-05`, `CAC-07`…`CAC-10` remain manual
browser checks; the rest point at the tests above.
