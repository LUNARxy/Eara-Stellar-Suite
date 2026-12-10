# Wallet binding and rebinding (support guide)

An investor's Stellar wallet is the account's financial identity: KYC is derived from it, purchases are
charged to it and signed mints are verified against it. Support staff never edit a wallet — the
investor proves control of it with a signature, and the backend records the result. This document
covers what that flow does, what it changes, and what to do when an investor reports a problem. Every
field, error and side effect below was checked against `apitokenStellar/api/v1/services/wallet_identity.py`,
`api/v1/endpoints/private/wallet.py` and `api/v1/services/compliance.py`.

## The model in one minute

| Table | Holds | Rule |
|---|---|---|
| `wallet_binding` | the account's **current** wallet | `UNIQUE(user_id)` and `UNIQUE(wallet_address)` — one active wallet per account, and a wallet active on one account only |
| `wallet_binding_history` | wallets that were replaced | append-only; never edited or deleted |
| `wallet_binding_challenge` | issued challenges | single-use (`consumed_at`), 5-minute lifetime |
| `users.wallet_address` | a copy of the current wallet | kept in step with `wallet_binding`; read by every KYC and payment decision |

An account with no row in `wallet_binding` has no wallet. There is no second binding, no pending
binding and no administrator override.

## The challenge

`POST /v1/private/wallet/binding/challenge` takes `{"wallet": "G..."}` and returns a challenge to be
signed **on the investor's own device**:

| Field | Type | Meaning |
|---|---|---|
| `domain` | string | fixed prefix `eara-stellar`, part of the signed bytes |
| `user_id` | integer | the authenticated account id the challenge is bound to |
| `wallet` | string | the `G...` account being bound |
| `nonce` | string | 64 hex characters, generated server-side, unique |
| `issued_at` | integer | Unix seconds, UTC |
| `expires_at` | integer | Unix seconds, UTC; `issued_at + 300` |
| `message` | string | the canonical text the investor signs, built from the fields above |

The canonical message is exactly:

```
eara-stellar|{user_id}|{wallet}|{nonce}|{issued_at}|{expires_at}
```

For example:

```
eara-stellar|42|GDUK...XQ2|8f14e45fceea167a5a36dedd4bea2543...|1764680400|1764680700
```

Rules that follow from the implementation:

- Two signing schemes are accepted, because wallets differ:

  | Scheme | Who produces it | Bytes actually signed | Encoding |
  |---|---|---|---|
  | **SEP-53** | Freighter and other browser wallets (`signMessage`) | `sha256("Stellar Signed Message:\n" + message)` | **base64** (88 characters with `==` padding) |
  | **Raw Ed25519** | CLI, scripts and the existing tests | `message` directly | **hex**, exactly 128 characters (64 bytes) |

- `signature` accepts either encoding. Base64 is tried first, hex is the fallback, and the decoded
  value must be exactly **64 bytes**. The encoding is independent of the scheme: a raw signature sent
  as base64, or a SEP-53 signature sent as hex, is also accepted. Upper- or lower-case hex is
  accepted; a `0x` prefix, a value that does not decode to 64 bytes, a truncated signature or
  arbitrary text is rejected with `422` (`error_code = invalid_signature`).
- `issued_at` and `expires_at` sent back to the binding endpoint must match the stored values
  **exactly**; a millisecond timestamp or a locally recomputed expiry is refused with `409`.
- `wallet`, `nonce` and `domain` must match the stored challenge and belong to the calling account,
  otherwise `409`.
- The challenge is valid for **5 minutes** (`CHALLENGE_TTL_SECONDS = 300`) and can be consumed once.
  Issuing a new challenge does not invalidate earlier unused ones, but only the first one submitted
  can win.
- Only `G...` account addresses are accepted. A contract address (`C...`) or any malformed value is
  rejected with `422` before a challenge is stored.

## Endpoints

| Method and path | Who | Purpose |
|---|---|---|
| `POST /v1/private/wallet/binding/challenge` | authenticated investor | issue a challenge for the wallet being bound |
| `POST /v1/private/wallet/binding` | authenticated investor | submit the signature; binds or rebinds |
| `PUT /v1/private/users/wallet/{user_id}` | any role | **retired** — always answers `410 Gone` and points at the binding endpoint |
| `PUT /v1/private/users/update_kyc_status/{user_id}` | administrator | administrator re-approves KYC after a rebind (`type_validate = 1`) |

Binding is self-service. An administrator cannot bind or unbind a wallet on an investor's behalf: the
challenge endpoint requires the investor's own session and only issues challenges for that account.
The old direct wallet update was removed on purpose, so a support ticket asking to "change the wallet
in the panel" has no panel action behind it.

The binding request body is `wallet`, `nonce`, `issued_at`, `expires_at`, `signature`, and the success
response is:

