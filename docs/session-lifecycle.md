# Session lifecycle

How a session is created, carried, rotated, revoked and restored across the API and the two Vue
applications. This is the maintainer reference for OpenSpec `security-hardening` tasks 8.1–8.4, and it
is written against the code, not against the spec:

| Concern | Source of truth |
|---|---|
| Cookie names, flags, rotation, reuse, revocation | `apitokenStellar/api/v1/services/sessions.py` |
| Access token claims and per-request checks | `apitokenStellar/api/v1/base/base_login.py` |
| Login / refresh / logout endpoints | `apitokenStellar/api/v1/endpoints/public/public_login.py` |
| Settings and their defaults | `apitokenStellar/config.py` |
| CORS allowlist | `apitokenStellar/main.py` |
| Client transport, restore, replay | `superWebStellar/src/services/Http-common.ts`, `.../Session.ts`, `.../store.ts` |
| Client transport (admin fork) | `superWebAdminStellar/src/services/Http-common.ts`, `.../Session.ts`, `.../store.ts` |
| Executable proof | `apitokenStellar/tests/test_session_security.py`, `apitokenStellar/tests/test_transport_hardening.py` |

All routes below are registered under the `/v1/public/login` prefix (`api/v1/router.py`).

## 1. At a glance

| Credential | Form | Lifetime | Where the client keeps it | Who can read it |
|---|---|---|---|---|
| Access token | Signed JWT (HS256) | `AUTH_ACCESS_TOKEN_EXPIRE_MINUTES`, default **10 min** | In memory only (`store.state.token`) | JavaScript |
| Refresh token | 256-bit opaque `secrets.token_urlsafe(32)` | `AUTH_REFRESH_TOKEN_EXPIRE_MINUTES`, default **10080 min (7 days)**, sliding | `eara_refresh` cookie | Nobody in script: `HttpOnly` |
| CSRF token | 256-bit opaque `secrets.token_urlsafe(32)` | Same as the refresh session | Cookie `eara_csrf` **and** the login/refresh response body | JavaScript (by design) |

The server stores only SHA-256 hashes of the refresh and CSRF values (`user_session`), so a database
read does not yield a usable cookie.

## 2. Cookies

Both cookies are set by `sessions.set_auth_cookies()` on login and on every successful refresh, and
deleted by `sessions.clear_auth_cookies()` on logout.

| Attribute | `eara_refresh` | `eara_csrf` |
|---|---|---|
| `HttpOnly` | **yes** | no (JavaScript must echo it) |
| `Path` | `AUTH_COOKIE_PATH`, default `/v1/public/login` | same |
| `Max-Age` | `AUTH_REFRESH_TOKEN_EXPIRE_MINUTES * 60` (default `604800`) | same |
| `SameSite` | `AUTH_COOKIE_SAMESITE`, default `lax` | same |
| `Secure` | see below | see below |
| `Domain` | omitted unless `AUTH_COOKIE_DOMAIN` is set (host-only cookie) | same |

Names are overridable with `AUTH_REFRESH_COOKIE_NAME` / `AUTH_CSRF_COOKIE_NAME`; the defaults are
`eara_refresh` and `eara_csrf`.

`Secure` resolution (`sessions.cookie_secure()`):

1. If `AUTH_COOKIE_SECURE` is set, that value wins (bool from the environment).
2. Otherwise the flag is **on for every `ENVIRONMENT` except `development`** — so `test` and
   `production` are always `Secure`, and the plain-HTTP docker stack is not.

Example response headers in development (no `Secure`, no `Domain`):

```
set-cookie: eara_refresh=<43 chars>; HttpOnly; Max-Age=604800; Path=/v1/public/login; SameSite=lax
set-cookie: eara_csrf=<43 chars>; Max-Age=604800; Path=/v1/public/login; SameSite=lax
```

`delete_cookie` is called with the same `Path`, `Domain`, `SameSite` and `Secure` values, which is why
the deletion actually removes the pair instead of leaving a shadow copy on a different path.

