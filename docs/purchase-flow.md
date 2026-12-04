# Hybrid purchase flow

Two purchase models share one `invest_order` table and one receipt verifier: **fiat custodial** and
**crypto self-service**. This document describes their states, the endpoints that drive them, and how
custodial reconciliation works. Every path, field and status below was checked against the code in
`apitokenStellar/`; the migration workflow lives in `apitokenStellar/README.md` and is not repeated here.

| Model | Who pays | Who submits the mint | Contract entry point | Custodial position |
|---|---|---|---|---|
| Fiat | Off-chain payment (transfer/card), proven by an uploaded receipt | The investment relayer (backend) | `user_mint` (tag 1) | Yes, `custodial_position` |
| Crypto | The investor's bound Stellar wallet | The investor's wallet | `user_mint_with_token` (tag 2) | No |

Neither model uses the administrator-only `mint`. Token issuance is always authorized by an Ed25519
signature over the v2 preimage (`blockchain/stellar/mint_preimage.py`, mirrored in
`stellar_contracts/contracts/lunarxy-token/src/preimage.rs`), where the function tag is part of the
signed bytes — a tag-1 signature cannot be replayed as a tag-2 payment authorization.

## Fiat custodial

### States

```
pending_payment --proof upload + admin approve--> approved --signed user_mint--> confirmed
       |                                              |
       +--admin reject--> rejected                    +--mint fails--> approved (retryable)
```

- `pending_payment` — created by `POST /buy_tokens`. The order snapshots `amount`, `unit_price`,
  `total_payment` (= `amount × unit_price`, exact integers), `payment_token`, `treasury_address`,
  `network`, `wallet_address`, `phase` and `country`, so approval never re-reads a moving price.
- `approved` — set by a conditional `pending_payment -> approved` update that requires a stored proof
  file. An order without a proof cannot reach this state, and two concurrent approvals cannot both win.
- `confirmed` — set in the same transaction that records the `payment_receipt` and the
  `custodial_position` after the mint transaction succeeds.
- `rejected` — terminal administrator branch; allowed from `pending_payment` or `approved`. A
  confirmed order cannot be rejected (`409`).
- `failed` — reserved for a crypto order whose hashed transaction failed on-chain (a receipt mismatch
  only fails the receipt and leaves the order `submitted`). A fiat order never reaches it: a failed
  mint submission returns `503` and a definitive on-chain failure returns `502`, both leaving the order
  in `approved` so it can be retried.

### Sequence

1. **Create the order** — `POST /v1/private/marketplace/buy_tokens` (form: `invest_id`, `num_tokens`,
   `type_buy`, `signature_documents_id`). The response returns `order_id`, `status`
   (`pending_payment`), `amount`, `unit_price`, `total_payment`, `payment_token`, `treasury`,
   `network`, `phase` and `payment_method`. The order is only created when the invest is deployed,
   not paused, not completed, the user has a bound wallet, the ticket size and remaining quota are
   valid, and the invest has a configured payment token; each failure is a `400`/`404`/`409`.
2. **Upload the proof** — `POST /v1/private/marketplace/buy_tokens/{order_id}/proof` (multipart field
   `file`). Owner only, fiat orders only, `pending_payment` only, 10 MiB maximum; the validated file
   is enveloped under `private/documents/payment_proof/{user}/` (AES-256-GCM, Vault Transit-wrapped
   data key, order id authenticated in the AAD) and the plaintext work file is shredded. The row keeps
   the storage key, `proof_storage_kind='encrypted'` and `proof_sha256`.
3. **Approve** — `POST /v1/private/marketplace/buy_tokens/{order_id}/approve` (administrator). This
   claims the proof, signs the tag-1 `user_mint` quote with the investment's relayer as caller
   (`user_mint` credits its caller, so the tokens land in the relayer account, which *is* the invest
   treasury), submits it, and writes three records: `payment_receipt` (`status = paid`),
   `custodial_position` (`status = held`, `available_amount = amount`, `delivered_amount = 0`) and the
   `confirmed` order status. The response is `order_id`, `status`, `amount`, `total_payment`,
   `network`, `custodial_position_id`, `tx_hash`.
   - Before anything is signed, issuance is serialized per order by an `idempotency_key` row
     (`fiat-issue:{order_id}`); a second approval returns `409`.
   - The relayer account must hold spendable XLM; an unfunded treasury is a `409` that names the
     account, never a silent failure.
   - A previously confirmed order returns its recorded result instead of minting again.