```json
{"wallet": "G...", "rebound": true, "kyc_valid": 0, "token_version": 4}
```

`rebound` is `true` only when an existing, different wallet was replaced. It is `false` for a first
binding and for the same-wallet no-op described below.

## Binding versus rebinding

1. The investor authenticates and requests a challenge for the new wallet.
2. Their wallet signs `message` locally (Freighter, Lobstr, Ledger, the CLI — support does not choose
   the tool). Freighter wraps the message with the SEP-53 prefix; the backend accepts both that and
   the raw Ed25519 signature.
3. They submit the signature. The backend verifies it, then commits the binding in one transaction.
4. First binding: a `wallet_binding` row is created and `users.wallet_address` is filled in. The
   account still loses any prior KYC flag, its `token_version` is bumped and its sessions are revoked
   — a first bind is treated exactly like a rebind except that there is no previous wallet to record.
5. Rebinding: the previous row is copied to history and the current row is updated.

### What a bind or rebind changes

| Effect | First bind | Rebind |
|---|---|---|
| History | nothing to record | a `wallet_binding_history` row with the **old** wallet, `reason = 'wallet_rebind'`, `acting_user_id` = the investor, `bound_at` (when it was bound) and `revoked_at` (now) |
| Current wallet | `wallet_binding.wallet_address` and `users.wallet_address` are set | both are replaced |
| KYC | `users.kyc_valid` is set to **`0`** | `users.kyc_valid` is set to **`0`** |
| Token version | `users.token_version` is incremented by one | `users.token_version` is incremented by one |
| Sessions | every `user_session` row for the account with `is_revoked = false` is marked `is_revoked = true`, `revoked_reason = 'wallet_rebind'` | same |
| Network | the row records the backend's configured Stellar network; the address itself is valid on any Stellar network | same |

Two consequences worth knowing: the response reports `rebound` only for the replace case, so a first
bind returns `rebound: false` even though a binding was created; and because KYC is cleared
unconditionally, an account that was approved *before* it had a wallet keeps `kyc_valid = 0` after its
first bind and needs a fresh approval for that wallet.

The same-wallet case is deliberately inert: submitting a valid challenge for the wallet already bound
consumes the challenge, returns `rebound: false`, and does **not** reset KYC, does **not** bump
`token_version` and does **not** revoke sessions. A worried investor re-binding their own wallet is
harmless.

### Auditing a rebind

No endpoint exposes the history; read it from the database, newest first:

```sql
SELECT h.wallet_address AS old_wallet, h.bound_at, h.revoked_at, h.reason, h.acting_user_id
FROM wallet_binding_history h
WHERE h.user_id = ?
ORDER BY h.revoked_at DESC;

SELECT b.wallet_address AS current_wallet, b.bound_at, b.network
FROM wallet_binding b
WHERE b.user_id = ?;
```

Challenges are not a public history either, but they answer "did the investor even try?":

```sql
SELECT wallet, issued_at, expires_at, consumed_at
FROM wallet_binding_challenge
WHERE user_id = ?
ORDER BY issued_at DESC
LIMIT 10;
```

## KYC after a bind or rebind

Binding or rebinding **resets KYC** and that is the intended consequence, not a bug:

- `kyc_valid` becomes `0`, which the administrator panel counts as *not started*
  (`num_users_kyc_without_start`), so the account drops out of the valid total.
- The previous wallet's compliance record is not inherited, not copied and not deleted. It still
  exists in the on-chain Compliant-ID registry — the registry is global and append-only from the
  backend's point of view — but every decision evaluates `users.wallet_address`, so the old record
  grants nothing to the account any more.
- A purchase attempted before re-approval fails with **`403`** (`server.Wallet is not compliant for
  this purchase`), and the failed check rewrites `kyc_valid` from `0` to **`3`** (invalid). Seeing `3`
  after a rebind is expected; it is recomputed from the registry on every attempt.
- Re-approval is the administrator action `PUT /v1/private/users/update_kyc_status/{user_id}` with
  `type_validate = 1`. That call writes a **new compliance record for the new wallet** with
  `set_compliance`, signed by the platform compliance issuer from Vault. It fails whole — the DB flag
  is not flipped — if the registry write fails.
- Re-approval requires, in this order: a bound wallet (`409` `server.User has no bound wallet`), a
  known country on the physical or legal person record (`409` `server.KYC country is required before
  approval`), and a working registry and Vault (`503`). Fill in the country **before** approving.
- KYC approval never makes the investor's wallet a trusted issuer; issuer authority and KYC state are
  separate. A support request to "add the wallet as issuer" is not a real workflow.

## Errors, what they mean and what to do