**`Path=/v1/public/login` is deliberate and has consequences** — see caveat 1 in §8.

## 3. Endpoints

### 3.1 `POST /v1/public/login/access_token` — log in

Body: `application/x-www-form-urlencoded` (FastAPI `OAuth2PasswordRequestForm`).

| Field | Required | Meaning |
|---|---|---|
| `username` | yes | Investor **email**, or admin **username** when `scope=admin` |
| `password` | yes | Plain password; bcrypt-verified server-side |
| `grant_type` | no | Ignored by the endpoint (both apps send `password`) |
| `scope` | no | Admin login requires exactly `admin`. Anything else takes the investor path |
| `client_secret` | no | Honeypot. **Any non-empty value is rejected with 400** |

Success `200` — sets both cookies, returns no refresh token:

```json
{
  "access_token": "<jwt>",
  "token_type": "bearer",
  "user_id": 42,
  "expiration": 1790000000000,
  "expires_in": 600,
  "csrf_token": "<43 chars, same value as the eara_csrf cookie>"
}
```

- `expiration` is the **refresh-session** expiry in epoch **milliseconds** (computed as
  `now + AUTH_REFRESH_TOKEN_EXPIRE_MINUTES`; it slides on every refresh).
- `expires_in` is the **access-token** lifetime in **seconds**.
- The refresh token never appears in the body (task 8.1); a body containing `refresh_token` or
  `refresh_access_token` is a regression.

Errors:

| Status | `detail` | Cause |
|---|---|---|
| 400 | `server.Incorrect email or password` / `Incorrect email or password` | Unknown account or wrong password (admin path omits the `server.` prefix) |
| 400 | `server.Inactive user` | Investor exists and password is correct but `users.is_active = 0` |
| 400 | `server.It has been more than 24 hours since you retrieved your password. ...` | Expired recovery password |
| 400 | `server.Incorrect email or password` | Non-empty `client_secret` honeypot |

An admin login (`scope=admin`) looks the account up in `users_admins` **by username**; an investor
login looks the account up in `users` **by email**. The two paths issue different claim sets (§5).

### 3.2 `GET /v1/public/login/access_token_refresh` — rotate

Reads `eara_refresh` from the cookie jar — never from `Authorization` — and requires the
`X-CSRF-Token` header. `GET` is retained for compatibility; it has side effects.

Check order (`authenticate_refresh`):

1. No `eara_refresh` cookie → **401** `server.Refresh token missing` (`WWW-Authenticate: Bearer`).
2. No `user_session` row whose `refresh_token_hash` matches → **401**
   `server.Refresh token is not valid` (an access token pasted into the cookie lands here).
3. Row expired (`expires_at <= now`) → mark `is_revoked = 1`, `revoked_reason = 'expired'` (lazily) →
   **401**. This happens *before* the CSRF check.
4. CSRF header missing, not matching `sha256(value) == csrf_token_hash`, or empty → **403**
   `server.CSRF token missing or invalid`.
5. Row revoked:
   - `revoked_reason = 'rotated'` → this is **reuse**: revoke every open row in the same
     `token_family` with `revoked_reason = 'reuse_detected'`, then **401**.
   - any other reason (`logout`, `expired`, `password_change`, `account_disabled`,
     `wallet_rebind`) → **401**, no family action.
6. Otherwise: reload the account, then rotate.

Rotation (`rotate_session`) marks the presented row `is_revoked = 1`,
`revoked_reason = 'rotated'`, updates `last_used_at`, and inserts a new row with the **same**
`token_family`, a new refresh token, a new CSRF token and a fresh `expires_at`. Response body and
cookies are identical in shape to login. Because the CSRF token rotates too, the client **must**
store `csrf_token` from every response, not only from login.

If the account is no longer valid (deleted, deactivated, admin row gone) the refresh fails at the
principal load with **401** and the presented row is **not** rotated or revoked — see caveat 6.

### 3.3 `POST /v1/public/login/logout` — revoke the family

No body. Send the cookie plus `X-CSRF-Token`; both frontends post `null` with `Content-Type:
application/x-www-form-urlencoded`.

