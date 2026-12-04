# Stellar network selection

`STELLAR_NETWORK` is the only network input the backend accepts. Horizon, the Soroban RPC endpoint,
the network passphrase, the native XLM Stellar Asset Contract (SAC) and the global Compliant-ID
registry are all derived from it, so the endpoints, the passphrase and the derived asset contract
cannot disagree about which chain they are on.

The implementation is `apitokenStellar/config.py`:

- `STELLAR_NETWORKS` — the per-network table.
- `DEFAULT_STELLAR_NETWORK` — the development default (`testnet`).
- `Settings.resolve_stellar_network()` — the model validator that resolves the row, validates any
  legacy override (and requires the explicit mainnet RPC and registry) and derives the SAC.
- `_native_sac_contract_id(passphrase)` — the SAC derivation.

`blockchain/stellar/network.py` reports the same selection to the signing code
(`current_network_name()`, `current_network_id()`) and refuses an unrecognised network.

## 1. The table

| `STELLAR_NETWORK` | Horizon | Soroban RPC | Passphrase | Compliant-ID registry |
|---|---|---|---|---|
| `testnet` | `https://horizon-testnet.stellar.org` | `https://soroban-testnet.stellar.org` | `Test SDF Network ; September 2015` | `CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC` |
| `mainnet` | `https://horizon.stellar.org` | **required** — no default (`STELLAR_RPC_URL`) | `Public Global Stellar Network ; September 2015` | **required** — no default (`COMPLIANT_ID_CONTRACT_ID`) |
| `futurenet` | `https://horizon-futurenet.stellar.org` | `https://rpc-futurenet.stellar.org` | `Test SDF Future Network ; October 2022` | **none** (`None` in the table) |

`testnet` and `futurenet` keep their defaults: selecting either needs no extra configuration. On
`futurenet`, which has no registry in the table, the selector resolves `COMPLIANT_ID_CONTRACT_ID` to
the empty string and the operation that needs the registry fails closed instead of writing to
another chain's registry.

`mainnet` is different on purpose (D-08). The Stellar Development Foundation runs no public mainnet
Soroban RPC, and a community endpoint is not an acceptable silent default for real money, so the
table stores `None` for both the RPC URL and the registry. The operator must supply `STELLAR_RPC_URL`
and `COMPLIANT_ID_CONTRACT_ID`; the startup checks in §4 reject a mainnet that is missing either,
pointed at another network's endpoint, or carrying an address that is not a Soroban contract. There
is no fallback to a community host and no fallback to the testnet registry.

## 2. What is derived

| Value | Source | Exposed as |
|---|---|---|
| Horizon URL | `row["horizon_url"]` | `STELLAR_HORIZON_URL` |
| Soroban RPC URL | `row["rpc_url"]`, or the explicit `STELLAR_RPC_URL` when the row has none (`mainnet`) | `STELLAR_RPC_URL` |
| Passphrase | `row["network_passphrase"]` | `STELLAR_NETWORK_PASSPHRASE` |
| Compliant-ID registry | `row["compliant_id_contract_id"]`, or the explicit `COMPLIANT_ID_CONTRACT_ID` when the row has none (`mainnet`) | `COMPLIANT_ID_CONTRACT_ID` |
| Native XLM SAC | `Asset.native().contract_id(passphrase)` from `stellar_sdk` | `STELLAR_NATIVE_SAC_CONTRACT_ID` |
| Effective network name | the normalised selector | `STELLAR_NETWORK` |

The SAC has no configured address: `native` in the database is only a marker, and the contract
address is computed from the passphrase by `_native_sac_contract_id()` at startup. That is why
`resolve_payment_token_address()` must never hardcode a SAC id — it differs per network and comes
from the selector.

The passphrase and the network id (`sha256` of the passphrase, via
`blockchain/stellar/mint_preimage.network_id_from_passphrase`) also feed the signed mint preimage and
the deterministic contract-id derivation, so changing the selector changes what a signature means.

## 3. Overrides: validated on defaulted networks, required on mainnet

Four settings predate the selector. On a network whose table row has a value, they are still
*accepted* so an older `.env` does not break, but only when they match; on `mainnet`, where the table
has no RPC or registry, they are the required input.