4. **Reject (optional)** — `POST /v1/private/marketplace/buy_tokens/{order_id}/reject` (administrator,
   form field `reason`, max 500 characters). Moves the order to `rejected`.

Fiat approval is a synchronous administrator action, so there is no background step to poll: the
resulting state is read back with `GET /v1/private/marketplace/buy_tokens/{order_id}`.

### Custodial entitlement

`custodial_position` is the ledger record of what the platform holds for the investor. The database is
the source of truth for entitlement; the chain is the source of truth for custody. Delivering tokens
to an investor is a separate LunarXY `transfer` from the investment treasury to the wallet the
investor has bound **at delivery time**, and it moves value between the two ledger columns:
`available_amount` falls and `delivered_amount` rises, never past `amount`.

#### Delivery endpoint

`POST /v1/private/marketplace/custodial_positions/{position_id}/deliver` (administrator, invest
scope; **required** `Idempotency-Key` header, body `{"amount": <integer tokens>}`).

The `Idempotency-Key` is a required, client-chosen request id. It is not derived from
`position_id + amount`: that pair is not a request identity, so two legitimate partial deliveries of
the same amount would collide and the second would replay the first response without transferring
anything. A request without the header is a `400`. The key is retained for 24 h and purged by
`uv run python -m process.purge_idempotency` (see §Recovery).

1. **Preconditions** — the position must belong to a `confirmed` order with a `paid` receipt, and
   `position.amount`, `user_id` and `invest_id` must match that order. The investor must have an
   active `wallet_binding` that still equals the account's current wallet. `available_amount` must be
   positive and `0 < amount <= available_amount`; each failure is a `409` (a non-positive amount is a
   `422`, a missing idempotency key a `400`).
2. **Single flight** — a conditional `held -> delivering` UPDATE is committed before any external
   call. A second operator gets `409 server.Delivery is already in progress for this position`, so
   the same entitlement cannot be signed twice.
3. **Binding re-check** — the active `wallet_binding` and `users.wallet_address` are re-read under a
   row lock immediately before signing. A rebind that landed between validation and this point is a
   `409` (`server.Wallet binding changed during delivery; nothing was signed`) and the position
   returns to `held`; no transaction is built. The lock is released before the network call so a slow
   chain cannot stall the database.
4. **Compliance** — the recipient wallet is checked against the on-chain Compliant-ID registry before
   signing, with the order's `country` as the expected record country. A non-compliant wallet, or one
   approved for a different country, is `403`; an unreachable registry is `503` and the position
   returns to `held`.
5. **Transfer** — the backend signs `transfer(from=treasury, to=investor_wallet, amount)` with the
   investment relayer key from Vault (`eara/invests/{id}/relayer`) and waits for on-chain `SUCCESS`.
   No administrator `mint` is involved. The treasury is the address derived from that key, the same
   account `user_mint` credits.
6. **Settlement** — only after `SUCCESS` does a `SELECT … FOR UPDATE` on the position compute the new
   amounts and set the status explicitly, in the same transaction as the `custodial_delivery` row.
   `available_amount` falls, `delivered_amount` rises, and the position ends `delivered` when the
   remainder is exactly zero, otherwise `held`. The calculation is not a single UPDATE with a `CASE`:
   MySQL applies `SET` left to right, so the `CASE` would read the already-decremented
   `available_amount` and leave a complete delivery `held`. The transaction hash is UNIQUE per
   network, so one on-chain transfer is recorded once; any other integrity failure on that write is a
   `500`, never the "already recorded" `409`.
7. **Failure** — a definitive on-chain failure returns `502`, returns the position to `held` and
   leaves the ledger untouched. An unknown submission outcome returns `503` and deliberately leaves
   the position `delivering`: a retry could transfer twice, so an operator must reconcile before
   resetting it (see §Recovery). A client retry with the same idempotency key returns the recorded
   response instead of transferring again.

Response: `position_id`, `order_id`, `invest_id`, `user_id`, `wallet`, `treasury`, `network`, `amount`,
`available_amount`, `delivered_amount`, `status`, `tx_hash`.

