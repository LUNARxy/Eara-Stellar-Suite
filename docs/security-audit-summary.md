# Security audit summary

This document replaces the internal audit reports that used to live in `.context/audits/`. It records what was found, what was done about it, and what has not been done.

## What was audited

| Date | Type | Scope | Result |
|---|---|---|---|
| 2026-10-16 | Targeted security review of a remediation diff | Removal of legacy parent-platform secrets (`CLUB_*`, `SECRET_KEY`) and a test fixture holding personal data | Pass: no critical or high findings pending in that diff. `cargo audit` reported no real vulnerabilities |
| 2026-11-30 | Internal, read-only static analysis of commit `e048a1d` | Soroban contracts, FastAPI backend, both Vue frontends, Docker, Compose, Vault and deploy scripts | Not production-ready at that commit: 9 critical themes (`C-01` to `C-09`), 19 high findings (`H-01` to `H-19`) and 33 medium and low observations |
| 2026-12-03 | Re-check of every medium and low observation against the code | The 33 observations of the previous audit | 33 of 33 dispositioned: 25 fixed, 8 mitigated, none deferred |

## What was done

The findings were addressed by one remediation change (`security-hardening`) that implements 51 agreed decisions: signed mints bound to the caller and to an exact quoted total, governance approvals bound to reviewed content, wallet ownership proof, session and refresh handling, rendering of investor-controlled data, secret handling through Vault, schema migrations, and a single network selector.

[`security-traceability.md`](security-traceability.md) maps each decision to the requirement, the code and the test that pins it: 50 are implemented and 1 is partially implemented, with its deviation stated. [`security-test-matrix.md`](security-test-matrix.md) maps every scenario to a test. Several of the findings concerned the contracts themselves; the contract behaviour that resulted is described in [`compliance-model.md`](compliance-model.md) and in the README.

## Dependency scan (2026-12-11)

Run on the locked dependency versions of this release, with `cargo audit`, `yarn audit --groups dependencies` and `pip-audit` on the exported `uv.lock`. The lock files pin versions from the time of the hardening work, so the scanners report advisories published since. These are results, not a clearance:

| Component | Result |
|---|---|
| Contracts (`Cargo.lock`) | 5 advisories: `crypto-bigint`, `curve25519-dalek` and three in `serde_json`, plus 16 maintenance warnings. `crypto-bigint` is not in the contract's runtime dependencies for the WASM target; `serde_json` is reached only through the SDK's build-time macros; the `curve25519-dalek` advisory concerns its AVX-512 backend, which is not compiled for WASM. These are the maintainers' reading of the dependency tree and should be confirmed by the independent audit |
| Backend (`uv.lock`) | 279 advisories in 24 packages, among them `cryptography`, `starlette`, `urllib3`, `python-multipart`, `authlib` and `pillow` |
| Admin panel and investor app (`yarn.lock`) | 52 high, 58 moderate and 6 low per app, mostly through `axios`, `vue-i18n`, `postcss` and the Stellar SDK's own dependencies; no critical |

Bumping dependencies is deliberately not part of this release: the contract bytes must stay as demonstrated (a different SDK version changes the WASM hash), and the backend and frontends were verified with the current versions. A dependency refresh with a full test run is a precondition for mainnet.

## What has not been done

- **No external audit.** All of the above is internal. An independent audit of the contracts is a precondition for mainnet and has not been performed.
- **Mainnet is not ready.** See [`stellar-network.md`](stellar-network.md) and [`pre-mainnet-key-rotation.md`](pre-mainnet-key-rotation.md).
- **The rehearsal on a hardened deployment is only partly evidenced.** The public demo covers deployment and the crypto purchase path, and [`testnet-rehearsal.md`](testnet-rehearsal.md) is the runbook for a fuller rehearsal, which has not been executed in full; the other governance operations are covered by the contract tests, not by recorded testnet runs.
- **Residual risks** are listed in the README under "Known limits" and in the deviations of the traceability appendix.

The original reports contain working notes and exploit-level detail and are kept outside this repository. They remain in the git history of earlier commits.