| Situation | Result |
|---|---|
| No `eara_refresh` cookie | **200** `{"ok": true}`; both cookies cleared |
| Cookie present but no matching row | **200** `{"ok": true}`; cookies cleared |
| Row found, CSRF missing/wrong | **403** `server.CSRF token missing or invalid`; **cookies are not cleared and the session stays open** |
| Row found, CSRF valid | **200** `{"ok": true}`; every open row in the family revoked with `revoked_reason='logout'`; cookies cleared |

Logout is idempotent: repeating it without a cookie, or with the cookie of an already revoked
session, still returns **200**. A *second* logout with the same still-present cookie also returns 200
(the row is found, the CSRF hash is unchanged, the family update is a no-op).

### 3.4 Error summary

| Endpoint | 401 | 403 |
|---|---|---|
| `/access_token` | not used (bad credentials are **400**) | not used |
| `/access_token_refresh` | missing, unknown or expired cookie; revoked row; invalid account | missing/invalid CSRF header |
| `/logout` | not used | missing/invalid CSRF header while a session row exists |

Protected endpoints answer **401** with `WWW-Authenticate: Bearer` when the access token is invalid,
expired, carries the wrong `token_use`, or fails the current-state checks (§5).

## 4. Server-side session state

`user_session` (`api/v1/models/models_security.py`) is the whole session:

| Column | Purpose |
|---|---|
| `id` | UUID, one row per issued refresh token |
| `user_id` + `role` | Principal; `role` says which table to re-read (`users` vs `users_admins`) because ids overlap |
| `token_family` | UUID shared by every rotation of one login; the revocation unit for reuse/logout |
| `refresh_token_hash`, `csrf_token_hash` | SHA-256 hex only; unique index on the refresh hash |
| `is_revoked`, `revoked_reason` | `rotated`, `reuse_detected`, `logout`, `expired`, `password_change`, `account_disabled`, `wallet_rebind` |
| `expires_at` | Sliding: reset to `now + AUTH_REFRESH_TOKEN_EXPIRE_MINUTES` on each rotation |
| `user_agent`, `ip_address` | Best effort, 255/45 chars, captured on **refresh** (login does not pass the request) |
| `date_created`, `last_used_at` | Audit timestamps (naive UTC) |

Nothing deletes rows. Expiry is enforced on read and marked lazily; there is no pruning job (§8,
caveat 8).

## 5. Access token and per-request authorization

### 5.1 Claims

Issued by `_create_access_token()` with `deps.SECRET_KEY` (`JWT_SECRET_KEY`) and `HS256`.

| Claim | Investor | Admin |
|---|---|---|
| `id` | `str(user.id)` | `str(admin.id)` |
| `role` | `ROLE_USER` | `ROLE_ADMIN` |
| `email`, `kyc_valid`, `language`, `user_type` | from the row at issuance | — |
| `invest_ids`, `username` | — | `username` from the row; `invest_ids` via `getattr(admin, "invest_ids", None)`, which is currently always `null` (the scope lives in `admin_invest_scope`, not on `users_admins`) |
| `token_version` | current row value | always `0` (default added by `setdefault`; never checked for admins) |
| `token_use` | `"access"` | `"access"` |
| `jti`, `iat`, `exp` | yes | yes |

There is no `sub` claim: the principal id is read as `payload.get("sub") or payload.get("id")`.
`wallet_address` is deliberately **not** a claim; it is read from the database when it matters.

### 5.2 Every protected request

`_get_user_login()` does not trust the claims for anything but identity:

1. Decode and require `token_use == "access"`. Refresh tokens are opaque, and legacy/forged refresh
   JWTs are rejected here too.
2. Require `role` ∈ {`ROLE_USER`, `ROLE_ADMIN`} and a non-empty id.
3. Load the row from the table named by `role`. Investor: missing or `is_active = 0` → 401.
4. Compare `token_version` claim with the row when the row has one (investors only). Mismatch → 401.
5. Project the **fresh** row into `UserCurrentLogin` (this is what the endpoint sees) and expose it as
   `request.state.user`.