## Crypto self-service

### States

```
created --signed tag-2 quote--> submitted --verified invocation, on-chain SUCCESS--> confirmed
                                        |
                                        +--verified invocation, on-chain FAILED--> failed
                                        +--receipt mismatch--> submitted, receipt failed
```

`created`, `submitted`, `confirmed` and `failed` are the only states a crypto order visits. It never
enters `pending_payment`, never accepts a proof, and never creates a `custodial_position`: the mint
credits `caller`, and the caller is the investor's own wallet.

### Sequence

1. **Request the authorization** —
   `GET /v1/private/tokens/mint_signature_token_stellar/{invest_id}?address=<wallet>&amount=<tokens>`
   (investor or administrator). `address` must equal the caller's bound wallet (`406` otherwise).
2. The endpoint creates a `crypto` order (persisting the same price/treasury/network snapshot as the
   fiat path), creates a persisted `mint_quote` (default TTL 300 s, single use, `consumed_at` set in
   the same transaction that signs), moves the order to `submitted`, and returns the quote id, nonce,
   `expires_at`, `signature`, `signer_public_key`, `payment_token`, `treasury`, `contract`, `caller`,
   `network`, `network_id`, `function` and the amounts (`amount`, `total_payment`/`payment_amount`).
   Compliance for the current wallet and country is checked before signing: a non-compliant wallet is
   `403` and an unreachable registry or unreadable nonce is `503`.
3. **Bind the quote, then submit from the wallet** — before anything is signed, the investor app re-reads
   `GET /buy_tokens/{order_id}` and compares the signed `contract`, `caller`, `amount`, `total_payment`,
   `treasury`, `payment_token`, `network` and expiry with that order and with the purchase it displayed
   (`superWebStellar/src/services/stellar/purchaseAuthorization.ts`); a mismatch aborts the flow. The
   wallet then submits `user_mint_with_token(caller, amount, payment_token, treasury, total_payment,
   quote_id, nonce, expires_at, signature)` itself. The contract pays from the caller to the treasury
   named in the signed bytes and credits the caller.
4. **Confirm** — `POST /v1/private/marketplace/buy_tokens/{order_id}/confirm` with `{"tx_hash": "..."}`.
   Only the order owner may call it, only for a `crypto` order, and only while the order is
   `submitted`: a fiat order, a `created` order without a mint authorization and a `failed` order are
   all `409`. The hash format is validated synchronously (`422` for a malformed value, nothing
   enqueued); the response is `202` with `order_id`, `status`, `receipt_status` and `tx_hash`, and
   confirmation runs in the background.
5. **Poll** — `GET /v1/private/marketplace/buy_tokens/{order_id}` until `status` is `confirmed` or
   `failed`. Polling only reads state; each poll creates no additional work.

Confirmation fetches the transaction with a 5 s per-attempt timeout, parses the invocation and compares
it field by field with the stored order: `network`, `contract`, `function`, `caller`, `amount`,
`total_payment`, `quote_id` (must be a consumed quote of this order) and, for crypto, the resolved
`payment_token` (SAC address derived from the network passphrase, so `native` and any other marker are
resolved before comparison) and `treasury`. A mismatch marks the receipt `failed` with a
`receipt mismatch: <field>` reason and leaves no credit. A successful, matching invocation is credited
exactly once: the receipt moves `processing -> paid` by conditional update, the token row is inserted,
and the order becomes `confirmed`.

### Quote lifecycle

A quote is `mint_quote`-backed, single use and expiring (300 s default, 3600 s maximum). It is consumed
in the same transaction that signs, so a replayed quote id cannot authorize a second mint, and a quote
that was never consumed cannot appear in a valid on-chain invocation.

## Endpoint reference

All paths are under the API base URL; all require a bearer access token. Roles are the platform roles
`ROLE_USER` and `ROLE_ADMIN`; role checks are exact, so an administrator cannot call the investor-only
routes.

