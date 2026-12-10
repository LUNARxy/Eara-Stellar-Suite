# Local end-to-end test plan

A practical runbook for exercising the whole Eara Stellar Suite on one machine after the
`security-hardening` work. It is a script to follow, not a second specification: every behavioural claim
lives in the referenced document and every scenario ID lives in
[`security-test-matrix.md`](security-test-matrix.md). This page only tells you what to run, in which
order, and what a correct result looks like.

State this revision was checked against: commit `8de2434` on `origin/main`, Docker 29.9 / Compose 5.7,
`uv` 0.13, and the rehearsal environment in `/home/ivan/.config/eara/` (admin `audit-admin`, password
in `testnet-admin-password`, never printed here).

> **Secrets rule for this whole document:** no command prints a password, token, seed or private key.
> Passwords are read with `--data-urlencode "password@file"`, bearer tokens are read from files into a
> curl config file, and database commands read credentials from the container's environment.

---

## 1. Before you start

### Prerequisites

| Tool | Needed for | Check |
|---|---|---|
| Docker + Compose v2.14 or newer | the whole stack | `docker compose version` |
| Node 18–22 (22 recommended) | a **fresh** `node_modules` for either frontend | `node -v` |
| `uv` | backend, migrations, the signing helper | `uv --version` |
| Rust + the pinned toolchain | `cargo test`; `rust-toolchain.toml` installs `nightly-2026-02-03` automatically | `cd stellar_contracts && cargo --version` |
| `stellar` CLI | contract reads, governance scripts | `stellar --version` |
| `python3` | small JSON/HTTP helpers | `python3 -V` |

- [ ] **Node 26 warning.** This machine currently runs Node 26.13. `make verify` works because both
      `node_modules` directories already exist; the version check only runs when they are missing. If you
      delete them, install with Node 22 (`nvm use 22`) — `@achrinza/node-ipc`, pulled in by Vue CLI,
      rejects Node 23+. The same applies to `yarn build`.
- [ ] **Environment file.** The stack reads every mandatory value from
      `/home/ivan/.config/eara/testnet.env`. Confirm it is not world-readable:
      `stat -c '%a %U:%G %n' /home/ivan/.config/eara/testnet.env` → `600 ivan:ivan`.
- [ ] **Do not edit `.env` files in the frontends.** `VUE_APP_BASEURL` is injected by compose and wins
      over the committed `.env.development` (which points at the remote test environment).
- [ ] **Know the ports.** 8080 is deliberately unused; if you change a mapping, change both sides.

| Service | Address | Notes |
|---|---|---|
| API | `http://127.0.0.1:8123` | `/docs`, `/openapi.json` |
| Admin app | `http://127.0.0.1:8081/earastellaradmin/` | **use `127.0.0.1`, not `localhost`** |
| Investor app | `http://127.0.0.1:8082/earastellarapp/` | same-site with the API |
| MySQL | `127.0.0.1:3307` | app user is DML-only |
| Vault | `127.0.0.1:8200` | server mode, file storage |

> **Same-site gotcha.** The browser resolves `VUE_APP_BASEURL` (`http://127.0.0.1:8123/`). If you open the
> apps at `http://localhost:8081`, the page and the API are different *sites*: login returns 200, but the
> `SameSite=Lax` refresh cookie is not sent on XHR and the first reload logs you out. Browse both apps at
> `127.0.0.1`. See [`session-lifecycle.md`](session-lifecycle.md) §8, caveat 2.

### Time estimate

| Phase | First run | Later runs |
|---|---|---|
| Build + first boot (Rust wasm stage included) | 15–25 min | 1–3 min |
| §3 smoke | 15 min | 15 min |
| §4 contracts + governance | 20 min | 10 min |
| §5–§7 bind / KYC / purchases | 40–60 min | 30 min |
| §8–§10 negative, storage, frontend | 30 min | 20 min |
| §11 regression | 5–10 min | 5–10 min |

---

## 2. Bring the stack up

All commands run from the repository root. Define the compose wrapper once per shell:

```bash
cd /home/ivan/Lunar/Eara-Stellar-Suite
export ENVF=/home/ivan/.config/eara/testnet.env
export DC="docker compose --env-file $ENVF -f docker-compose.yml"
export API=http://127.0.0.1:8123
export T=/tmp/opencode/eara-test
umask 077 && mkdir -p "$T" && chmod 700 "$T"
```

Keep this shell for the whole run: it carries `$T`, the helper functions and the test account
variables. A new shell means re-defining them.

- [ ] **The model resolves before anything starts.** This catches a missing variable in the env file:

```bash
$DC config --quiet && echo "compose model OK"
```

Expected: `compose model OK`. A missing value fails with
`error while interpolating services.<svc>.environment.<VAR>: required variable <VAR> is missing a value`.
The required list is in [`environments.md`](environments.md) §2.

- [ ] **Start it.** First run, or after a Dockerfile change:

```bash
$DC up -d --build
```

Later runs, when images already exist:

```bash
$DC up -d
```

`docker compose up -d` **does not rebuild**: it reuses the image tag that is already there. Code changes
under the `api` bind mount are live through `uvicorn --reload`, but an image built before a dependency
change keeps the old graph. After editing `apitokenStellar/pyproject.toml` / `uv.lock`,
`package.json` / `yarn.lock`, or a Dockerfile, re-run the command above with `--build`; otherwise the
container starts from a stale image.

`docker/backend.Dockerfile` compiles `stellar_contracts` in its first stage, so the first build is the
slow one. The `api` bind mount hides the image's wasm copy, which is why compose also mounts
`./stellar_contracts/target/wasm32v1-none/release` at `/contracts-wasm`.

- [ ] **Health.** Expect `Up (healthy)` for `mysql`, `api` and `vault`, plain `Up` for `admin` and
      `investor` (they have no healthcheck), and `Exited (0)` for the four one-shot jobs (`api-migrate`,
      `api-init`, `api-seed`, `vault-seed`):

```bash
$DC ps
```

If `api-migrate` shows a non-zero exit, the API will refuse to start on purpose; see §14.

- [ ] **API, admin and investor respond.** The frontends compile on first boot, so allow a minute and
      watch `$DC logs -f admin` (and `investor`) if the first request is slow:

```bash
curl -fsS -o /dev/null -w 'api      %{http_code}\n' "$API/docs"
curl -fsS -o /dev/null -w 'admin    %{http_code}\n' http://127.0.0.1:8081/earastellaradmin/
curl -fsS -o /dev/null -w 'investor %{http_code}\n' http://127.0.0.1:8082/earastellarapp/
```

Expected: `200` three times.

- [ ] **`/docs` is served but intentionally empty.** Verified on this tree: `app.openapi()["paths"]`
      has **0** entries, because `api/v1/router.py` registers every router with
      `include_in_schema=False`. Do not use `/docs` to discover endpoints; use
      `api/v1/router.py` plus the endpoint modules, and the tables in
      [`purchase-flow.md`](purchase-flow.md) and [`wallet-binding.md`](wallet-binding.md).

- [ ] **Schema is current.** `alembic current` must equal `alembic heads`:

```bash
$DC exec -T api python -m alembic heads
$DC exec -T api python -m alembic current
```