| Status | Detail (as returned) | Cause | Support action |
|---|---|---|---|
| `422` | `server.Invalid signature` (`error_code = invalid_signature`) | the signature came from a different key, the signed bytes were altered, the wallet hashed the message differently (neither raw Ed25519 nor SEP-53), or the value is not a valid 64-byte base64/hex signature | have them re-request a challenge and sign the exact `message` returned, in the same wallet app. A failed attempt does not burn the challenge, so retrying is safe |
| `404` | `server.Challenge not found` | unknown or mistyped nonce | request a new challenge; the nonce is 64 hex characters and must be copied whole |
| `409` | `server.Challenge does not match this binding` | `user_id`, `wallet`, `domain`, `issued_at` or `expires_at` differ from the stored challenge | the client is rebuilding the message instead of signing the one returned; check the timestamp units (Unix **seconds**) |
| `409` | `server.Challenge has expired` | more than 5 minutes since issue | request a new challenge; the clock to beat is 300 seconds |
| `409` | `server.Challenge was already used`, or `server.Challenge was already used or has expired` | replay of a consumed challenge, or two submissions racing on the same nonce | request a new challenge, submit once |
| `409` | `server.Wallet is already bound to another account` | the wallet is the active wallet of a different account — checked both when the challenge is issued and again at submit | the wallet must be released by **its current account** rebinding to another wallet with a signed challenge. Support cannot unbind it, and deactivating an account does not release it |
| `503` | `server.Stellar network is not configured` | backend network passphrase is unrecognised | platform incident, not an investor error; escalate |
| `422` | `server.Invalid wallet address` | malformed `G...` address (a `C...` contract address is not a wallet here) | copy the full `G...` address from the wallet; the challenge is issued for that exact value |
| `410` | `server.Wallet changes require a signed challenge...` | a client still calling the retired `PUT /users/wallet/{user_id}` | the client version is outdated; the binding endpoints replace it |

The binding endpoints never answer `401` for a bad signature. `401` is reserved for a missing,
expired or revoked **access token**; the frontends treat it as "refresh the session or log out".
A rejected signature is a `422` with `error_code = invalid_signature`, so the app must show the
retry message instead of forcing a re-login.

A `503` from KYC re-approval (`server.Stellar CompliantId contract is not configured`,
`server.Vault is unreachable`, `server.Compliance registry write failed`) is an operational problem:
the approval did not happen and the account stays not-valid until the platform is healthy and the
operator retries.

## Sessions and sign-in after a binding

A successful bind or rebind marks active sessions revoked and increments `token_version`, so support
should tell the investor to **log out and sign in again** and treat any still-open tab as stale. Be
aware of one current limitation: per-request validation of `token_version` is task 8.3 of the
`security-hardening` change and is not in place yet, so an access token minted before the change keeps
authenticating ordinary reads until it expires (60 minutes). Never diagnose a rebind by "the user is
still logged in on the phone"; revoke-by-rebind is recorded, and enforcement lands with that task.

## Support runbook

| Report | Answer |
|---|---|
| "I changed phone / lost the app but still have the key" | normal rebinding: sign a fresh challenge with the same wallet. Same wallet means no KYC reset |
| "I lost the old wallet and want to move to a new one" | possible only if they can sign a challenge with the **old** wallet — the account's KYC and history are tied to proven control. If they cannot, there is no recovery path in the product; escalate, do not edit the database |
| "It says my wallet is bound to another account" | that wallet is proven property of another account. Do not touch rows; ask the owner of the other account to rebind away from it |
| "My KYC disappeared after I changed wallets" | expected: `kyc_valid` reset to `0`. Administrator re-approves with `update_kyc_status` `type_validate = 1` once the country is on file |
| "I bought before with the old wallet" | past orders keep their `wallet_address` snapshot; only future orders use the new wallet |
| "The binding page is broken / returns 503" | check backend network configuration first; that is the only `503` the binding endpoints themselves raise |
| "Can you set the wallet for me?" | no. Binding is signature-only; a wallet can only be bound from its own key. Never accept a screenshot, a pasted private key or a seed phrase as proof |

### What support must never do

- Never ask for a secret key, seed phrase or `S...` key. The challenge needs a signature; the key never
  leaves the investor's device.
- Never write `users.wallet_address`, `wallet_binding` or `wallet_binding_history` by hand. A manual
  edit skips the signature proof, breaks the "one active wallet" invariant or the append-only history,
  and can attach an unverified wallet to an account that still looks KYC-valid.
- Never approve KYC before the new wallet is actually bound. Approval writes a compliance record for
  `users.wallet_address`; with no wallet it fails with `409`, and approving the wrong wallet certifies
  the wrong account.
- Never tell an investor that the old wallet's compliance still covers them.

## Limits

- No endpoint lists bindings or their history; both are read from the database.
- No administrator action binds, releases or transfers a binding.
- No cooldown between rebinds: the constraint is proof of control, not time. The history is the audit
  trail if several rebinds happen in a short window.
- A rebind does not migrate balances, positions, orders or receipts; wallet changes affect future
  activity only.