| Method | Path | Role | Purpose |
|---|---|---|---|
| `POST` | `/v1/private/marketplace/buy_tokens` | user, admin | Create a fiat order in `pending_payment` |
| `GET` | `/v1/private/marketplace/buy_tokens/{order_id}` | user, admin | Read the order, proof flag, receipt status and `credited`; foreign orders are `404` for investors |
| `POST` | `/v1/private/marketplace/buy_tokens/{order_id}/proof` | user | Attach the fiat payment proof (multipart `file`) |
| `GET` | `/v1/private/marketplace/buy_tokens/{order_id}/proof` | user (owner), admin (invest scope) | Download the stored proof; audited as `payment_proof_access` |
| `POST` | `/v1/private/marketplace/buy_tokens/{order_id}/approve` | admin | Verify the proof, mint, record the position, confirm |
| `POST` | `/v1/private/marketplace/buy_tokens/{order_id}/reject` | admin | Reject a `pending_payment`/`approved` order |
| `POST` | `/v1/private/marketplace/custodial_positions/{position_id}/deliver` | admin (invest scope) | Transfer `amount` tokens from the invest treasury to the investor's current wallet and move the ledger; idempotent per key and per tx hash |
| `POST` | `/v1/private/marketplace/buy_tokens/{order_id}/confirm` | user | Submit a crypto tx hash, `202` + background confirmation |
| `POST` | `/v1/private/marketplace/buy_tokens/reconcile` | admin | Re-run confirmation for a hash already recorded by the backend (`{"tx_hash": "..."}`); `404` when no receipt exists |
| `GET` | `/v1/private/tokens/mint_signature_token_stellar/{invest_id}` | user, admin | Create a crypto order and return the signed tag-2 authorization |

Statuses that callers must handle: `400` invalid ticket/amount, `403` non-compliant wallet, `404`
unknown or foreign order (foreign orders are reported as not found, never as forbidden), `406` wallet
mismatch, `409` invalid state or a blocked investment/treasury/reconciliation/delivery, `413` oversized
proof, `422` malformed hash, missing file or non-positive delivery amount, `502` on-chain mint or
delivery failure, `503` network, price, Vault or compliance-registry unavailability.

### `check_transaction` is gone

`GET /v1/private/tokens/check_transaction/{invest_id}/{tx_hash}/{signature_documents_id}` still exists
as a route but always answers **`410 Gone`** (`server.Unverified transaction credit is disabled`). It
credited whatever amount an event carried, without binding the transaction to an order.

**Breaking change for both frontends:** replace every `check_transaction` call with
`POST /buy_tokens/{order_id}/confirm` followed by polling `GET /buy_tokens/{order_id}`. The order id
now comes from the mint authorization response (`order_id` in
`mint_signature_token_stellar`), not from a separate lookup, and the poll response carries
`receipt_status`, `tx_hash` and `credited` instead of an inferred balance change. The investor app
implements this in `superWebStellar/src/views/dashboard/PaymentView.vue` and
`superWebStellar/src/services/purchaseConfirmation.ts`: it waits for on-chain `SUCCESS`, posts the
hash, and only reports “confirmed” once the polled order carries `credited: true`.

## Custodial reconciliation

### Command and exit codes

The repository has **no scheduler**. Reconciliation is a command, run from `apitokenStellar/`:

```bash
cd apitokenStellar
uv run python -m process.reconcile_custody
```

| Exit code | Meaning |
|---|---|
| `0` | Every reconciled investment is `ok`, or there were no custodial positions to reconcile |
| `2` | At least one investment is `over_allocated`, `inconsistent` or `unavailable` |
| `1` | The run itself failed and no report was committed |

Output is one line per investment plus `reports stored in table: reconciliation_report`.

### What it compares

For every investment that has at least one `custodial_position`, `reconcile_all` sums
`max(available_amount, 0)` and compares it with the treasury's on-chain token balance, read strictly
(`get_token_balance_strict`) from the address derived from the investment's relayer key in Vault. It
also counts orphaned positions — those without a `paid` receipt or without a `confirmed` order.

| Status | Condition |
|---|---|
| `ok` | `available_total <= treasury_balance`, no orphaned positions |
| `over_allocated` | `available_total > treasury_balance` |
| `inconsistent` | Balances agree, but a position lacks its paid receipt or confirmed order |
| `unavailable` | Treasury address, contract or network not configured, or the balance could not be read |

An investment with no custodial positions is not reconciled at all, so it produces no report.

### Report location

