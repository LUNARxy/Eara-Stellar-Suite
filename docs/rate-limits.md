# Rate limits and password reset

Implementation of OpenSpec `security-hardening` task 8.5. Two independent
layers, one per-process and one at the edge, plus a replacement for the old
"e-mail a temporary password" recovery flow.

## Application layer

`apitokenStellar/api/v1/services/rate_limit.py`. Counters live in this process:
there is no Redis in this stack and the change must not invent infrastructure
it does not use. Consequences, stated plainly:

- One process, one budget. With N uvicorn workers each worker has its own
  counters, so the effective limit is about N times the table below.
- Counters reset on deploy/restart. The failure window is 15 minutes, so that
  blast radius is small and the audit table keeps the history.
- The proxy layer exists because of the first two points. It is not optional.

### Exact limits (defaults, all configurable in `.env`)

| Route / action | Key | Limit | Window | Effect |
|---|---|---|---|---|
| `POST /v1/public/login/access_token` | account (`user:<email>` or `admin:<username>`) | 5 failures | 15 min | 429 with `Retry-After` |
| `POST /v1/public/login/access_token` | IP | 20 failures | 15 min | 429 with `Retry-After` |
| `POST /v1/public/login/password_reset/request` | account (e-mail) | 5 requests | 15 min | 429 with `Retry-After` |
| `POST /v1/public/login/password_reset/request` | IP | 20 requests | 15 min | 429 with `Retry-After` |
| `POST /v1/public/login/password_reset/confirm` | IP | 20 attempts | 15 min | 429 with `Retry-After` |
| `POST /v1/public/login/create_user` | IP and e-mail | 10 attempts | 15 min | 429 with `Retry-After` |
| `PUT /v1/private/users/upload_kyc_images/{id}` | authenticated account and IP | 20 attempts | 15 min | 429 with `Retry-After` |
| `POST /v1/private/users/documents_others/{id}` | authenticated account and IP | 20 attempts | 15 min | 429 with `Retry-After` |

Settings: `AUTH_RATE_LIMIT_WINDOW_SECONDS`, `AUTH_LOGIN_ACCOUNT_FAILURES`,
`AUTH_LOGIN_IP_FAILURES`, `AUTH_BACKOFF_BASE_SECONDS`,
`AUTH_BACKOFF_MAX_SECONDS`, `AUTH_REGISTER_ATTEMPTS`,
`AUTH_RESET_REQUEST_ACCOUNT_ATTEMPTS`, `AUTH_RESET_REQUEST_IP_ATTEMPTS`,
`AUTH_RESET_CONFIRM_IP_ATTEMPTS`, `AUTH_KYC_SUBMISSION_ATTEMPTS`,
`AUTH_RESET_TOKEN_TTL_MINUTES`.

### Progressive backoff

Login and reset-request counters are failure counters. Reaching the threshold
blocks the key for `AUTH_BACKOFF_BASE_SECONDS * 2**step`, capped at
`AUTH_BACKOFF_MAX_SECONDS` (30s, 60s, 120s, 240s, 480s, 900s, 900s...). A quiet
window - no failure for `AUTH_RATE_LIMIT_WINDOW_SECONDS` - resets the step, and
a successful login clears the account key. The per-IP key is never cleared by a
success: one valid account must not buy back the IP budget.

### Uniform answers

- Login: unknown account, wrong password and malformed stored hash all answer
  `400` with `{"detail": "server.Incorrect email or password"}`. A missing
  account is verified against a fixed dummy bcrypt hash
  (`base_login._dummy_password_hash`), so it costs the same as a real wrong
  password instead of answering in microseconds.
- Reset request: always `200 {"ok": true}`, whether or not the address exists.
  The token is only generated and mailed for a real account, and delivery runs
  as a background task so the response time does not depend on it.
- Reset confirm: unknown, expired and reused tokens all answer
  `400 {"detail": "server.Invalid or expired reset token"}`.
- Every block answers `429 {"detail": "server.Too many attempts, try again later"}`
  with `Retry-After: <seconds>`. The body never says which key tripped, so a
  blocked unknown account looks exactly like a blocked real one.

### Password reset contract

The old `GET /v1/public/login/email_recovery_pass/{email}` route is gone. It
generated a temporary password, stored it as a reusable hash for 24 h and
answered `404` for unknown addresses. The replacement is two POSTs:

```
POST /v1/public/login/password_reset/request
  {"email": "user@example.com", "language": "es"}
  -> 200 {"ok": true}            # always, 429 when throttled

POST /v1/public/login/password_reset/confirm
  {"token": "<43-char token from the e-mail>", "new_password": "<8..50 chars>"}
  -> 200 {"ok": true}
  -> 400 {"detail": "server.Invalid or expired reset token"}
  -> 429 (throttled)
```

The token is 256 bits of `secrets.token_urlsafe`, single use, valid for 15
minutes, stored only as SHA-256 in `password_reset_token`, and a new request
invalidates every outstanding token for the account. Confirming increments
`users.token_version` and revokes every refresh session, so any stolen session
dies with the reset. `users.change_hashed_password` is no longer written or
honoured by login.

> Frontend: `superWebStellar/src/services/UserServices.ts` now calls the two
> POSTs (`requestPasswordReset` / `confirmPasswordReset`) and the e-mail link
> lands on the `/reset-password?token=...` route
> (`superWebStellar/src/views/ResetPasswordView.vue`). `superWebAdminStellar`
> has no recovery flow: admins live in `users_admins`, which neither POST
> touches, so adding one there would answer the generic `200` and never send a
> mail.

### Audit trail

`security_audit_event` gets one row per attempt: `login`,
`password_reset_request`, `password_reset_confirm`, `registration` and
`kyc_submission`, with `outcome` (`success`/`failure`/`denied`), an optional
`user_id`, a hashed account identifier, IP, user agent, request id and a short
reason code (`bad_password`, `rate_limited`, `reused`, `expired`, ...). Writes
happen after the main transaction commits and never raise, so an audit failure
cannot block a login. No password, token or hash of either is stored.

## Proxy layer

`docker/proxy/nginx.conf` is the operational example. The repo has no proxy in
`docker-compose.yml`, so it is not wired into the dev stack; place it in front
of the API at the edge. Its zones are independent of the application counters
and are keyed on `$binary_remote_addr`:

- `auth_per_ip`: 10 requests/minute on `POST /v1/public/login/access_token`.
- `auth_write_per_ip`: 20 requests/minute on the reset routes and registration.
- `api_per_ip`: 60 requests/second for everything else, plus a 20-connection
  cap per IP and a 10 MB body limit.

Both layers answer `429`; the proxy body is nginx HTML, so clients must key on
the status code, not the JSON.

Behind the proxy, run uvicorn with `--proxy-headers` (already in
`docker/backend.Dockerfile`) **and** a `--forwarded-allow-ips` that names the
proxy. Without the second flag the app sees the proxy address as
`request.client.host` and every per-IP bucket collapses into one; uvloop's
default only trusts `127.0.0.1`. Never read `X-Forwarded-For` in the app
itself - it is client-controlled.

## Verification

```bash
cd apitokenStellar
uv run pytest tests/test_rate_limit.py            # backoff, timing parity, reset reuse, audit
uv run pytest tests/test_session_security.py      # login/refresh still behave
nginx -t -c docker/proxy/nginx.conf               # syntax of the edge example
```

Manual check for the second layer: with the proxy in front, exceed the app limit
and then the proxy limit separately; the proxy must still return `429` after
restarting the API (proving the counters are independent).