KYC is refreshed into the principal but is **not** a gate on ordinary protected requests; it gates
the sensitive actions below. A deactivated investor's still-valid access token stops working
immediately because step 3 reads the row.

### 5.3 Sensitive actions

`_require_sensitive_eligibility()` guards `POST /v1/private/mint/quote` and
`POST /v1/private/mint/sign`:

| Condition | Result |
|---|---|
| Caller is not `ROLE_USER` | **403** `server.Sensitive action requires an investor account` |
| Row missing or inactive | **401** |
| `kyc_valid != 1` | **403** `server.KYC is not valid for this account` |
| `users.wallet_address` empty | **409** `server.User has no bound wallet` |
| Active `wallet_binding` row disagrees with `users.wallet_address` | **409** `server.Wallet binding does not match the current wallet` |

The KYC claim in the token is irrelevant here: a token minted with `kyc_valid: 1` is still rejected
after the admin rejects the KYC.

### 5.4 What bumps `token_version` and what revokes sessions

| Event | `token_version` | Open sessions |
|---|---|---|
| Password change (`users.update_password`) | +1 | revoked, `password_change` |
| Deactivation (`users.update_is_active` with `is_active=0`) | +1 | revoked, `account_disabled` |
| KYC decision (`users.update_kyc_status`) | +1 | **kept** — the next refresh re-reads `kyc_valid` |
| Wallet bind/rebind (`services/wallet_identity.py`) | +1, `kyc_valid` reset to 0 | revoked, `wallet_rebind` |

Consequence: a KYC change invalidates access tokens (they are stale) but not the session; the app
recovers by refreshing, which mints a token with the new `kyc_valid` and the new `token_version`.

## 6. Frontend behaviour (both apps)

The two apps are forks; the session code is identical except for the redirect prefix and the
persistence key.

| Item | Admin (`superWebAdminStellar`) | Investor (`superWebStellar`) |
|---|---|---|
| Vuex persist key | `earastellar_admin` | `earastellar` |
| Persisted paths | `['csrf_token']` | `['csrf_token', 'locale']` |
| Redirect when session is lost (dev) | `/earastellaradmin/Logout` | `/earastellarapp/Logout` |
| Redirect when session is lost (prod) | `/Logout` | `/Logout` |

### 6.1 What is stored

- `store.state.token` — access token, **memory only**, never in the persist list.
- `store.state.csrf_token` — persisted. It is not a credential; it is what lets the first refresh
  after a reload be accepted. `AUTH_SUCCESS` overwrites it from every login/refresh response.
- `store.state.expiration` — refresh-session expiry in ms; `isLoggedIn` requires a token **and**
  `expiration` in the future.
- Both stores purge legacy `token` / `token_refresh` keys from `localStorage` once at startup, so an
  upgrade from an older build does not resurrect a persisted access token.

`withCredentials: true` is set on the axios instance, so the `eara_refresh` cookie accompanies the
refresh and logout calls.

### 6.2 Boot: restore after reload

`main.ts` awaits `restoreSession()` before mounting the app, so the router guard sees the real state:

1. If the path ends in `/Logout` (case-insensitive) or there is no persisted `csrf_token`, resolve
   immediately (no request). The guard sends the user to `/login`.
2. Otherwise `refreshSession({ silent: true, timeout: 6000 })` → `GET access_token_refresh` with
   `X-CSRF-Token`.
3. Success commits `AUTH_SUCCESS` (new token, new CSRF, new `expiration`) and the app mounts logged in.
4. Failure (401, 403, timeout, network) commits `AUTH_LOGOUT`, which clears the persisted CSRF value;
   the guard then redirects to `/login`. Restore never rejects: `main.ts` always mounts.

### 6.3 Single-flight refresh and replay

`refreshSession()` keeps one module-level `refresh_in_flight` promise, so any number of simultaneous
401s produce exactly **one** refresh. This is mandatory, not an optimisation: a second rotation of the
same cookie is reuse and revokes the whole family.

