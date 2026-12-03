# simple-token — test-only fixture

This contract is **not a product token**. It exists to exercise a minimal
mint/transfer/allowance flow in tests and in local experiments on testnet. It is
deliberately excluded from the production deployment allowlist
(`stellar_contracts/scripts/production-contracts.txt`) and `scripts/mint.sh`
refuses to run against mainnet.

Nothing in the product (backend, investor app, admin console) may reference it.
The production token is `contracts/lunarxy-token`.

## What it does

- Fixed 7 decimals, `name` / `symbol` / `total_supply` views.
- A single administrator set at construction, with an unrestricted `mint`.
- `transfer`, `approve`, `allowance` (temporary storage with an expiration
  ledger) and `transfer_from`.
- No upgrade entry point, no governance, no events.

## Why it cannot be product use as-is

| Requirement | Current state |
|---|---|
| M-of-N governance | One `Admin` in instance storage. `mint` only checks that caller equals it. A single key can inflate supply. |
| Supply cap | `mint` adds to `total_supply` with no maximum. |
| SEP-41 events | None. No `transfer`, `mint`, `burn` or `approve` events, so indexers and wallets cannot track balances. |
| Pause / freeze | None. There is no way to stop value movement during an incident. |
| Compliance | None. It does not know the Compliant-ID registry and cannot fail closed. |

## Conditions before any product use

All of the following would have to land first, and the result would be a
different contract, not a configuration change:

1. **M-of-N governance.** 3–10 administrators, a threshold, and `propose_*` /
   `approve_*` / `execute_*` paths bound to a reviewed digest, as in
   `lunarxy-token`. No single administrator may mint or change configuration.
2. **Supply cap.** A `MAX_SUPPLY` enforced on every issuance path, with the cap
   checked before storage writes and covered by a boundary test.
3. **SEP-41 events.** Typed events for `mint`, `burn`, `transfer`, `approve` and
   `transfer_from`, with the standard topic layout so Stellar tooling and
   indexers see the movements.
4. **Pause.** A global pause that stops every value-moving entry point while
   keeping governance available, plus an M-of-N path to resume.
5. **Compliance.** Store the Compliant-ID registry address (with an M-of-N
   proposal to change it), validate sender and recipient on transfers and the
   recipient on every mint, and fail closed if the registry is paused or
   unreachable.

Until then, treat every balance and every signature from this contract as test
data.

## Tests

```bash
cd stellar_contracts
cargo test -p simple-token
```

`test_not_listed_as_a_production_contract` reads
`scripts/production-contracts.txt` and fails if this package is ever added to
it, so the exclusion cannot drift silently.
