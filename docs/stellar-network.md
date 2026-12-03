# Stellar network selection

`STELLAR_NETWORK` is the only network input the backend accepts. Horizon, the Soroban RPC endpoint,
the network passphrase, the native XLM Stellar Asset Contract (SAC) and the global Compliant-ID
registry are all derived from it, so the endpoints, the passphrase and the derived asset contract
cannot disagree about which chain they are on.

The implementation is `apitokenStellar/config.py`:

- `STELLAR_NETWORKS` — the per-network table.
- `DEFAULT_STELLAR_NETWORK` — the development default (`testnet`).
- `Settings.resolve_stellar_network()` — the model validator that resolves the row, validates any
  legacy override and derives the SAC.
- `_native_sac_contract_id(passphrase)` — the SAC derivation.

`blockchain/stellar/network.py` reports the same selection to the signing code
(`current_network_name()`, `current_network_id()`) and refuses an unrecognised network.

## 1. The table

| `STELLAR_NETWORK` | Horizon | Soroban RPC | Passphrase | Compliant-ID registry |
|---|---|---|---|---|
| `testnet` | `https://horizon-testnet.stellar.org` | `https://soroban-testnet.stellar.org` | `Test SDF Network ; September 2015` | `CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC` |
| `mainnet` | `https://horizon.stellar.org` | `https://mainnet.sorobanrpc.com` | `Public Global Stellar Network ; September 2015` | **none** (`None` in the table) |
| `futurenet` | `https://horizon-futurenet.stellar.org` | `https://rpc-futurenet.stellar.org` | `Test SDF Future Network ; October 2022` | **none** (`None` in the table) |

A network with no registry is not an error at startup: the selector resolves
`COMPLIANT_ID_CONTRACT_ID` to the empty string, and the operation that needs the registry fails
closed instead of writing to another chain's registry. `testnet` is the only row with a registry
address in the table today.

## 2. What is derived

| Value | Source | Exposed as |
|---|---|---|
| Horizon URL | `row["horizon_url"]` | `STELLAR_HORIZON_URL` |
| Soroban RPC URL | `row["rpc_url"]` | `STELLAR_RPC_URL` |
| Passphrase | `row["network_passphrase"]` | `STELLAR_NETWORK_PASSPHRASE` |
| Compliant-ID registry | `row["compliant_id_contract_id"]` | `COMPLIANT_ID_CONTRACT_ID` |
| Native XLM SAC | `Asset.native().contract_id(passphrase)` from `stellar_sdk` | `STELLAR_NATIVE_SAC_CONTRACT_ID` |
| Effective network name | the normalised selector | `STELLAR_NETWORK` |

The SAC has no configured address: `native` in the database is only a marker, and the contract
address is computed from the passphrase by `_native_sac_contract_id()` at startup. That is why
`resolve_payment_token_address()` must never hardcode a SAC id — it differs per network and comes
from the selector.

The passphrase and the network id (`sha256` of the passphrase, via
`blockchain/stellar/mint_preimage.network_id_from_passphrase`) also feed the signed mint preimage and
the deterministic contract-id derivation, so changing the selector changes what a signature means.

## 3. Legacy overrides are validated, never used

Four settings predate the selector and are still *accepted* so an older `.env` does not break:

| Setting | Accepted only when it equals |
|---|---|
| `STELLAR_HORIZON_URL` | the selected row's `horizon_url` |
| `STELLAR_RPC_URL` | the selected row's `rpc_url` |
| `STELLAR_NETWORK_PASSPHRASE` | the selected row's `network_passphrase` |
| `COMPLIANT_ID_CONTRACT_ID` | the selected row's `compliant_id_contract_id` |

Rules enforced by `resolve_stellar_network()`:

- An empty value or an unset value counts as absent (`None` or `""` is skipped).
- A value that differs from the selected row fails startup with
  `… conflicts with STELLAR_NETWORK=<name>; derive it from the selector instead of setting it`,
  naming the field (`STELLAR_HORIZON_URL`, `STELLAR_RPC_URL`, `STELLAR_NETWORK_PASSPHRASE` or
  `COMPLIANT_ID_CONTRACT_ID`).
- The effective value is always the table row, never the override. Overrides exist for
  compatibility, not as a second source of truth.