Response interceptor, non-session endpoints:

1. Any non-401 → reject unchanged.
2. 401 with `_sessionRetried` already set → the fresh token was refused too, so the session is over →
   `redirectToLogin()`.
3. 401 otherwise → set `_sessionRetried = true`, `refreshSession()`, then replay the original request
   via `http(original)`. The replay passes through the request interceptor again and therefore picks
   up the new bearer from the store; the flag prevents a loop.

Session endpoints (refresh, logout) are handled separately: a 401 or 403 there means the cookie or the
CSRF value is gone, which refreshing cannot fix, so the app redirects — except for logout itself and
silent restores, and never when already on the logout route (that would loop).

### 6.4 Logout

`/logout` is a router route with `meta.logout`; the guard calls `logoutSession()` and only then
navigates to `/login`. `logoutSession()`:

1. No CSRF value known → skip the server call (it would be 403 and leave the cookie alive) and just
   `AUTH_LOGOUT`.
2. Otherwise `POST v1/public/login/logout` with `X-CSRF-Token` and a 5 s timeout; any error is
   swallowed; then `AUTH_LOGOUT`.

`AUTH_LOGOUT` clears the token, the CSRF value and `expiration`; clearing the persisted CSRF value is
what stops `restoreSession()` from logging the browser back in on the next reload.

## 7. CORS and CSRF

`main.py` configures `CORSMiddleware` from `CORS_ALLOWED_ORIGINS`:

- `allow_origins` — the exact list, no wildcard. `"*"` is rejected at settings load.
- `allow_credentials=True` **only** when the list is non-empty.
- `allow_methods` — `GET, POST, PUT, PATCH, DELETE, OPTIONS`.
- `allow_headers` — `Authorization, Content-Type, X-CSRF-Token, X-Request-ID`.
- `expose_headers` — `X-Request-ID`; `max_age=600`.

Development defaults to `http://localhost:8080/8081/8082` and the matching `127.0.0.1` ports; every
other environment defaults to **empty** (no cross-origin access) and must list its origins. A
preflight from an unlisted origin gets no approval (400 with no `access-control-allow-origin`).

CSRF is a double submit bound to the session row: the client echoes the value whose SHA-256 is stored
on that row, and the comparison is `secrets.compare_digest`. A cross-site page can cause the browser
to send the cookie, but it cannot read the CSRF value (different origin) and cannot set
`X-CSRF-Token` without a successful preflight, which the allowlist denies.

Only the refresh and logout endpoints actually check CSRF. The frontends also attach the header to
bearer-authenticated mutations; the server ignores it there.

## 8. Caveats and known limitations

1. **The CSRF cookie is not readable from the app path.** `Path=/v1/public/login` means
   `document.cookie` in `/earastellarapp/...` or `/earastellaradmin/...` never contains `eara_csrf`,
   so the `document.cookie` fallback in `csrfToken()` is dead in practice. The value must come from
   the login/refresh response body and from the persisted store. Sending the cookie to no other
   endpoint is intentional, but it also means the cookie cannot authenticate anything else if the
   design ever grows cookie-authenticated endpoints outside this prefix.

2. **Cross-origin development is same-site only by accident.** `localhost:8081` and
   `127.0.0.1:8123` are different *sites*, so a `SameSite=Lax` cookie is not sent on XHR (and may be
   refused at storage time), and `document.cookie` cannot see it. The docker stack defaults
   `VUE_APP_BASEURL` to `http://127.0.0.1:8123/`, so browse the apps at
   `http://127.0.0.1:8081/earastellaradmin/` and `http://127.0.0.1:8082/earastellarapp/` to stay
   same-site. Mixing `localhost` for the page with `127.0.0.1` for the API lets login return 200 (the
   origin is in the CORS allowlist, so the preflight passes) while the refresh cookie is unusable, and
   the first reload logs the user out.