| Setting | On a row with a table value | On `mainnet` (no table value) |
|---|---|---|
| `STELLAR_HORIZON_URL` | must equal the row's `horizon_url` | must equal `https://horizon.stellar.org` |
| `STELLAR_RPC_URL` | must equal the row's `rpc_url` | **required**; must be an `http(s)://` URL and must not be another network's RPC |
| `STELLAR_NETWORK_PASSPHRASE` | must equal the row's `network_passphrase` | must equal the mainnet passphrase |
| `COMPLIANT_ID_CONTRACT_ID` | must equal the row's `compliant_id_contract_id` | **required**; must be a valid `C...` contract address and must not be another network's registry |

Rules enforced by `resolve_stellar_network()`:

- An empty value or an unset value counts as absent (`None` or `""` is skipped) — except on
  `mainnet`, where an absent `STELLAR_RPC_URL` or `COMPLIANT_ID_CONTRACT_ID` is an error.
- A value that differs from the selected row fails startup with
  `… conflicts with STELLAR_NETWORK=<name>; derive it from the selector instead of setting it`,
  naming the field (`STELLAR_HORIZON_URL`, `STELLAR_RPC_URL`, `STELLAR_NETWORK_PASSPHRASE` or
  `COMPLIANT_ID_CONTRACT_ID`).
- A value supplied for a network whose row has no value and which is not `mainnet` fails startup
  (`… cannot be set when STELLAR_NETWORK=<name>: the selector defines no value for it on that
  network`).
- Every problem found is reported in one startup error, so a half-configured mainnet names both
  missing values at once instead of failing one at a time.
- On a defaulted network the effective value is always the table row, never the override.

`STELLAR_NATIVE_SAC_CONTRACT_ID` is derived at startup and must never be set in the environment.

## 4. Startup rules

| Situation | Behaviour |
|---|---|
| `STELLAR_NETWORK` unset, `ENVIRONMENT` is `development` or `test` | Falls back to `DEFAULT_STELLAR_NETWORK` (`testnet`). A checkout starts with no extra setup. |
| `STELLAR_NETWORK` unset, `ENVIRONMENT=production` | Fails at import: `STELLAR_NETWORK must be set explicitly in production`. |
| `STELLAR_NETWORK` set to an unknown value | Fails at import: `STELLAR_NETWORK must be one of futurenet, mainnet, testnet`. |
| Selector and a legacy override disagree | Fails at import, naming the conflicting setting. |
| `STELLAR_NETWORK=mainnet` without `STELLAR_RPC_URL` | Fails at import: `STELLAR_RPC_URL is required when STELLAR_NETWORK=mainnet: no public Soroban RPC is configured by default.` |
| `STELLAR_NETWORK=mainnet` without `COMPLIANT_ID_CONTRACT_ID` | Fails at import: `COMPLIANT_ID_CONTRACT_ID is required when STELLAR_NETWORK=mainnet: deploy the Compliant-ID registry on mainnet and set its C... address.` |
| `STELLAR_NETWORK=mainnet` with a registry that is not a contract | Fails at import: `COMPLIANT_ID_CONTRACT_ID must be a Soroban contract address (C..., 56 characters)`. |
| `STELLAR_NETWORK=mainnet` with the testnet RPC or the testnet registry | Fails at import: `STELLAR_RPC_URL is the testnet Soroban RPC endpoint; mainnet needs its own RPC` (same for the registry). |
| `STELLAR_NETWORK=mainnet` with an RPC URL that has no `http(s)://` scheme | Fails at import: `STELLAR_RPC_URL must be an http:// or https:// URL when STELLAR_NETWORK=mainnet`. |

The value is normalised (`strip().lower()`) before lookup, so `TESTNET` selects `testnet`.

Because `settings = Settings()` runs at import time in `config.py`, a bad network configuration
stops the container before the application object exists. There is no partially configured state,
including no mainnet process that starts and later discovers it has no registry.

## 5. Mainnet is fail-closed, not ready

`mainnet` is in the table so the selector can name every network the code knows. As of D-08 the
backend refuses to start on it without an explicit, coherent configuration, but that is a guard rail,
not a launch approval. Mainnet is deferred by product: the guard rail stays in force,
and no RPC provider or registry is chosen now.