Expected: the same revision string twice (currently `8de2434`'s packaged head). The API repeats this
check at import, so a mismatch shows up as a restart loop with
`Database schema is not at the expected Alembic revision`.

- [ ] **Vault is unsealed.** Never `-dev`; a restart must keep the on-chain signer keys:

```bash
$DC exec -T vault sh -c 'VAULT_ADDR=http://127.0.0.1:8200 vault status'
```

Expected: `Sealed  false`, `Version  1.18.x`, `Storage Type  file`.

- [ ] **Container logs are rotating.** Development caps every service at 20 MiB × 5 (`json-file`):

```bash
$DC config --format json | python3 -c '
import json,sys
d=json.load(sys.stdin)
for n,s in sorted(d["services"].items()):
    print(n, (s.get("logging") or {}).get("driver"), (s.get("logging") or {}).get("options"))'
```

Expected: 9 services, all `json-file {'max-file': '5', 'max-size': '20m'}`.

### Admin login and the cookie/CSRF model

Log in through the API so the mechanics are visible; the UI does the same thing. The password is read
from its file and never appears in `argv`:

```bash
ADMIN_USER=$(grep -E '^ADMIN_USER=' "$ENVF" | cut -d= -f2-)

curl -sS -c "$T/admin.jar" -o "$T/admin.login.json" \
  -X POST "$API/v1/public/login/access_token" \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode "username=$ADMIN_USER" \
  --data-urlencode "password@/home/ivan/.config/eara/testnet-admin-password" \
  --data 'grant_type=password&scope=admin'

python3 - "$T/admin.login.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
print("user_id", d["user_id"], "| expires_in", d["expires_in"],
      "| csrf chars", len(d["csrf_token"]),
      "| refresh_token in body:", "refresh_token" in d)
PY
```

Expected: `user_id 2` (or the seeded id), `expires_in 600`, `csrf chars 43`, `refresh_token in body: False`.
If the admin row is id 2, that is the `audit-admin` bootstrap created by `api-init`.

Save the two usable values to files (no echo):

```bash
python3 - "$T/admin.login.json" "$T" <<'PY'
import json, pathlib, sys
d = json.load(open(sys.argv[1])); t = pathlib.Path(sys.argv[2])
(t/"admin.token").write_text(d["access_token"])
(t/"admin.csrf").write_text(d["csrf_token"])
PY
chmod 600 "$T/admin.token" "$T/admin.csrf"
```

What the response means ([`session-lifecycle.md`](session-lifecycle.md) §1–§3):

| Credential | Where it lives | Lifetime | Readable by JavaScript |
|---|---|---|---|
| Access token (JWT) | response body → app memory | 10 min | yes (not persisted) |
| Refresh token | `eara_refresh` cookie, `HttpOnly`, `Path=/v1/public/login` | 7 days, sliding | **no** |
| CSRF token | `eara_csrf` cookie **and** response body | same as the session | yes, by design |

Only the refresh and logout endpoints check CSRF. The hash of both cookie values is stored in
`user_session`, so a database read yields nothing reusable. `Secure` is off in `development` because the
stack is plain HTTP; it is on for `test` and `production`.

Two helpers are used throughout. The first writes a 0600 curl config, so the bearer never enters
`argv`; the second queries MySQL as the DML user, reading the password from the container's
environment:

```bash
auth() {  # auth <token-file> <curl args...>
  local tok="$1"; shift
  printf 'header = "Authorization: Bearer %s"\n' "$(cat "$tok")" > "$T/auth.cfg"
  chmod 600 "$T/auth.cfg"
  curl -sS -K "$T/auth.cfg" "$@"
}

dbq() {  # dbq "<sql>"
  $DC exec -T mysql sh -c \
    'MYSQL_PWD="$MYSQL_APP_PASSWORD" mysql -u"$MYSQL_APP_USER" "$MYSQL_DATABASE" -e "$1"' _ "$1"
}
```

- [ ] **First authenticated read.** Expect `200` and a JSON list/object:

```bash
auth "$T/admin.token" -o "$T/invests.json" -w 'invest/list %{http_code}\n' \
  "$API/v1/private/invest/list?limit=5"
```

Anonymous access to the same route is `401` with `WWW-Authenticate: Bearer` — a good five-second check:

```bash
curl -sS -o /dev/null -w 'anonymous  %{http_code}\n' "$API/v1/private/invest/list"
```

---

## 3. Smoke (15 min)

Work through this list in order; each step names its expected result.

- [ ] **Admin UI login.** Open `http://127.0.0.1:8081/earastellaradmin/`, sign in as `audit-admin` with
      the password from the file (paste it; do not type it into a terminal that logs).
      Expected: the projects list loads. If it redirects you straight back to `/login`, you are almost
      certainly on `localhost` instead of `127.0.0.1` (§1).
- [ ] **Investor UI login.** A rehearsal investor may already exist but its password is not in this
      checkout. Register a fresh one through the API (the UI at `/register` does the same call):

```bash
INVESTOR_EMAIL="local-test-$(date +%s)@example.test"
printf '%s' "$(openssl rand -hex 16)" > "$T/investor.pw"
chmod 600 "$T/investor.pw"

curl -sS -o "$T/reg.json" -X POST "$API/v1/public/login/create_user" \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode "email=$INVESTOR_EMAIL" \
  --data-urlencode "password@$T/investor.pw" \
  --data 'language=en'

python3 -c "import json;d=json.load(open('$T/reg.json'));print('id',d['id'],'kyc',d['kyc_valid'])"
```

Expected: `id <n> kyc 0`. Registration is rate limited (10 attempts per 15 min per IP and per email), so
do not loop.

- [ ] **Investor login.** Same shape as the admin login, but **without** `scope=admin` (the investor path
      looks the account up by email). Define the helper once; later sections call it again after every
      step that bumps `token_version` (bind, rebind, KYC decision):

```bash
login_investor() {
  curl -sS -c "$T/investor.jar" -o "$T/investor.login.json" \
    -X POST "$API/v1/public/login/access_token" \
    -H 'Content-Type: application/x-www-form-urlencoded' \
    --data-urlencode "username=$INVESTOR_EMAIL" \
    --data-urlencode "password@$T/investor.pw" \
    --data 'grant_type=password&scope=user'
  python3 - "$T/investor.login.json" "$T" <<'PY'
import json, pathlib, sys
d = json.load(open(sys.argv[1])); t = pathlib.Path(sys.argv[2])
(t/"investor.token").write_text(d["access_token"])
(t/"investor.csrf").write_text(d["csrf_token"])
print("user_id", d["user_id"], "csrf chars", len(d["csrf_token"]))
PY
  chmod 600 "$T/investor.token" "$T/investor.csrf"
}

login_investor
```

Expected: `200` and `user_id` equal to the id returned by `create_user`.

- [ ] **Load both dashboards.** Admin: projects list, a project detail, `/UsersList`. Investor:
      `/portfolio`, `/userKYC`, `/wallet`. Expected: no console errors except the expected
      "not deployed"/"no wallet" placeholders.
- [ ] **`/docs` and `/openapi.json`.** `curl -fsS "$API/openapi.json" | python3 -c 'import json,sys;print(len(json.load(sys.stdin)["paths"]))'`
      → `0`, by design (§2).
- [ ] **One authenticated read from each role.** Admin: `GET /v1/private/invest/list`. Investor:
      `GET /v1/private/portfolio/portfolio_table`. Expected `200`; a foreign `user_id` query parameter is
      ignored for investors (see §8).
- [ ] **Refresh rotates both token and CSRF, exactly once on reload.**
      In the browser: log in, then reload with DevTools open. Expected: one
      `GET /v1/public/login/access_token_refresh` carrying `X-CSRF-Token`; no second call.
      From curl:

```bash
curl -sS -b "$T/investor.jar" -c "$T/investor.jar" -o "$T/refresh.json" \
  -H "X-CSRF-Token: $(cat "$T/investor.csrf")" \
  "$API/v1/public/login/access_token_refresh"
```

- [ ] **Logout.** Expected `{"ok":true}`; repeating it still returns `200`.

```bash
curl -sS -b "$T/investor.jar" -c "$T/investor.jar" -X POST \
  -H "X-CSRF-Token: $(cat "$T/investor.csrf")" \
  "$API/v1/public/login/logout"
```

- [ ] **The request log is allowlisted JSON.** After the calls above:

```bash
$DC logs --no-log-prefix api | grep -c '"path":'          # > 0
$DC logs --no-log-prefix api | grep -c '"Authorization"'  # 0
$DC logs --no-log-prefix api | grep -c 'Bearer '          # 0
```

Expected: request lines are a JSON object with exactly `request_id`, `method`, `path`, `status`,
`latency_ms`, `user_id`, `error_code` (`main.py::access_log`). A path containing a query string or any
header would be a regression (DP-08…DP-10). Note that `log.txt` on the host is not this stream; ignore it.

---

## 4. Contracts and governance

### 4.1 Contract tests (no network)

```bash
cd stellar_contracts
cargo test
```

Expected: **290 tests**, split `compliant-id` 72, `lunarxy-token` 207, `simple-token` 11. To see one
crate or one test:

```bash
cargo test -p lunarxy-token
cargo test -p lunarxy-token test_recovery_before_the_timelock_is_refused
```

### 4.2 What is already on testnet (verified 2026-12-04)

| Invest | Contract | `deploy_state` | On-chain signer | Usable for governance? |
|---|---|---|---|---|
| `demo-governance-live` | `CDJVN7KL…3GJ2` | 2 | `f8acdd9c…d5d92b` | **No**: pre-digest ABI, no `get_*_proposal_hash`, no signer rotation |
| `demo-governance-not-deployed` | — | 0 | — | deployment target |
| `demo-governance-unknown-contract` | `CBIELTK6…DAMA` | 2 | — | proves per-invest reads only |
| `invest-rehearsal-security-hard-bkvgq` | `CCV5HVIC…G4NP` | 2 | `null` | **Yes**: current ABI, 3 admins, threshold 2 |

Two consequences worth internalising before you click anything:

- The seeded "live" demo contract is **older than the console**. Opening `/governor/1` will report a
  missing digest or ABI and refuse to sign. That is the fail-closed behaviour described in
  [`governance-console.md`](governance-console.md), not a bug.
- The rehearsal invest's contract has **no signer key yet**. An approved rotation is waiting for its
  timelock (§4.4), so every mint on it fails until then — see §13.

### 4.3 Deploy from the admin UI

- [ ] Open the admin app, go to **Invest projects → project 2 → Deploy contract**
      (`DeployContractView`, route pattern `/InvestProjects/<category_name>/2/deploy`). It pre-fills
      name/symbol and asks for 3–10 admin addresses plus a threshold, because no table holds contract
      admin wallets.
- [ ] Use the local `stellar` profiles as the committee. Print only public addresses:

```bash
for k in admin1 admin2 admin3; do printf '%s %s\n' "$k" "$(stellar keys address "$k")"; done
```

- [ ] Submit with threshold `2`. Expected response fields: `contract_address`, `signer_public_key_hex`
      (64 hex chars), `wasm_hash`, `deploy_state: 2`.

The same call over HTTP (superadmin `audit-admin` has global scope):

```bash
A1=$(stellar keys address admin1); A2=$(stellar keys address admin2); A3=$(stellar keys address admin3)

auth "$T/admin.token" -o "$T/deploy2.json" -w 'deploy %{http_code}\n' \
  -X POST "$API/v1/private/invest/phases_mint/deploy_contract/2" \
  -H "Idempotency-Key: local-test-deploy-invest2-1" \
  -F "admins=[\"$A1\",\"$A2\",\"$A3\"]" -F threshold=2 \
  -F 'name=Demo Governance (not deployed)' -F symbol=DGOV
```

Expected: `200` and a recorded contract. A repeat with the same key returns the recorded result
(`200`); a different key returns `409`. A concurrent second request sees `409` while the claim is held.
If it returns `503`, read [`deployment-lifecycle.md`](deployment-lifecycle.md) §6 — usually Vault or the
platform deploy account, never a silent retry. **A deployed contract cannot be removed**, and the address
stays in the database until a volume reset. It also consumes the seeded "not deployed" demo (`invest 2`),
so that UI state only returns after a reset.

Verify the recorded evidence:

```bash
dbq "SELECT id, slug, deploy_state, contract_address, signer_public_key_hex FROM invest ORDER BY id;"
```

### 4.4 Signer rotation: the 72 h gate

The rehearsal contract already has a fully approved rotation. Read it without signing:

```bash
cd stellar_contracts
./scripts/set-signer-key.sh status --network testnet --source admin1 \
  --contract-id CCV5HVIC3SVMY4777TX5YFKUJC6PAEUZNILUW4Q6Z44G35UEMPZOG4NP
```

Expected (verified): 2 of 2 approvals, `Timelock: 259200 seconds`, an `execute_after` of
`1796558267` = **2026-12-06T11:57:47Z**, `expires_at` `1796903867` = 2026-12-10T11:57:47Z, digest
`3833c3bf…77d4be`, `Stored signer: null`.

- [ ] **Assert, do not attempt an execution.** Before the window, the contract refuses
      `execute_signer_rotation` (`signer rotation timelock not elapsed`), and a submitted attempt would
      only spend a fee. Assert instead:
      - `status` reports 2/2 approvals, `Timelock: 259200`, and `execute_after` in the future;
      - `/governor/<investId>` labels the proposal *timelocked* and keeps Execute disabled;
      - `get_signer_key` on the contract is still `null`.
- [ ] **Know whose key can execute.** The rehearsal contract's committee is
      `contract-admin1/2/3` (`GB3NCL…`, `GCI3DL…`, `GBMCDX…`), not the `admin1..3` `stellar` profiles.
      `set-signer-key.sh execute --source admin1` is only valid on a contract you deployed in §4.3 with
      `admin1..3` as its admins; for the rehearsal contract the prepared
      `~/.config/eara/execute-signer-rotation-2026-12-06.sh` supplies `STELLAR_ACCOUNT` from
      `contract-admin1.secret`. Do **not** run it unless you intend to change the signer.
- [ ] **Why this matters:** after the rotation executes, `get_signer_key` on that contract must equal the
      invest's `signer_public_key_hex` (`53f8340f…d01018`). Only then can `user_mint` verify a signed
      quote. See [`deployment-lifecycle.md`](deployment-lifecycle.md) §4.

For a contract you just deployed in §4.3, open `/governor/2` and review the proposal there first: the
console re-reads the contract immediately before signing and refuses if the digest or any field changed
(`digest-unavailable`, `changed`, `window-unavailable`). Approvals pass the digest; the contract
recomputes it from stored state and rejects a mismatch. This is why the console and the contract must be
released as a pair — the digest layout is implemented twice
(`lunarxy-token/src/governance.rs` and `superWebAdminStellar/src/services/stellar/proposalDigest.ts`) and
pinned by golden vectors on both sides.

**Propose and approve on the contract from §4.3** (optional; costs testnet fees and opens a real
proposal). This assumes you used the HTTP call above, because it needs `$T/deploy2.json`; if you
deployed from the UI, copy the `contract_address` and `signer_public_key_hex` from the response into
those variables first. The signer public key is what the rotation must register:

```bash
NEW_CONTRACT=$(python3 -c "import json;print(json.load(open('$T/deploy2.json'))['contract_address'])")
SIGNER_HEX=$(python3 -c "import json;print(json.load(open('$T/deploy2.json'))['signer_public_key_hex'])")

# admin1 proposes; admin1/admin2 are two of the three admins you passed to the constructor
stellar contract invoke --network testnet --source-account admin1 --id "$NEW_CONTRACT" -- \
  propose_signer_rotation --proposer "$A1" --new_signer "$SIGNER_HEX"

cd stellar_contracts && ./scripts/set-signer-key.sh status --network testnet --source admin1 \
  --contract-id "$NEW_CONTRACT"     # read the digest it prints
cd ..

DIGEST=$(cd stellar_contracts && ./scripts/set-signer-key.sh status --network testnet --source admin1 \
  --contract-id "$NEW_CONTRACT" 2>/dev/null | sed -n 's/.*Proposal digest: //p' | tail -1)

stellar contract invoke --network testnet --source-account admin2 --id "$NEW_CONTRACT" -- \
  approve_signer_rotation --approver "$A2" --proposal_hash "$DIGEST"
```

Expected: after the second approval, `status` shows 2/2, `execute_after` roughly 72 h in the future and
`expires_at` 7 days after creation; `get_signer_key` stays `null` until `execute`. The console on
`/governor/2` should show the same values and keep Execute disabled.

### 4.5 Recovery and the compliance registry

- **Recovery** (burn / sweep, digest kind 9) exists only on a contract deployed from the current wasm.
  Propose it from the console's *Multi-sig: Recovery* panel; treat it exactly like the rotation: reaching
  the threshold only records the last approval, and `execute_recovery` is refused before
  `execute_after`. Assert the window in the panel (`execute_after`, `expires_at`, Execute disabled) and
  do not execute.
- **Trusted-issuer governance on the default registry is not testable in this stack.** The registry the
  backend uses (`CC44C6TF…BYTAC`) predates the issuer-proposal ABI: `set-issuer.sh status` fails with
  `unrecognized subcommand 'get_issuer_proposal_hash'`, and `CompliantIdAdminGovernance.vue` disables
  propose/approve/execute/cancel and says so. That is the documented fail-closed state, not a
  misconfiguration. Exercising it requires deploying a fresh Compliant-ID contract with 3–5 admin keys
  (`scripts/deploy-compliant-id.sh deploy --admins … --threshold …`), pointing the API at it and
  re-issuing every KYC record, because a wallet's certificate lives in one registry only. Do not do that
  casually on a shared testnet registry.

---

## 5. KYC and wallet binding

This section creates one end-to-end investor used again in §6 and §7. Keep `$T/investor.token` and
`$T/wallet.secret`; they are the fixtures.

### 5.1 Create a wallet and bind it

The identity is proven by a signature, never by an administrator edit. Generate an **ephemeral** keypair
so the wallet is not already bound to a previous test user (verified: the rehearsal user holds
`investor1`):

```bash
cd apitokenStellar
uv run python - <<'PY'
import json
from pathlib import Path
from stellar_sdk import Keypair
T = Path("/tmp/opencode/eara-test")
kp = Keypair.random()
(T/"wallet.secret").write_text(kp.secret)
(T/"wallet.secret").chmod(0o600)
json.dump({"wallet": kp.public_key}, open(T/"wallet.json", "w"))
print(kp.public_key)
PY
cd ..
WALLET=$(python3 -c "import json;print(json.load(open('$T/wallet.json'))['wallet'])")
```

- [ ] **Request the challenge** (JSON body):

```bash
auth "$T/investor.token" -o "$T/challenge.json" -w 'challenge %{http_code}\n' \
  -X POST "$API/v1/private/wallet/binding/challenge" \
  -H 'Content-Type: application/json' -d @"$T/wallet.json"
```

Expected: `200`; fields `domain` (`eara-stellar`), `user_id`, `wallet`, `nonce` (64 hex), `issued_at`,
`expires_at` (`issued_at + 300`), and `message`, exactly:

```
eara-stellar|{user_id}|{wallet}|{nonce}|{issued_at}|{expires_at}
```

- [ ] **Sign that exact string, raw Ed25519 bytes**, then submit. The helper reads the secret from the
      0600 file and prints only the signature length; it uses the project's own `stellar_sdk`, not a new
      library:

```bash
cd apitokenStellar
uv run python - "$WALLET" <<'PY'
import json, sys
from pathlib import Path
from stellar_sdk import Keypair
T = Path("/tmp/opencode/eara-test")
ch = json.load(open(T/"challenge.json"))
kp = Keypair.from_secret((T/"wallet.secret").read_text().strip())
assert ch["wallet"] == kp.public_key == sys.argv[1], "wallet mismatch"
sig = kp.sign(ch["message"].encode()).hex()
json.dump({"wallet": ch["wallet"], "nonce": ch["nonce"], "issued_at": ch["issued_at"],
           "expires_at": ch["expires_at"], "signature": sig},
          open(T/"bind.json", "w"))
print("signature bytes", len(sig)//2)
PY
cd ..   # expect: signature bytes 64
```

Do not add a `0x` prefix, do not base64 it, do not recompute the timestamps. The binding endpoint
requires the stored `issued_at`/`expires_at` exactly and a 128-hex-character signature.

- [ ] **Bind**:

```bash
auth "$T/investor.token" -o "$T/bind.out.json" -w 'bind %{http_code}\n' \
  -X POST "$API/v1/private/wallet/binding" \
  -H 'Content-Type: application/json' -d @"$T/bind.json"
```

Expected: `{"wallet": "G…", "rebound": false, "kyc_valid": 0, "token_version": 1}`. A **first** bind
also resets KYC, bumps `token_version` and revokes the account's sessions, so the access token you are
holding is now stale (see 5.4).

- [ ] **Re-login** to get a token that carries the new `token_version`:

```bash
login_investor
```

### 5.2 Country and KYC document

- [ ] **Country first.** Approval reads the physical (then legal) person record; without it the registry
      write is refused with `409 server.KYC country is required before approval`. The investor can update
      their own profile while `kyc_valid != 1`:

```bash
auth "$T/investor.token" -o "$T/profile.out.json" -w 'profile %{http_code}\n' \
  -X PUT "$API/v1/private/users/$(python3 -c "import json;print(json.load(open('$T/reg.json'))['id'])")" \
  -F user_type=0 -F country=ES -F name=Local -F surname=Investor
```

`user_type=0` is not optional here: `_update_user` only writes the physical/legal person row when
`user_type` is present, and the compliance record reads the country from that row.

- [ ] **Upload a KYC file.** The endpoint takes a JSON map of file-type id → data URL in the `files`
      form field (`PUT /v1/private/users/upload_kyc_images/{user_id}`; type `3` is DNI front). A PNG is
      used here because it is the least fragile fixture the pipeline accepts (`both` = images or PDF):

```bash
python3 - <<'PY'
import json
png = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
json.dump({"3": "data:image/png;base64," + png}, open("/tmp/opencode/eara-test/kyc.json", "w"))
PY

auth "$T/investor.token" -o "$T/kyc.out.json" -w 'kyc upload %{http_code}\n' \
  -X PUT "$API/v1/private/users/upload_kyc_images/0" \
  --data-urlencode "files@$T/kyc.json"
```

Expected: `200` and `users.kyc_valid` becomes `2` (to review). Uploads are rate limited (20 per
15 min); 10 MiB maximum; magic bytes are checked before parsing (DP-11, DP-12). The same field accepts a
PDF (`"3": "data:application/pdf;base64,…"`); a valid PDF is simply harder to generate as a fixture than
a 1×1 PNG.

### 5.3 Admin approval and the on-chain record

- [ ] **Approve** (`type_validate=1`). This writes a new compliance record signed by the platform issuer
      from Vault; a registry failure aborts the whole call and leaves `kyc_valid` unchanged:

```bash
INVESTOR_ID=$(python3 -c "import json;print(json.load(open('$T/reg.json'))['id'])")
auth "$T/admin.token" -o "$T/approve.out.json" -w 'approve %{http_code}\n' \
  -X PUT "$API/v1/private/users/update_kyc_status/$INVESTOR_ID" -F type_validate=1
```

- [ ] **Assert the database and the chain.**
      Database: `kyc_valid = 1`, `wallet_address` equals `$WALLET`.
      Backend view of the registry: `is_compliant` returns true.
      Raw record (verified command; shows the issuer and the country):

```bash
dbq "SELECT id, email, kyc_valid, token_version, wallet_address FROM users WHERE id=$INVESTOR_ID;"

auth "$T/admin.token" "$API/v1/private/stellar/is_compliant?wallet=$WALLET&min_level=1"; echo

REGISTRY=$($DC exec -T api printenv COMPLIANT_ID_CONTRACT_ID | tr -d '\r')
stellar contract invoke --network testnet --source-account admin1 --send no \
  --id "$REGISTRY" -- get_compliance --user "$WALLET"
```

Expected: `is_compliant` true; `get_compliance` returns
`{"country_code":"ES","expires_at":…,"issuer":"G…","level":1,"status":"Verified"}`. The issuer is the
platform compliance key, never `$WALLET` — KYC approval does not make an investor a trusted issuer.

The KYC decision bumped `token_version`, so the token from 5.1 is now stale. Start the next step with a
fresh one:

```bash
login_investor
```

### 5.4 Rebind: KYC resets, sessions die

- [ ] **Generate and bind a second wallet.** Same flow, different filenames:

```bash
cd apitokenStellar
uv run python - <<'PY'
import json
from pathlib import Path
from stellar_sdk import Keypair
T = Path("/tmp/opencode/eara-test")
kp = Keypair.random()
(T/"wallet2.secret").write_text(kp.secret); (T/"wallet2.secret").chmod(0o600)
json.dump({"wallet": kp.public_key}, open(T/"wallet2.json", "w"))
print(kp.public_key)
PY
cd ..

auth "$T/investor.token" -o "$T/challenge2.json" -X POST "$API/v1/private/wallet/binding/challenge" \
  -H 'Content-Type: application/json' -d @"$T/wallet2.json"

cd apitokenStellar
uv run python - <<'PY'
import json
from pathlib import Path
from stellar_sdk import Keypair
T = Path("/tmp/opencode/eara-test")
ch = json.load(open(T/"challenge2.json"))
kp = Keypair.from_secret((T/"wallet2.secret").read_text().strip())
json.dump({"wallet": ch["wallet"], "nonce": ch["nonce"], "issued_at": ch["issued_at"],
           "expires_at": ch["expires_at"], "signature": kp.sign(ch["message"].encode()).hex()},
          open(T/"bind2.json", "w"))
PY
cd ..

auth "$T/investor.token" -o "$T/bind2.out.json" -w 'rebind %{http_code}\n' \
  -X POST "$API/v1/private/wallet/binding" \
  -H 'Content-Type: application/json' -d @"$T/bind2.json"
```

      Expected: `rebound: true`, `kyc_valid: 0`, `token_version` incremented.
- [ ] **The old access token is now refused.** The version check is enforced per request on this tree
      (`base_login._get_user_login` compares the claim with the row), so the *next* call with the old
      token is `401`:

```bash
auth "$T/investor.token" -o /dev/null -w 'stale token %{http_code}\n' "$API/v1/private/users/user"
```

Expected: `401`. Re-login before the next check:

```bash
login_investor
```

(`docs/wallet-binding.md` §*Sessions* still says enforcement is pending; that paragraph is stale against
`api/v1/base/base_login.py`.)
- [ ] **The new wallet is not compliant yet.** A purchase or a mint-signature request must fail with
      `403 server.Wallet is not compliant for this purchase`, and the failed check rewrites
      `kyc_valid` from `0` to `3`.
- [ ] **Audit the rebind from the database** (there is no HTTP endpoint):

```bash
dbq "SELECT wallet_address AS old_wallet, bound_at, revoked_at, reason, acting_user_id
     FROM wallet_binding_history WHERE user_id=$INVESTOR_ID ORDER BY revoked_at DESC;"
dbq "SELECT wallet_address AS current_wallet, bound_at, network FROM wallet_binding WHERE user_id=$INVESTOR_ID;"
```

- [ ] **Re-approve** with the same admin call, then confirm `is_compliant` is true for the new wallet.
      The old wallet's record still exists on-chain; it simply does not apply to the account any more.
      Keep the **second** wallet as the active fixture for §6–§7:

```bash
W2=$(python3 -c "import json;print(json.load(open('$T/wallet2.json'))['wallet'])"); export WALLET="$W2"
login_investor   # the rebind and the re-approval both bumped token_version
```

---

## 6. Fiat purchase (custodial)

**Read this first.** Approval mints with the invest relayer and requires an on-chain `signer_key` that
matches the backend's Vault signer. On this tree the rehearsal invest's contract has `null` until the
rotation in §4.4 executes (2026-12-06T11:57:47Z). Until then the pre-mint half is fully testable and
**approval is expected to return `502` and leave the order `approved`** — that is the documented
"definitive on-chain failure, retryable" branch, not a crash. Run the whole section; record the `502` as
the blocker, then repeat the approval after the window opens.

Access tokens live 10 minutes. If a call answers `401` mid-section, re-run `login_investor` (investor) or
the admin login from §2; that is session expiry, not a security failure.

### 6.1 Preflight

The commands below use invest `4`; substitute your own id everywhere if you picked another one.

- [ ] **Pick the invest and confirm it is deployed, not paused, not completed.** Use the rehearsal invest
      (`id 4`) once its signer is registered, or the one you deployed in §4.3.
- [ ] **Confirm the treasury is funded and see its spendable XLM** (the API computes balance minus
      selling liabilities minus the base reserve). `treasury_is_funded: false` is a `409` at approval, so
      fund it before clicking:

```bash
auth "$T/admin.token" "$API/v1/private/marketplace/promoter_contribution/list/4" |
  python3 -c 'import json,sys;d=json.load(sys.stdin);print({k:d.get(k) for k in ("treasury_wallet","treasury_spendable_xlm","treasury_is_funded")})'
```

- [ ] **If that reports `treasury_is_funded: false`, fund it with one command** (from the repository
      root; the stack must be up). It resolves the treasury address from Vault, never prints the key and
      never rotates it:

```bash
scripts/fund-treasury.sh 4 --dry-run   # resolve and report; touches nothing
scripts/fund-treasury.sh 4             # create a missing account with the friendbot, verify tx/ledger/balance
```

      **Testnet only:** it refuses when `STELLAR_NETWORK` is not `testnet`. The friendbot only *creates*
      accounts, so a treasury that already exists with a low balance is not fauceted — the command stops
      and tells you to send a payment from another funded testnet account. `--min-xlm` (default `0.5`,
      the backend's own mint threshold) sets what counts as funded. The wrapper runs the backend module
      inside `eara-api`; to run it on the host instead:
      `cd apitokenStellar && uv run python -m process.fund_treasury 4 --dry-run`. It never creates a
      missing key: that stays with `uv run python -m process.provision_relayers --invest 4` or a deploy.

- [ ] **Compare Vault signer and on-chain signer** (the one check that decides whether approval can
      succeed):

```bash
dbq "SELECT signer_public_key_hex FROM invest WHERE id=4;"
CONTRACT=$(dbq "SELECT contract_address FROM invest WHERE id=4;" | tail -1)
stellar contract invoke --network testnet --source-account admin1 --send no \
  --id "$CONTRACT" -- get_signer_key
```

Expected after the rotation: the same 64 hex chars. Before it: `null`, and §6.4's approval is blocked.

### 6.2 Create the order

`POST /v1/private/marketplace/buy_tokens` (form: `invest_id`, `num_tokens`, `type_buy`,
`signature_documents_id`). The order snapshots `amount`, `unit_price`, `total_payment`,
`payment_token`, `treasury`, `network` and `phase`:

```bash
auth "$T/investor.token" -o "$T/order.json" -w 'order %{http_code}\n' \
  -X POST "$API/v1/private/marketplace/buy_tokens" \
  -F invest_id=4 -F num_tokens=1 -F type_buy=1 -F signature_documents_id=0

python3 - "$T/order.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
assert d["status"] == "pending_payment", d
assert d["total_payment"] == d["amount"] * d["unit_price"], d
print("order", d["order_id"], "amount", d["amount"], "unit", d["unit_price"], "total", d["total_payment"])
PY
```

Expected: `pending_payment`, `total_payment == amount × unit_price` with integer arithmetic, and a
`payment_token` of `native` (XLM). `409` here usually means paused/completed/quota/payment token not
configured; `400` means the ticket size or remaining quota is invalid.

- [ ] **Record the invariant to prove later:** the treasury's token balance must not change. Read it
      before and after approval:

```bash
TREASURY=$(python3 -c "import json;print(json.load(open('$T/order.json'))['treasury'])")
stellar contract invoke --network testnet --source-account admin1 --send no \
  --id "$CONTRACT" -- balance --account "$TREASURY"
```

### 6.3 Proof upload

`POST /v1/private/marketplace/buy_tokens/{order_id}/proof` (multipart `file`, owner only,
`pending_payment` only, 10 MiB max). The plaintext is enveloped (AES-256-GCM, Vault Transit-wrapped key,
order id in the AAD) and shredded; the row keeps the storage key, `proof_storage_kind='encrypted'` and
`proof_sha256`.

```bash
ORDER=$(python3 -c "import json;print(json.load(open('$T/order.json'))['order_id'])")

# 1x1 PNG fixture; any PDF/JPEG/PNG/GIF under 10 MiB works.
python3 - "$T" <<'PY'
import base64, pathlib, sys
png = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
pathlib.Path(sys.argv[1], "proof.png").write_bytes(png)
PY

auth "$T/investor.token" -o "$T/proof.out.json" -w 'proof %{http_code}\n' \
  -X POST "$API/v1/private/marketplace/buy_tokens/$ORDER/proof" \
  -F "file=@$T/proof.png;type=image/png"
```

Expected: `{"order_id": …, "status": "pending_payment", "proof_uploaded": true}`.

- [ ] **No mint yet.** `GET` the order: `status` is still `pending_payment`, `proof_uploaded: true`,
      `receipt_status: null`, `credited: false`. And the treasury balance still equals the pre-order value.
- [ ] **An order without proof cannot be approved** — create a second order and try §6.4 immediately;
      expect `409` (PL-02).

### 6.4 Approve, then poll the result

```bash
auth "$T/admin.token" -o "$T/approve_order.json" -w 'approve %{http_code}\n' \
  -X POST "$API/v1/private/marketplace/buy_tokens/$ORDER/approve"
cat "$T/approve_order.json"; echo

auth "$T/investor.token" "$API/v1/private/marketplace/buy_tokens/$ORDER" |
  python3 -c 'import json,sys;d=json.load(sys.stdin);print({k:d.get(k) for k in ("status","receipt_status","tx_hash","credited","proof_uploaded")})'
```

Two allowed outcomes:

| Outcome | HTTP | What it proves | What to assert |
|---|---|---|---|
| Signer registered (after §4.4) | `200` | full fiat path | order `confirmed`, `receipt_status paid`, `credited true`, a `custodial_position` exists with `available_amount = amount`, `delivered_amount = 0`, and the treasury balance rose by `amount` |
| Signer absent (today) | `502` | fail-closed mint | order stays `approved`, no `payment_receipt`, no `custodial_position`, treasury balance unchanged; a retry after the rotation succeeds |

- [ ] **Ledger invariants** (run after a successful approval):

```bash
dbq "SELECT id, order_id, status, amount, available_amount, delivered_amount FROM custodial_position WHERE order_id='$ORDER';"
dbq "SELECT order_id, status, tx_hash FROM payment_receipt WHERE order_id='$ORDER';"
```

Expected: one paid receipt, one held position, `available_amount + delivered_amount = amount`.
A second approval of a confirmed order returns the recorded result and mints nothing new; a second
approval racing the first returns `409` (`fiat-issue:{order_id}`).

- [ ] **Reject path** (separate order): `POST …/{order_id}/reject` with `reason=` → `rejected`. A
      confirmed order cannot be rejected (`409`).

### 6.5 Delivery

`POST /v1/private/marketplace/custodial_positions/{position_id}/deliver`, body `{"amount": n}`,
**required** `Idempotency-Key`. Only after a confirmed order with a paid receipt. A request without
the header is `400` (`server.Idempotency-Key header is required`).

```bash
POSITION=$(dbq "SELECT id FROM custodial_position WHERE order_id='$ORDER' LIMIT 1;" | tail -1)

auth "$T/admin.token" -o "$T/deliver.out.json" -w 'deliver %{http_code}\n' \
  -X POST "$API/v1/private/marketplace/custodial_positions/$POSITION/deliver" \
  -H "Idempotency-Key: local-test-delivery-$POSITION-1" \
  -H 'Content-Type: application/json' -d '{"amount": 1}'
```

Expected: `200` with `available_amount` down and `delivered_amount` up, never past `amount`; the
investor's current wallet receives `transfer(treasury → wallet)`. A non-compliant recipient is `403`; an
unreachable registry is `503` and the position returns to `held`; an unknown submission outcome is `503`
and deliberately leaves the position `delivering` (do not retry blindly). Repeating with the same
idempotency key returns the recorded response; a second delivery of the same amount needs a **new**
key. A request with no `Idempotency-Key` is `400`. On the `502` branch there is no position, so skip
this step.

- [ ] **Assert the recipient is the current wallet**, not a previous one: bind changes affect future
      deliveries only; `deliver` reads the active `wallet_binding`.
- [ ] **Reconciliation gate.** Run the command (it appends a report row; it never repairs):

```bash
cd apitokenStellar
uv run python -m process.reconcile_custody
```

Expected: exit `0` and `ok` per investment. Exit `2` blocks new fiat positions with
`409 server.Custodial reconciliation is <status>; new positions are blocked`. Reports go to
`reconciliation_report`; there is no HTTP endpoint.

---

## 7. Crypto purchase (self-service)

The quote half is testable now. The on-chain half needs the same registered signer as §6, plus a funded
wallet. This machine's `investor1` has 10,000 XLM on testnet, but it is bound to the rehearsal account
whose password is unknown; the ephemeral wallet from §5 is empty. Fund it with Friendbot before signing:

```bash
curl -fsS "https://friendbot.stellar.org?addr=$WALLET" > "$T/friendbot.json" && echo funded
```

### 7.1 Quote

`GET /v1/private/tokens/mint_signature_token_stellar/{invest_id}?address=<wallet>&amount=<tokens>`
(investor or admin). `address` must equal the caller's bound wallet, or `406`.

```bash
auth "$T/investor.token" -o "$T/quote.json" -w 'quote %{http_code}\n' \
  "$API/v1/private/tokens/mint_signature_token_stellar/4?address=$WALLET&amount=1"

python3 - "$T/quote.json" "$WALLET" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
for k in ("order_id","quote_id","nonce","expires_at","signer_public_key","payment_token",
          "treasury","contract","caller","network","network_id","function","amount",
          "total_payment","signature"):
    assert k in d, k
assert d["caller"] == sys.argv[2], (d["caller"], sys.argv[2])
print("order", d["order_id"], "quote", d["quote_id"], "expires", d["expires_at"],
      "amount", d["amount"], "total", d["total_payment"], "contract", d["contract"])
PY
```

Expected also: a crypto order in `submitted`, a persisted `mint_quote` consumed in the signing
transaction, default TTL 900 s (maximum 3600), and **no** custodial position.

- [ ] **Assert the signed fields.** `contract`, `caller`, `amount`, `total_payment`, `treasury`,
      `payment_token`, `network` and `expires_at` must equal the order returned by
      `GET /buy_tokens/{order_id}`. The investor app does this comparison in
      `superWebStellar/src/services/stellar/purchaseAuthorization.ts` and aborts before the wallet signs
      (SMQ-17).
- [ ] **Note the treasury address** — the same account `user_mint` credits. The relayer *is* the
      treasury by design.

### 7.2 Submit the mint (no browser required)

The contract call is `user_mint_with_token(caller, amount, payment_token, treasury, total_payment,
quote_id, nonce, expires_at, signature)`. Submit it from the investor's key with the `stellar` CLI. The
secret is passed through the environment, never as an argument (the CLI reads `STELLAR_ACCOUNT`, which
the repo's own rotation script relies on too):

```bash
export STELLAR_ACCOUNT="$(cat "$T/wallet2.secret")"   # the wallet that is bound now
```

Then:

```bash
stellar contract invoke --network testnet --id "$(python3 -c "import json;print(json.load(open('$T/quote.json'))['contract'])")" -- \
  user_mint_with_token \
  --caller "$(python3 -c "import json;print(json.load(open('$T/quote.json'))['caller'])")" \
  --amount "$(python3 -c "import json;print(json.load(open('$T/quote.json'))['amount'])")" \
  --payment_token "$(python3 -c "import json;print(json.load(open('$T/quote.json'))['payment_token'])")" \
  --treasury "$(python3 -c "import json;print(json.load(open('$T/quote.json'))['treasury'])")" \
  --total_payment "$(python3 -c "import json;print(json.load(open('$T/quote.json'))['total_payment'])")" \
  --quote_id "$(python3 -c "import json;print(json.load(open('$T/quote.json'))['quote_id'])")" \
  --nonce "$(python3 -c "import json;print(json.load(open('$T/quote.json'))['nonce'])")" \
  --expires_at "$(python3 -c "import json;print(json.load(open('$T/quote.json'))['expires_at'])")" \
  --signature "$(python3 -c "import json;print(json.load(open('$T/quote.json'))['signature'])")"
unset STELLAR_ACCOUNT
```

Expected today: the transaction fails because the contract has no signer key; it still produces a hash.
After §4.4: `SUCCESS`, and the caller's balance rises by `amount` while the treasury receives
`total_payment` in the payment token. Record the hash either way.

### 7.3 Confirm and poll

```bash
ORDER_ID=$(python3 -c "import json;print(json.load(open('$T/quote.json'))['order_id'])")
TX="<paste the hash printed above>"
auth "$T/investor.token" -o "$T/confirm.json" -w 'confirm %{http_code}\n' \
  -X POST "$API/v1/private/marketplace/buy_tokens/$ORDER_ID/confirm" \
  -H 'Content-Type: application/json' -d "{\"tx_hash\":\"$TX\"}"
```

(`ORDER_ID` is `order_id` from the quote response.) Expected: `202` with `order_id`, `status`,
`receipt_status`, `tx_hash`; confirmation runs in the background. Then poll
`GET /v1/private/marketplace/buy_tokens/{order_id}` until `status` is `confirmed` or `failed`.

- [ ] **Success path (after the signer exists):** receipt `paid`, `credited: true`, order confirmed
      exactly once, token row inserted. Polls create no work; a replayed hash does not double-credit
      (unique per network).
- [ ] **Failure path (today):** the receipt is `failed`, the order becomes `failed`, nothing is credited.
      The `410 Gone` `check_transaction` route is dead by design; do not use it.

### 7.4 Negative quote tests

| Test | How | Expected |
|---|---|---|
| Altered quote | Change `amount` or `total_payment` in the invoke args | contract rejects the signature; no credit |
| Expired quote | Wait past `expires_at` (900 s), then submit | contract rejects; no credit |
| Reused quote | Submit the same args twice (or reuse `quote_id` with a new nonce) | second attempt fails: quote consumed and/or nonce advanced |
| Wrong caller | Submit with another wallet as `caller` | `test_v2_rejects_cross_caller` equivalent; on-chain rejection |

These are meaningful only with a signer registered; otherwise they fail earlier for the wrong reason.
The same invariants are covered without a wallet by
`uv run pytest tests/test_quotes.py tests/test_signing.py` (SMQ-01…SMQ-22).

---

## 8. Security negative tests

Run these after §3–§7. Two rules: **never use the only admin account for a lockout test**, and treat every
`404` where you expected `403` as correct for tenant isolation (the API must not confirm existence).

- [ ] **IDOR / cross-user portfolio.** Register a second investor (B) and keep its token separate; the
      `user_id` filter is then overwritten with the caller's id, so B can never widen its view:

```bash
B_EMAIL="local-test-b-$(date +%s)@example.test"
printf '%s' "$(openssl rand -hex 16)" > "$T/investorB.pw"; chmod 600 "$T/investorB.pw"
curl -sS -o /dev/null -X POST "$API/v1/public/login/create_user" \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode "email=$B_EMAIL" --data-urlencode "password@$T/investorB.pw" --data 'language=en'
curl -sS -c "$T/investorB.jar" -o "$T/investorB.login.json" \
  -X POST "$API/v1/public/login/access_token" \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode "username=$B_EMAIL" --data-urlencode "password@$T/investorB.pw" \
  --data 'grant_type=password&scope=user'
python3 -c "import json;print(json.load(open('$T/investorB.login.json'))['access_token'])" > "$T/investorB.token"

auth "$T/investorB.token" "$API/v1/private/portfolio/portfolio_table?user_id=$INVESTOR_ID" |
  python3 -c 'import json,sys;d=json.load(sys.stdin);print("type", type(d).__name__, "rows", len(d) if isinstance(d,list) else d)'
```

Expected: B's own (empty) portfolio, never A's rows. A foreign order id returns `404`:
`GET /v1/private/marketplace/buy_tokens/<A's order>` with B's token.

- [ ] **Admin invest scope.** There is no admin-registration endpoint, so this needs a second admin row
      inserted by hand and one scope grant. Optional, but it is the only way to see AC-01…AC-06 live:

```bash
HASH=$(cd apitokenStellar && uv run python -c 'from api.v1.base.base_login import _get_password_hash; print(_get_password_hash("scoped-admin-test-pass"))')
dbq "INSERT INTO users_admins (user, hashed_password, date_created, role) VALUES ('scoped-admin', '$HASH', NOW(), 'ROLE_PROJECT_ADMIN');"
dbq "INSERT INTO admin_invest_scope (admin_id, invest_id) SELECT id, 1 FROM users_admins WHERE user='scoped-admin';"
```

Expected: that admin gets `404 server.Invest not found` for invest 2, can read invest 1, and cannot deploy
or run governance elsewhere. Every denial writes an `invest_scope` audit row. Remove the fixture afterwards:

```bash
dbq "DELETE FROM admin_invest_scope WHERE admin_id=(SELECT id FROM users_admins WHERE user='scoped-admin');"
dbq "DELETE FROM users_admins WHERE user='scoped-admin';"
```

- [ ] **CSRF missing.** Refresh without `X-CSRF-Token` → `403 server.CSRF token missing or invalid`, and
      the session stays open. Logout without it → `403` and cookies are not cleared.
- [ ] **Refresh reuse.** Save the cookie jar and CSRF value *before* a rotation, rotate, then replay the
      old pair. Expected: `401`, and the whole token family is revoked (`reuse_detected`), so the new
      session also dies. Do this last in a session:

```bash
cp "$T/investor.jar" "$T/reuse.jar"; cp "$T/investor.csrf" "$T/reuse.csrf"

curl -sS -b "$T/investor.jar" -c "$T/investor.jar" -o "$T/rotate.json" \
  -H "X-CSRF-Token: $(cat "$T/investor.csrf")" "$API/v1/public/login/access_token_refresh"
python3 - "$T/rotate.json" "$T" <<'PY'
import json, pathlib, sys
d = json.load(open(sys.argv[1])); t = pathlib.Path(sys.argv[2])
(t/"investor.token").write_text(d["access_token"]); (t/"investor.csrf").write_text(d["csrf_token"])
PY

curl -sS -b "$T/reuse.jar" -o /dev/null -w 'replay      %{http_code}\n' \
  -H "X-CSRF-Token: $(cat "$T/reuse.csrf")" "$API/v1/public/login/access_token_refresh"
curl -sS -b "$T/investor.jar" -o /dev/null -w 'new session %{http_code}\n' \
  -H "X-CSRF-Token: $(cat "$T/investor.csrf")" "$API/v1/public/login/access_token_refresh"
```

Expected: `replay 401`, then `new session 401` (the whole family is revoked). Log in again afterwards.
- [ ] **Rate limits.** Five wrong passwords for one account → `429` for 15 min; twenty from one IP →
      `429`. Use a throwaway email and **never** `audit-admin`. A login `429` carries `Retry-After` and
      the same body for known and unknown accounts.
- [ ] **Upload size.** 11 MiB → `413` before the body is read; a file whose magic bytes lie about its
      type → rejected before parsing; a pathological PDF is bounded and its temp file removed
      (`tests/test_uploads.py`).
- [ ] **XSS payload.** As admin, set a KYC rejection reason to `<script>alert(1)</script>` and read the
      user back. Expected: the reason is stored as plain text (no markup); the UI never renders KYC text
      as HTML. For CMS content, paste the same payload into a project description; it is sanitized on
      write and on serve, and a `<script>` never executes.
- [ ] **CSV injection.** Set an investor name to `=cmd|' /C calc'!A0`, export the users CSV, and open it.
      Expected: the value is rendered as data, not evaluated (the export builds the CSV without a DOM).
- [ ] **External / forwarded URL.** Take a `download_url` from `GET /v1/private/users/user`, fetch it
      with its own signature (expect `200`), then use it as another user or replace a query parameter.
      Expected: `403`. The URL is relative, HMAC-bound to document + owner + requester + role + purpose +
      expiry, and the principal is re-read from the database on every request.
- [ ] **Compliance denial.** Before KYC approval, ask for a mint quote with the bound wallet → `403`
      (`server.Wallet is not compliant for this purchase`). After a rebind, the same request fails again
      until re-approval.
- [ ] **Wrong network.** Client-side: with Freighter, switch to mainnet and try to pay; the app refuses
      before signing (`tests/walletNetwork.test.ts`). Server-side, a transaction from another network is
      rejected by the receipt verifier (PL-09).
- [ ] **Stale KYC.** Reject the investor (`type_validate=3`) after approval, then request a mint quote
      with the still-valid access token. Expected: `403 server.KYC is not valid for this account`; the
      token's `kyc_valid` claim is irrelevant because the row is re-read.

---

## 9. Data at rest and logs

- [ ] **KYC files are ciphertext, 0600, under their own volume.** The host checkout's
      `apitokenStellar/private/kyc` stays empty; the named volume is mounted over it:

```bash
$DC exec -T api sh -c 'find /app/private/kyc -type f | head -5'
$DC exec -T api sh -c 'f=$(find /app/private/kyc -type f -name "*.kyc" | head -1); echo "$f"; stat -c "%a %U:%G" "$f"; head -c 8 "$f"; echo'
```

Expected: a `.kyc` path, mode `600`, and the magic `EARAKYC1`. Sidecars (`*.meta`) hold digest and
metadata only, never content or keys, and are `0600` too:

```bash
$DC exec -T api sh -c 'find /app/private/kyc -name "*.meta" -exec stat -c "%a" {} + | sort | uniq -c'
```

- [ ] **Payment proofs and supporting documents are ciphertext** (`EARADOC1`), under
      `/app/private/documents`:

```bash
$DC exec -T api sh -c 'find /app/private/documents -type f | head -5'
$DC exec -T api sh -c 'f=$(find /app/private/documents -type f | head -1); stat -c "%a %U:%G" "$f"; head -c 8 "$f"; echo'
```

- [ ] **No plaintext leaks into the ciphertext tree.** This must print nothing:

```bash
$DC exec -T api sh -c 'grep -rl "%PDF-" /app/private/kyc /app/private/documents 2>/dev/null | head'
```

- [ ] **No static route to `private/`.** `curl -sS -o /dev/null -w '%{http_code}\n' "$API/private/kyc"` →
      `404`. There is no nginx `private/` location in front of the API either
      (`docker/proxy/nginx.conf`).
- [ ] **Signed URL lifetime.** Mint one and inspect it:

```bash
auth "$T/investor.token" "$API/v1/private/users/user" > "$T/user.json"
python3 - "$T/user.json" "$T" <<'PY'
import json, sys, time, pathlib
from datetime import datetime
d = json.load(open(sys.argv[1]))
item = d["list_documents"][0]
t = pathlib.Path(sys.argv[2])
(t/"doc.url").write_text(item["download_url"])
exp = datetime.fromisoformat(item["download_expires_at"]).timestamp()
print("expires_at", item["download_expires_at"], "| ttl <= 300:", exp - time.time() <= 300)
PY
curl -sS -o /dev/null -w 'signed url %{http_code}\n' "$API$(cat "$T/doc.url")"
```

Expected: TTL at most 300 s (`KYC_SIGNED_URL_TTL_SECONDS`), fetch `200`, tampered signature `403`.
Waiting 5 minutes and retrying must return `403`; that wait is optional because the HMAC check is
already covered by `tests/test_kyc_documents.py`.
- [ ] **Log rotation is bounded.** Development is 20 MiB × 5; production is 50 MiB × 5. The dev check is
      in §2. For production, without starting it:

```bash
touch "$T/vault-token"; chmod 600 "$T/vault-token"
JWT_SECRET_KEY=x MYSQL_ROOT_PASSWORD=x MYSQL_APP_PASSWORD=x MYSQL_MIGRATE_PASSWORD=x \
STELLAR_NETWORK=testnet CORS_ALLOWED_ORIGINS='["https://example.invalid"]' \
VAULT_ADDR=http://vault:8200 VAULT_API_TOKEN_FILE="$T/vault-token" \
ADMIN_USER=x ADMIN_PASSWORD=x REDIS_PASSWORD=x \
ANTIVIRUS_COMMAND='clamdscan --no-summary --infected' \
  docker compose -f docker-compose.prod.yml config --format json |
python3 -c 'import json,sys;d=json.load(sys.stdin);[print(n,(s.get("logging") or {}).get("options")) for n,s in sorted(d["services"].items())]'
```

Expected: every service `{'max-file': '5', 'max-size': '50m'}`. (`touch "$T/vault-token"` first: compose
checks that the secret file exists.) The snippet in `docs/log-retention.md` §6 omits
`REDIS_PASSWORD` and `ANTIVIRUS_COMMAND`, so as written it fails on the current prod file — use this one.

- [ ] **At-rest encryption is a host task with an executable check (D-06).** Run
      `scripts/verify-log-encryption.sh` (or `make verify-log-encryption`) on the Docker host and require
      exit `0`: it resolves `DockerRootDir` and proves the backing device is LUKS/dm-crypt. Exit `2`
      means plaintext (or undeterminable) and is a finding; exit `3` means run it where the daemon is.
      The `json-file` driver itself writes plaintext, so the script asserts the filesystem, not the
      driver. Not part of `make verify` — see [`log-retention.md`](log-retention.md#52-verification).

---

## 10. Frontend

Both apps are forks of the same codebase; run every check twice.

- [ ] **Session restore.** Log in, reload. DevTools: exactly one
      `GET /v1/public/login/access_token_refresh` with `X-CSRF-Token`; the app mounts logged in.
      `localStorage` keys are `earastellar_admin` / `earastellar` and contain `csrf_token` (and `locale`
      for the investor) — **no** `token`, no `token_refresh`. Clearing storage lands on `/login` without a
      refresh attempt.
- [ ] **Cookies are not script-readable.** `document.cookie` never shows `eara_refresh`; `eara_csrf` is
      absent outside `/v1/public/login` because of its `Path`.
- [ ] **CSRF on refresh and logout.** A mutation from a fresh tab after a rotation in another tab may get
      `403` and redirect to login (multi-tab caveat); signing in again is the reliable fix.
- [ ] **Sanitization and CSP.** `yarn test` covers both; for the built bundle:

```bash
cd superWebAdminStellar && yarn build && grep -o 'script-src [^;]*' dist/index.html
cd ../superWebStellar  && yarn build && grep -o 'script-src [^;]*' dist/index.html
```

Expected: `script-src 'self'` in both, no `unsafe-inline`/`unsafe-eval` in `script-src`, and no CSP
violation when a `<script>` payload is pasted into a CMS field. If `yarn build` fails with an engine
error, you are on Node 26 without the prebuilt modules; switch to Node 22.
- [ ] **Payment confirmation.** The investor payment view shows the total and uses a click-through
      confirm modal; there is **no typed confirmation** (SMQ-18, known gap). The signed values are still
      compared with the order before signing, so a substituted contract/token/amount aborts.
- [ ] **Governance review.** Open `/governor/<investId>` for a current contract: the panel shows action,
      target/destination, amount, approvals vs threshold, `execute_after`, `expires_at`, the status label
      and the digest read back from the chain. Execute is disabled before the window and after expiry.
      On an old contract it reports the ABI/digest unavailable and signs nothing.
- [ ] **Responsive basics.** At 375 px width: navigation collapses, tables scroll horizontally instead of
      overflowing, modals remain usable, no element forces page-level horizontal scroll. Repeat in both
      apps.

---

## 11. Full regression

`make verify` is the reproducible gate (there is no CI). It runs contracts, backend, lint (`--no-fix`)
and both Node suites, installing frontend dependencies first if `node_modules` is missing.

```bash
cd /home/ivan/Lunar/Eara-Stellar-Suite
make verify; echo "exit=$?"
```

Expected **exit 0** and these counts (verified on this tree):

| Suite | Command | Expected |
|---|---|---|
| Contracts | `cd stellar_contracts && cargo test` | 290 total — `compliant-id` 72, `lunarxy-token` 207, `simple-token` 11 |
| Backend | `cd apitokenStellar && uv run pytest` | 550 passed, 4 skipped (3 MySQL opt-in) |
| Admin | `cd superWebAdminStellar && yarn test` | 228 tests, 0 failed |
| Investor | `cd superWebStellar && yarn test` | 154 tests, 0 failed |
| Governance console | `cd superWebAdminStellar && yarn test:governance` | alias of the admin suite; includes the digest golden vectors and window/expiry guards |

Useful subsets while iterating:

```bash
cd apitokenStellar
uv run pytest tests/test_session_security.py tests/test_transport_hardening.py
uv run pytest tests/test_deployment.py tests/test_quotes.py tests/test_orders.py tests/test_receipts.py
uv run pytest tests/test_wallet_binding.py tests/test_kyc_documents.py tests/test_uploads.py
```

- [ ] **Production compose validates** (interpolation only; it does not build or connect):

```bash
touch "$T/vault-token"
JWT_SECRET_KEY=x MYSQL_ROOT_PASSWORD=x MYSQL_APP_PASSWORD=x MYSQL_MIGRATE_PASSWORD=x \
STELLAR_NETWORK=testnet CORS_ALLOWED_ORIGINS='["https://example.invalid"]' \
VAULT_ADDR=http://vault:8200 VAULT_API_TOKEN_FILE="$T/vault-token" \
ADMIN_USER=x ADMIN_PASSWORD=x REDIS_PASSWORD=x \
ANTIVIRUS_COMMAND='clamdscan --no-summary --infected' \
  docker compose -f docker-compose.prod.yml config --quiet && echo "prod config OK"
```

Expected: `prod config OK`. Without the antivirus and Redis values it fails by design (D-04, D-02).
A production **start** additionally needs a real external Vault, a scanner and a Redis reachable by the
API; see [`production-containers.md`](production-containers.md).

- [ ] **Optional image hygiene** (builds the dev image, no stack):

```bash
docker build -f docker/backend.Dockerfile -t eara-backend:hygiene .
docker run --rm --entrypoint sh eara-backend:hygiene -c \
  'find / -xdev \
     \( -path /etc/ssl -o -path /usr/lib/ssl -o -path "*/certifi" -o -path /var/log \) \
     -prune -o \
     \( -name ".env*" -o -name "*.log" -o -name "log.txt" -o -name "*.pem" \
        -o -name "root-token" -o -name "upload_files" -o -name "kyc" \
        -o -name "documents" \) -print'
```

Expected: no output.

The image legitimately contains the OS CA bundle (`*.pem` under `/etc/ssl`, `/usr/lib/ssl` and
`certifi`) and apt's own logs under `/var/log`; a bare `find /` reports those and fails by design. The
pruned scan still inspects `/app` and still reports a leaked `.env*`, `root-token`, an application
`*.pem`, `log.txt`, or the KYC/document upload directories.

---

## 12. Shutdown and reset

```bash
# Stop without losing anything (containers stop, volumes stay):
$DC stop

# Remove containers and networks, keep volumes (MySQL, Vault, KYC, node_modules):
$DC down
```

- [ ] **`down -v` is destructive and irreversible.** It deletes `mysql-data`, `vault-data`,
      `kyc-documents`, and both `node_modules` volumes. **The Vault volume holds the only copy of every
      per-invest signer and relayer key.** Contracts already deployed on testnet keep their
      `signer_key`, but the matching secret is gone: those contracts can never verify a mint again, and a
      pending rotation proposal becomes a rotation to a key nobody holds. Treat it as "start a new
      environment", not "clean up".

```bash
# Only when you mean to throw the environment away:
$DC down -v
```

- [ ] **Cleanup without wiping.**
      Deactivate the test investor instead of deleting rows; there is no delete-user endpoint:

```bash
auth "$T/admin.token" -o /dev/null -w 'deactivate %{http_code}\n' \
  -X PUT "$API/v1/private/users/update_is_active/$INVESTOR_ID/0"
```

      Orders, receipts and positions are append-only by design; KYC files and payment proofs have no
      delete API (retention owns them). To find what a run created:

```bash
dbq "SELECT id, email, date_created FROM users ORDER BY id DESC LIMIT 5;"
dbq "SELECT id, user_id, invest_id, status, kind FROM invest_order ORDER BY id DESC LIMIT 5;"
```

      A full reset is `down -v` (above), accepting that every previously deployed contract is orphaned.

---

## 13. Known blockers / not testable yet

1. **Signer rotation is timelocked until 2026-12-06T11:57:47Z.** Contract
   `CCV5HVIC3SVMY4777TX5YFKUJC6PAEUZNILUW4Q6Z44G35UEMPZOG4NP` has 2/2 approvals, digest
   `3833c3bf423f52281fe5d9d57d2ab284f7b86ab0cb42c998bee9cd6cdf77d4be`, `execute_after` `1796558267`
   and `expires_at` `1796903867`. It cannot be executed before the window; `execute` is rejected with
   `signer rotation timelock not elapsed` (`TimelockNotElapsed` is the Compliant-ID variant). Assert the
   window (§4.4), then execute after it opens — through the console or the prepared script, deliberately.
2. **No mint path succeeds before that rotation.** Every `user_mint` / `user_mint_with_token` verifies a
   stored `SignerKey`; the rehearsal contract's is `null`, and a contract you deploy in §4.3 also has
   none until its own 72 h rotation completes. Fiat approval is therefore expected to return `502` and
   leave the order `approved` today; crypto submissions fail on-chain. This is exactly the user-visible
   face of blocker 1, not a defect in the approval logic.
3. **Trusted-issuer governance cannot be exercised against the default registry.** `CC44C6TF…BYTAC`
   predates the issuer-proposal ABI: `set-issuer.sh status` fails with `unrecognized subcommand
   'get_issuer_proposal_hash'` and the console disables the panel. A new registry means re-issuing every
   KYC record (certificates are per-registry), so plan it as a separate change.
4. **The seeded "live" demo invest is older than the console.** `CDJVN7KL…3GJ2` has no
   `get_*_proposal_hash`, so the console refuses to review or sign. It is useful only to prove per-invest
   state and error handling.
5. **D-03 residual (manual):** CSP is `style-src-attr 'none'` and `script-src 'self'`; the markup
   style surface is gated statically by `cspStyleSurface.test.ts`. The remaining verification is a
   browser pass: no `Refused to apply inline style` while exercising modals, dropdowns, tabs, toasts
   and progress bars. See [`content-sanitization.md`](content-sanitization.md) and
   `security-traceability.md`.
6. **D-06 (residual, host-side):** log rotation and access are configured in the tree, and at-rest
   encryption is now an executable gate — `scripts/verify-log-encryption.sh` must exit `0` on the
   Docker host before a production stack starts. It cannot run meaningfully from `make verify`
   (no encrypted Docker root on dev/CI), and it proves the filesystem, not that logs are unreadable to
   a live root shell. See [`log-retention.md`](log-retention.md#5-encryption-at-rest).
7. **D-07:** the whole system has never been rehearsed end to end against a real network in one run. This
   plan is the closest local approximation; record what you actually observed.
8. **Mainnet** has no default Soroban RPC and no registry in the network table. A production mainnet
   process refuses to start without explicit `STELLAR_RPC_URL` and `COMPLIANT_ID_CONTRACT_ID`, and the
   registry itself must be deployed first. Nothing mainnet-related is testable from this stack.
9. **SMQ-18:** the payment view still uses a click-through confirmation, not a typed one. Accepted gap.

---

## 14. If it fails, look

| Symptom | First check | Document |
|---|---|---|
| Compose refuses to start: `required variable X is missing` | `grep '^X=' "$ENVF"`; required list | [`environments.md`](environments.md) §2 |
| API restarts: `Database schema is not at the expected Alembic revision` | `$DC logs api-migrate`; `python -m alembic current` vs `heads` | [`apitokenStellar/README.md`](../apitokenStellar/README.md) |
| Login `200` but the next reload logs you out | Are you on `localhost:8081` instead of `127.0.0.1:8081`? | [`session-lifecycle.md`](session-lifecycle.md) §8 |
| `403 server.CSRF token missing or invalid` on refresh | Persist the `csrf_token` from every login/refresh response; a rotation changes it | [`session-lifecycle.md`](session-lifecycle.md) §3, §7 |
| `401` right after a bind or rebind | Expected: `token_version` bumped and sessions revoked; log in again | §5.4 here; [`wallet-binding.md`](wallet-binding.md) |
| `409 server.Wallet is not compliant for this purchase` | `kyc_valid`, current `wallet_binding`, country; re-approve the new wallet | [`wallet-binding.md`](wallet-binding.md) |
| `409` on fiat approval naming an account | Treasury relayer has no spendable XLM; the response names it. Fund it with `scripts/fund-treasury.sh <invest_id>` (§6.1) | [`purchase-flow.md`](purchase-flow.md) |
| `502 server.Mint transaction failed on chain` | Compare `signer_public_key_hex` with `get_signer_key` | [`deployment-lifecycle.md`](deployment-lifecycle.md) §4 |
| `503` on a purchase or mint | Price feed, Vault, RPC or compliance registry unavailable; all fail closed | [`purchase-flow.md`](purchase-flow.md), §6.1 here |
| `409` fiat approval is already in progress | An `idempotency_key` row exists for `fiat-issue:<order>`; reconcile | [`purchase-flow.md`](purchase-flow.md) |
| Console says digest/ABI unavailable, refuses to sign | Console and contract are different versions, or the contract predates the ABI | [`governance-console.md`](governance-console.md) |
| `signer rotation timelock not elapsed`, `recovery timelock not elapsed`, `TimelockNotElapsed` | Expected before the governance window; nothing was applied | [`governance-console.md`](governance-console.md) |
| `... proposal expired` or `ProposalExpired` | Expected after the 7-day window; re-propose | [`governance-console.md`](governance-console.md) |
| `413` on upload | 10 MiB cap; declared `Content-Length` is checked before the body | [`uploads.md`](uploads.md) |
| `429` on login | 5 failures per account / 20 per IP, 15 min; use a different account | [`rate-limits.md`](rate-limits.md) |
| `yarn install`/`yarn build`: engine error | You are on Node 26 without prebuilt modules; use Node 22 | §1 here; `Makefile` |
| Deploy `503`, row `failed` with no contract | Read `deploy_failed_reason`; retry the *same* request after fixing Vault/RPC/funds | [`deployment-lifecycle.md`](deployment-lifecycle.md) §8 |
| Unsure which scenario a check belongs to | Matrix IDs and their automated counterparts | [`security-test-matrix.md`](security-test-matrix.md) |