3. **A truly cross-site deployment needs `AUTH_COOKIE_SAMESITE=none` plus `Secure` cookies over
   HTTPS** (`AUTH_COOKIE_SECURE=true`). `SameSite=None` without `Secure` is discarded by browsers, and
   `Lax` is not sent on cross-site XHR. A same-origin reverse proxy avoids the whole problem.

4. **Restore is bounded.** Boot waits at most 6 s for the refresh (15 s for a refresh triggered by a
   401), then mounts logged out and the guard redirects. If the persisted `csrf_token` is missing
   (cleared storage, first visit, private window) no refresh is attempted at all even when the cookie
   is still valid — the user lands on `/login` and must sign in again.

5. **Multi-tab rotation leaves stale CSRF values in memory.** Cookies are shared between tabs, but
   each tab's Vuex memory is not. When tab B refreshes, the CSRF value rotates; tab A still holds the
   old one and its next refresh or logout gets **403**, which redirects it to `/login`. Reloading tab A
   usually recovers (tab B persisted the new value), but the persisted store is shared: any mutation in
   tab A writes its stale `csrf_token` back to `localStorage`, so the reliable fix is to sign in again.

6. **A refused refresh does not revoke the presented row.** If the account is deactivated directly in
   the database (bypassing `update_is_active`), `GET access_token_refresh` returns 401 at the principal
   load and leaves the row open; if the account is reactivated, the same cookie works again. The admin
   endpoint closes this by bumping `token_version` and revoking the sessions in the same transaction.

7. **Reuse detection requires the CSRF value too.** `authenticate_refresh` checks CSRF before it looks
   at `is_revoked`, so a stolen refresh cookie replayed without the CSRF value yields 403 and does not
   trigger `reuse_detected`. That is the safe direction (an attacker with the cookie alone cannot
   force a denial of service), but it means reuse is only detected when both halves leak or when the
   legitimate client replays.

8. **Sessions are never pruned.** Expired rows are marked `revoked_reason='expired'` the first time
   they are presented, and nothing deletes them. `user_session` grows with every login and every
   rotation; there is no scheduler or maintenance command in the repo. Plan a retention job before
   production volumes.

9. **Admins have no `token_version` and no status column.** `_principal_from_db` returns `None` for
   `ROLE_ADMIN`, so only row existence is checked: an admin access token stays valid for its full
   TTL (10 min) with no way to invalidate it early, and admin sessions can only be killed by logout,
   expiry, or deleting the row. There is also no role-change endpoint — a "role change" means moving
   an account between `users` and `users_admins`, which nothing does in place.

10. **Login failures are not rate limited or uniformly timed yet.** Task 8.5 (per-IP/per-account
    backoff, uniform timing, single-use reset tokens) is still open. Today an unknown email answers
    400 `server.Incorrect email or password` without running bcrypt, while a known email runs it, so
    the timing differs even though the body does not.

11. **An inactive investor can log in with the 24 h recovery password.** In `get_access_token` the
    `is_active` check is the last branch of an `if/elif` chain, so it is skipped when the primary
    password fails but `change_hashed_password` matches within 24 h. A correct primary password for an
    inactive account is still refused with 400.

12. **Refresh is a `GET` with side effects.** A stale bookmark, a prefetch or a retried request can
    rotate the cookie. It is protected by the custom header (no simple cross-site request can send
    it), but do not add `GET` retries in proxies.

## 9. Maintainer checklist

Before changing anything in this area:

- [ ] Any new cookie goes through `sessions.set_auth_cookies()` / `clear_auth_cookies()` so `Path`,
      `SameSite`, `Secure` and `Max-Age` stay in one place, and `clear_auth_cookies()` deletes it with
      the same attributes.
- [ ] If you move `AUTH_COOKIE_PATH` off `/v1/public/login`, re-check that the SPA can still obtain
      `csrf_token` (it comes from the response body, not `document.cookie`) and that every
      cookie-authenticated endpoint lives under the new path.
- [ ] Any new session endpoint must be added to `session_endpoints` in **both** `Http-common.ts`
      files, otherwise the interceptor attaches a bearer token to it and sends its 401s through the
      refresh-and-replay path, which is wrong for a cookie-authenticated call.