`STELLAR_NATIVE_SAC_CONTRACT_ID` is derived at startup and must never be set in the environment.

## 4. Startup rules

| Situation | Behaviour |
|---|---|
| `STELLAR_NETWORK` unset, `ENVIRONMENT` is `development` or `test` | Falls back to `DEFAULT_STELLAR_NETWORK` (`testnet`). A checkout starts with no extra setup. |
| `STELLAR_NETWORK` unset, `ENVIRONMENT=production` | Fails at import: `STELLAR_NETWORK must be set explicitly in production`. |
| `STELLAR_NETWORK` set to an unknown value | Fails at import: `STELLAR_NETWORK must be one of futurenet, mainnet, testnet`. |
| Selector and a legacy override disagree | Fails at import, naming the conflicting setting. |

The value is normalised (`strip().lower()`) before lookup, so `TESTNET` selects `testnet`.

Because `settings = Settings()` runs at import time in `config.py`, a bad network configuration
stops the container before the application object exists. There is no partially configured state.

## 5. Mainnet: read this before pointing anything at it

`mainnet` is in the table so the selector can name every network the code knows, but it is **not a
supported deployment target yet**:

- **The Soroban RPC endpoint is a community service** (`https://mainnet.sorobanrpc.com`). The Stellar
  Development Foundation does not run a public mainnet Soroban RPC. Availability, rate limits and
  data retention are outside this project's control, and the endpoint can change without notice.
  Treat it as a third party: verify it, pin it deliberately, and do not assume an SLA. A
  production deployment should use an RPC provider it has a relationship with, which means the
  table row changes — not an ad-hoc environment override.
- **There is no Compliant-ID registry on mainnet** (`compliant_id_contract_id` is `None`). Any
  operation that needs the registry fails closed until one is deployed and added to the table.
- **The frontends carry their own build-time passphrase** (`VUE_APP_STELLAR_NETWORK_PASSPHRASE` in
  each `.env*` file). Switching the backend does not switch the apps; both must be rebuilt with the
  matching value.

Until those three points are resolved, `testnet` is the only end-to-end target.

## 6. What the selector does not cover

| Value | Where it comes from | Why not the selector |
|---|---|---|
| Per-invest LunarXY contract address | `invest.contract_address` in the database, and the backend signature response (`contract` in the mint quote) | It is a property of one deployment, not of the network. It is part of the signed message, so substituting it invalidates the signature. |
| Payment token | Derived per purchase: `native` marker in `invest_mint_erc20_tokens.token_address`, resolved to the SAC by `resolve_payment_token_address()` | Same reason; it is signed. |
| Frontend passphrase and RPC | `VUE_APP_STELLAR_NETWORK_PASSPHRASE`, `VUE_APP_STELLAR_HORIZON_URL`, `VUE_APP_STELLAR_RPC_URL` (build time) | Vue CLI inlines `VUE_APP_*` at compile time; there is no runtime call to the backend selector. |

The network is also meant to be part of verification everywhere. Today:

- transaction uniqueness is network-scoped by the schema (`UNIQUE(network, transaction_hash)`,
  SNC-06);
- the signed preimage carries the network id (`current_network_id()`), but the contract-side test
  that rejects another network's signature is still `planned` (SNC-05);
- the investor wallet network check is **not implemented**: the app signs with its build-time
  passphrase and does not compare it with the wallet before submitting (SNC-07, manual).

Do not describe the last two as done. See
[`security-test-matrix.md`](security-test-matrix.md) for the current status of each row.

## 7. Verification

```bash
cd apitokenStellar
uv run pytest tests/test_network_config.py
```

`tests/test_network_config.py` covers the four `stellar-network-config` scenarios:

| Test | Scenario |
|---|---|
| `test_selector_derives_testnet_values` | SNC-01 — endpoints follow the selector |
| `test_network_change_updates_all_values` | SNC-02 — changing the selector changes everything |
| `test_mixed_network_startup_fails` (parametrised over the four legacy settings) | SNC-03 — mixed values fail startup |
| `test_missing_or_unknown_network_fails` | SNC-04 — missing or unknown network fails |
| `test_matching_legacy_values_are_accepted` | A matching legacy set is tolerated (compatibility, not a source of truth) |

Run the whole backend suite with `uv run pytest` from `apitokenStellar/`.