- **The RPC must be named by the operator.** `STELLAR_RPC_URL` is required and must be an `http(s)`
  endpoint that is not the testnet or futurenet RPC. A production deployment should use an RPC
  provider it has a relationship with and pin that URL deliberately; there is no default and no
  community fallback.
- **The registry must exist first.** `COMPLIANT_ID_CONTRACT_ID` is required, must be a valid `C...`
  contract address and must not be the testnet registry. Deploying a mainnet Compliant-ID registry
  with its own committee, and registering the platform issuer through the timelocked M-of-N flow,
  remains a deployment prerequisite outside this repository.
- **The frontends carry their own build-time passphrase** (`VUE_APP_STELLAR_NETWORK_PASSPHRASE` in
  each `.env*` file) and their own `VUE_APP_COMPLIANT_ID_CONTRACT_ADDRESS`. Switching the backend
  does not switch the apps; both must be rebuilt with the matching values.

Until those points are completed and the testnet rehearsal (D-07) has run, `testnet` remains the only
end-to-end target. Do not describe mainnet as supported because the startup checks pass.

### 5.1 Mainnet RPC providers

Mainnet is deferred, so no provider is selected. When one is picked, that is an operational decision,
not a code default:

- **The endpoint must be explicit.** `STELLAR_RPC_URL` is required, must be an `http(s)://` URL and
  is not in the table (§1, §4). Use `https://` for a real deployment. There is no community fallback
  and no provider name compiled into the code.
- **Alchemy is a verified candidate, not a decision.** It has offered Stellar/Soroban RPC since April
  2026 at `https://stellar-mainnet.g.alchemy.com/v2/<api-key>`, over RPC and WebSocket, with a
  declared 99.99% uptime and SOC 2 Type II. Third-party comparisons list no dedicated Stellar clusters,
  so throughput and isolation are unproven until measured against this workload. Using it would still
  require an account, a reviewed contract and the terms that go with it.
- **Never hardcode an API key.** The key is part of the URL, so `STELLAR_RPC_URL` is a secret: supply
  it through the process environment (or the deployment secret store), never in a committed `.env`, an
  image layer, a script or a document. Rotating the key means rotating that variable, not editing code.
- A provider change is configuration only. It does not affect the passphrase, the native SAC or the
  registry address, which the selector derives independently.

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

`tests/test_network_config.py` covers the four `stellar-network-config` scenarios and the D-08
fail-closed checks:

| Test | Scenario |
|---|---|
| `test_selector_derives_testnet_values` | SNC-01 — endpoints follow the selector |
| `test_network_change_updates_all_values` | SNC-02 — changing the selector changes everything |
| `test_mixed_network_startup_fails` (parametrised over the four legacy settings) | SNC-03 — mixed values fail startup |
| `test_missing_or_unknown_network_fails` | SNC-04 — missing or unknown network fails |
| `test_matching_legacy_values_are_accepted` | A matching legacy set is tolerated (compatibility, not a source of truth) |
| `test_testnet_still_starts_with_no_extra_configuration` | testnet keeps its defaults (D-08 applies to mainnet only) |
| `test_mainnet_has_no_default_rpc_or_registry` | no community RPC or testnet registry is baked in; bare `mainnet` fails |
| `test_mainnet_requires_an_explicit_rpc` | mainnet without `STELLAR_RPC_URL` fails, naming the variable |
| `test_mainnet_requires_an_explicit_registry` | mainnet without `COMPLIANT_ID_CONTRACT_ID` fails, naming the variable |
| `test_mainnet_starts_with_an_explicit_rpc_and_registry` | mainnet starts only with both values |
| `test_mainnet_rejects_a_registry_that_is_not_a_contract` | `C...` validation (garbage, short, account address) |
| `test_mainnet_rejects_an_invalid_rpc_url` | the RPC must be an `http(s)://` URL |
| `test_mainnet_rejects_another_networks_endpoint_or_registry` | the testnet RPC or registry is refused on mainnet |
| `test_derived_mainnet_values_are_consistent` | mainnet passphrase, Horizon and SAC all agree |

Run the whole backend suite with `uv run pytest` from `apitokenStellar/`.