- [ ] Never return the refresh token in a body, log it, or store it in `localStorage`; the tests
      assert its absence from the login body.
- [ ] Every new rotation path must issue a new CSRF token and clients must persist the returned
      `csrf_token` — a refresh that keeps the old CSRF value breaks the double submit after reload.
- [ ] Keep the single-flight guard in `refreshSession()`; two concurrent rotations are reuse and log
      the user out.
- [ ] Verify `expires_in` (seconds, access token) and `expiration` (ms, refresh session) are not
      swapped: the store's `isLoggedIn` depends on `expiration`.
- [ ] When adding a state change that should invalidate tokens, bump `users.token_version` **and**
      call `sessions.revoke_user_sessions()` in the same transaction — one without the other leaves a
      usable credential behind.
- [ ] Any change to `token_use`, claim names (`id`, `role`, `token_version`) or the principal loader
      must keep refresh-token-as-bearer rejected; `tests/test_session_security.py` covers it.
- [ ] Run `uv run pytest tests/test_session_security.py tests/test_transport_hardening.py` and, for
      client changes, `yarn lint` in the touched frontend.
- [ ] Update this document and `docs/security-test-matrix.md` rows SS-01…SS-14 in the same change.

## 10. Request examples

Login (investor):

```bash
curl -i -c jar.txt -X POST http://127.0.0.1:8123/v1/public/login/access_token \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode 'username=investor@example.com' \
  --data-urlencode 'password=...' \
  --data 'grant_type=password&scope=user'
```

Admin login (note `scope=admin`; any non-empty `client_secret` is rejected):

```bash
curl -i -c jar.txt -X POST http://127.0.0.1:8123/v1/public/login/access_token \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode 'username=admin' \
  --data-urlencode 'password=admin' \
  --data 'grant_type=password&scope=admin'
```

Refresh, echoing the CSRF value from the login body:

```bash
curl -i -b jar.txt -c jar.txt \
  -H "X-CSRF-Token: $CSRF" \
  http://127.0.0.1:8123/v1/public/login/access_token_refresh
```

Logout:

```bash
curl -i -b jar.txt -c jar.txt -X POST \
  -H "X-CSRF-Token: $CSRF" \
  http://127.0.0.1:8123/v1/public/login/logout
# {"ok":true}
```

Protected request, access token only:

```bash
curl -i -H "Authorization: Bearer $ACCESS_TOKEN" \
  http://127.0.0.1:8123/v1/private/invest/list
```

Manual browser checks (matrix rows SS-01/SS-02):

1. Log in, then reload: DevTools shows exactly one
   `GET /v1/public/login/access_token_refresh` with `X-CSRF-Token`.
2. `localStorage['earastellar']` / `localStorage['earastellar_admin']` contain `csrf_token` (and
   `locale` for the investor app) — no `token`, no `token_refresh`.
3. `document.cookie` never shows `eara_refresh`; `eara_csrf` is also absent outside
   `/v1/public/login` because of `Path` (see caveat 1).
4. Logout, then replay the old refresh call: 401.

## 11. References

- `apitokenStellar/api/v1/services/sessions.py` — cookies, rotation, reuse, revocation, CSRF hash.
- `apitokenStellar/api/v1/base/base_login.py` — access token, principal reload, sensitive eligibility.
- `apitokenStellar/api/v1/endpoints/public/public_login.py` — login, refresh, logout handlers.
- `apitokenStellar/config.py` — `AUTH_*`, `CORS_ALLOWED_ORIGINS`, environment validation.
- `superWebStellar/src/services/Http-common.ts`, `Session.ts`, `store.ts` and the
  `superWebAdminStellar` counterparts.
- `apitokenStellar/tests/test_session_security.py`, `apitokenStellar/tests/test_transport_hardening.py`.
- `docs/security-test-matrix.md` rows SS-01…SS-14.
- `docs/purchase-flow.md`, `docs/wallet-binding.md` — the flows that consume these sessions.