Results are appended to the **`reconciliation_report`** table (`api/v1/models/models_security.py`), one
row per investment per run: `invest_id`, `network`, `contract_address`, `treasury_address`,
`available_total`, `treasury_balance`, `orphaned_positions`, `status`, `details` (JSON: position count,
difference, reason) and `checked_at`. Rows are append-only so the history is auditable; the newest row
per `invest_id` (ordered by `checked_at`, then `id`) is the one that decides the gate. No HTTP endpoint
exposes the report — read it from the database.

### The gate

`assert_invest_can_hold` runs inside fiat issuance before any signing or submission. If the latest
report for the investment is anything other than `ok`, approval fails with **`409`**
(`server.Custodial reconciliation is <status>; new positions are blocked`). The block clears only when
a later run records `ok`. No report at all does not block: reconciliation has simply not run yet.

### Runbook

1. Run the command before enabling fiat issuance for an investment, and after any change to a treasury
   account, contract or relayer key.
2. Run it on a fixed operational cadence while fiat issuance is live — a `cron` entry or platform job
   on the API host is enough; nothing in this repository schedules it.
3. Treat exit code `2` as an incident: `over_allocated` means the ledger promises more than the
   treasury holds, `inconsistent` means a position has no audit chain behind it, `unavailable` means
   custody could not be verified at all. New fiat positions are already blocked, so investigate before
   rerunning.
4. Preserve the rows; they are the audit trail the reconciliation report references. Database backups
   cover them along with the rest of the ledger.
5. Re-run after remediation. Only a new `ok` row reopens issuance.

### Delivery recovery (manual)

A delivery whose submission outcome never resolved stays `delivering` on purpose: retrying could move
tokens twice if the first transaction actually landed, so the code will not guess. There is no
automatic exit from that state (see "Not implemented yet"); the operator resolves it by hand.

1. Find the position and the intent:

   ```sql
   SELECT id, order_id, status, available_amount, delivered_amount
     FROM custodial_position WHERE status = 'delivering';
   ```

2. Check the treasury's on-chain history for a `transfer` from the investment relayer to the investor's
   wallet of exactly `available_amount` (the amount that was claimed). The relayer address is
   `get_invest_relayer_address(invest_id)` from Vault; the destination is
   `custodial_position.user_id -> users.wallet_address` at the time of the attempt, which a rebind may
   already have changed. `GET /v1/private/marketplace/promoter_contribution/list/{invest_id}` reports
   `treasury_spendable_xlm`/`treasury_is_funded` but not the transfer, so use a Horizon/Soroban explorer
   for this step.

3. If a matching transfer exists, record it as the delivery so the ledger matches the chain: the
   `custodial_delivery` row and the `available_amount`/`delivered_amount` move are normally written by
   `_apply_delivery`, so the safe manual path is a transaction that inserts the `custodial_delivery` row
   with that `tx_hash` and applies the same arithmetic; the `UNIQUE(network, tx_hash)` index refuses a
   second recording of the same transfer.
4. If no transfer exists, nothing was sent. Only then reset the position with
   `UPDATE custodial_position SET status = 'held' WHERE id = ? AND status = 'delivering';` after
   re-running `process.reconcile_custody` and confirming the investor's binding is still the intended
   wallet.
5. Run `process.reconcile_custody` again afterwards; the report is the evidence that the ledger and the
   treasury agree.

An operator action here is a value movement decision, not a routine retry: review it before it is run.

### Idempotency key hygiene

Every financial command keeps its `idempotency_key` row for 24 h, then it is dead weight. A daily job
keeps the table bounded:

```bash
cd apitokenStellar
uv run python -m process.purge_idempotency --dry-run   # count only
uv run python -m process.purge_idempotency             # delete expired rows
```

## Not implemented yet

- No scheduler, no reconciliation API, and no automatic remediation of an over-allocation.
- A delivery whose submission outcome is unknown stays `delivering`; there is no automated way to
  resolve it — an operator must reconcile it against the chain before resetting the position (the
  manual procedure is in §Delivery recovery).
- `POST /buy_tokens` accepts `type_buy` and echoes it as `payment_method`, but the payment method is not
  persisted on the order: `invest_order` has no such column.
- The investor payment view uses a click-through confirm modal, not a typed confirmation of the amount
  and total (SMQ-18). The signed values are still checked against the order before signing, so this is an
  informed-consent gap rather than a substitution path.
