# Eara Stellar Suite

### RWA tokenization infrastructure built for regulated issuance, on Stellar / Soroban

![Built on Stellar](https://img.shields.io/badge/Built%20on-Stellar-7C3AED?style=flat-square)
![Soroban](https://img.shields.io/badge/Smart%20Contracts-Soroban-0F172A?style=flat-square)
![Network: Testnet](https://img.shields.io/badge/Network-Testnet-F59E0B?style=flat-square)

Eara Stellar Suite is the Stellar/Soroban implementation of [Eara](https://earaglobal.com/)'s tokenization platform. It lets an issuer launch a tokenized asset, onboard verified investors, sell tokens, and keep the sensitive administrative operations of each contract under committee control, with the rules enforced by the contracts themselves rather than by the backend alone.

It is built as three independent products that can be adopted separately: **Eara CompliantID: Zero-Proof KYC Passport**, **Eara Secure Custodian: Multisign Governance** and the **Eara Regulated Tokenization Engine**. This repository contains the contracts, the operating backend, and the admin and investor applications.

> **What this is, and is not.** This is software infrastructure. Being built for regulated issuance does not make the software, or the people who wrote it, a regulated entity or a licence holder, and nothing here is a statement that an offering is compliant: that status belongs to the issuer that operates it. The names of the products (CompliantID, Secure Custodian, Regulated Tokenization Engine) describe what the code does, not who is authorised to do it.

> **Status: testnet.** Nothing in this repository has been deployed to Stellar mainnet. Mainnet requires an independent security audit first; see [Security and audit status](#security-and-audit-status).

## Start here

| I want to... | Read |
|---|---|
| Understand what the system does | [How it works, end to end](#how-it-works-end-to-end) |
| See how compliance is enforced | [Eara CompliantID](#eara-compliantid-zero-proof-kyc-passport) and the [Tokenization Engine](#eara-regulated-tokenization-engine) |
| See how a regulated entity can intervene | [Regulatory intervention](#regulatory-intervention) |
| Know who can do what, with which threshold and delay | [Secure Custodian](#eara-secure-custodian-multisign-governance) and [Operating a regulated issuance](#operating-a-regulated-issuance) |
| Run the whole stack on my machine | [Quick start](#quick-start) |
| Check the evidence | [Testing](#testing) and [Demo](#demo) |
| Ship to mainnet | **Not supported yet.** [Environments](#environments) |

## Contents

1. [What is in this release](#what-is-in-this-release)
2. [How it works, end to end](#how-it-works-end-to-end)
3. [Architecture](#architecture)
4. [Eara CompliantID: Zero-Proof KYC Passport](#eara-compliantid-zero-proof-kyc-passport)
5. [Eara Regulated Tokenization Engine](#eara-regulated-tokenization-engine)
6. [Eara Secure Custodian: Multisign Governance](#eara-secure-custodian-multisign-governance)
7. [Regulatory intervention](#regulatory-intervention)
8. [The platform layer](#the-platform-layer)
9. [Operating a regulated issuance](#operating-a-regulated-issuance)
10. [Built for regulated issuance](#built-for-regulated-issuance)
11. [Repository structure](#repository-structure)
12. [Quick start](#quick-start)
13. [Testing](#testing)
14. [Demo](#demo)
15. [Security and audit status](#security-and-audit-status)
16. [Documentation index](#documentation-index)
17. [Roadmap](#roadmap)
18. [Contact](#contact)

---

## What is in this release

| Product | What it does | Deliverable | Status |
|---|---|---|---|
| **Eara CompliantID: Zero-Proof KYC Passport** (`compliant-id`) | On-chain registry of reusable investor compliance certificates. It stores the outcome of a verification and no name or document: the chain holds a wallet address with a status, level, expiry and country. | 1 | Delivered |
| **Eara Secure Custodian: Multisign Governance** (inside both contracts, operated from the admin console) | Critical administrative actions need the committee when the threshold is above 1: M-of-N proposals bound to reviewed-content digests, with timelocks and expiry. Two actions are single-administrator by design (pausing the token, and restricted-country changes). | 1 | Delivered, enforced by the contracts themselves ([how](#eara-secure-custodian-multisign-governance)) |
| **Eara Regulated Tokenization Engine** (token contract) | One SEP-41 token contract per asset. Every holder-facing movement is checked against CompliantID; issuance requires a signed quote; regulatory intervention needs the committee. | 2 | Delivered in this release |
| **Platform layer** | Backend, admin panel and investor app that deploy contracts, run KYC, issue signed quotes and reconcile purchases against the chain. | 2 | Delivered in this release |
| On-chain Registry & Notary | Cap table derived from the ledger and document notarization. | | Planned |
| NAV Oracle | On-chain publication of valuations. | | Planned |
| Automated payouts, virtual wallets | Distribution of yield and operational wallets. | | Planned |

---

## How it works, end to end

1. **An issuer creates a project** in the admin panel and opens a **sale phase** (price, minimum, supply, dates).
2. **The platform deploys one token contract** for that project. The deployer account only pays fees; the contract is born with its own administrator committee.
3. **Investors register, bind a wallet and pass KYC.** After review, the platform, acting as a *trusted issuer*, writes a **compliance certificate** for the wallet in the CompliantID registry. No name or document goes on-chain.
4. **An investor buys.** The platform signs a **quote** (investor, amount, price, treasury, contract, network, nonce, expiry). The contract verifies that signature, checks the compliance of the account that is credited, enforces its supply cap and, in the crypto flow, moves the payment before crediting tokens.
5. **From then on, every movement is checked.** A transfer, burn or mint succeeds only if the registry says the wallet is compliant *now*. Revoking a certificate stops the tokens at the next ledger.
6. **Sensitive operations go through a committee.** Freezing an account, seizing frozen funds, recovering tokens, changing the compliance registry or the signing key and upgrading code all go through a proposal that an M-of-N committee approves, with a timelock where the change is high-impact. Two emergency or low-impact actions are deliberately open to a single administrator: pausing the token and restricting a country.

---

## Architecture

```
┌──────────────────────────────────────────────────────────────────┐
│                         EARA PLATFORM                            │
│   Admin panel (Vue)   ·   Investor app (Vue)   ·   API (FastAPI) │
│   KYC, orders, quotes, reconciliation   ·   keys held in Vault   │
└───────────────┬──────────────────────────────────┬───────────────┘
                │ signs quotes, writes certificates│ reads state
┌───────────────▼──────────────────────────────────▼───────────────┐
│                     STELLAR NETWORK (Soroban)                    │
│                                                                  │
│   ┌────────────────────┐   is_compliant()   ┌──────────────────┐ │
│   │  CompliantID       │◄───────────────────┤  Asset token     │ │
│   │  (one registry)    │                    │  (one per asset) │ │
│   │  issuers, certs,   │                    │  balances, mint, │ │
│   │  countries, pause  │                    │  freeze, recover │ │
│   └─────────┬──────────┘                    └────────┬─────────┘ │
│             └────── M-of-N governance, in each ──────┘           │
└──────────────────────────────────────────────────────────────────┘
```

| Layer | Technology |
|---|---|
| Contracts | Rust, `soroban-sdk` 25, pinned toolchain `nightly-2026-02-03`, targets `wasm32-unknown-unknown` and `wasm32v1-none` |
| Backend | Python 3.10, FastAPI, `stellar-sdk` 13.2.1, MySQL, Alembic migrations, HashiCorp Vault client (`hvac`) |
| Admin panel and investor app | Vue 3, TypeScript, `@stellar/stellar-sdk` 14, `@stellar/freighter-api` 6 |
| Local stack | Docker Compose: MySQL, Vault, API, admin panel, investor app (Redis as an optional `rate-limit` profile) |

**Trust boundaries.** The backend operates the platform and holds four kinds of key: the deployer, the per-asset order-signing key (which authorizes issuance within the supply cap), the platform's compliance-issuer key (which writes and revokes certificates) and the per-project treasury account (which receives crypto proceeds, holds undelivered fiat positions and signs deliveries). Together, the order-signing key and the treasury let the backend alone issue up to the supply cap to a certified account of its own, so their custody in Vault, their rotation and the monitoring of mint events are the controls that matter. In the governed design the backend holds no committee seat: administrators, thresholds, upgrades, trusted issuers, registry and signer changes, freezes, seizures and recovery are controlled by the contracts' own administrator committees (check them with `get_admins` and `get_threshold` on each deployed contract), and the order-signing key can only be replaced by a governed rotation. The contract trusts the CompliantID registry, not the platform database: a KYC status stored in the database is only a cache and is re-checked against the chain. All signing keys (deployer, compliance issuer, order signer, treasury) live in Vault and are never accepted as request parameters.

The network is selected explicitly (`testnet`, `futurenet`, and `mainnet` as a fail-closed profile that is not ready); see [`docs/stellar-network.md`](docs/stellar-network.md).

---

## Eara CompliantID: Zero-Proof KYC Passport

A privacy-first compliance registry and the reusable "compliance passport" of an investor. It records *that* a wallet has been verified, by whom, until when, and in which country, and nothing else. No name, document or other personal data is stored on-chain.

**The problem it solves.** KYC and AML re-verification is the biggest friction point in regulated investment. With CompliantID, a verified investor takes part in several assets without repeating the process: the certificate belongs to the wallet, and every token contract that points at the registry reads the same passport.

**Zero-Proof KYC.** The chain holds no proof of identity: it holds the *outcome* of a verification (`Verified`, `Unverified`, `Suspended`, `Revoked`) with its level, expiry, issuer and country. Names, documents and evidence stay off-chain, encrypted at rest and reachable only through short-lived signed URLs ([`docs/kyc-protection.md`](docs/kyc-protection.md)). The name does not refer to zero-knowledge proofs: the system does not verify identity proofs on-chain, it avoids putting them there.

**Access flow.**

```
Investor -> binds a wallet (signed challenge) -> KYC, off-chain, encrypted
         -> administrator approves -> the platform, as a trusted issuer, writes the certificate
         -> any asset contract -> is_compliant() -> allow or deny the movement
```

Only trusted issuers can write certificates, and the set of trusted issuers changes only by a committee proposal with a timelock.

Source: [`stellar_contracts/contracts/compliant-id/`](stellar_contracts/contracts/compliant-id/) · specification: [`docs/compliance-model.md`](docs/compliance-model.md).

### The certificate

Each wallet has one `UserComplianceRecord`:

| Field | Meaning |
|---|---|
| `status` | `Unverified`, `Verified`, `Suspended`, `Revoked` |
| `level` | Attestation level (writes reject 0) |
| `expires_at` | Ledger timestamp after which the certificate stops counting |
| `country_code` | Country attested at issue time |
| `issuer` | Authority that wrote the record |
| `epoch` | The subject's epoch at write time |

### When is a wallet compliant?

`is_compliant(user, min_level)` returns `true` only when **all** of these hold:

1. the registry is not paused;
2. the status is `Verified`;
3. the level is at least `min_level`;
4. the certificate has not expired;
5. its `epoch` equals the subject's current epoch;
6. its `issuer` is still in the trusted-issuer set.

Anything else is `false`. `check_compliance_with_country` adds the restricted-country check.

### Epochs: instant, constant-cost invalidation

Each subject has an epoch counter. Revoking a subject, and re-admitting one after a revocation, advances it, so every certificate written under an older epoch stops counting on the next read, without scanning records. Suspending does not advance the epoch: it sets the status to `Suspended`, which the read already denies. Removing a trusted issuer invalidates everything that issuer wrote, because condition 6 above stops holding. Read the counter with `get_subject_epoch`.

### Entry points

| Group | Functions | Who may call |
|---|---|---|
| Certificates | `set_compliance`, `suspend_user`, `revoke_user` | A trusted issuer |
| Reads | `get_compliance`, `get_subject_epoch`, `is_compliant`, `check_compliance_with_country`, `is_trusted_issuer`, `get_trusted_issuers`, `is_country_restricted`, `get_restricted_countries`, `is_paused`, `get_version` | Anyone |
| Restricted countries | `add_restricted_country`, `remove_restricted_country` | One administrator (see [known limits](#known-limits)) |
| Trusted issuers | `propose_issuer_change`, `approve_issuer_change`, `execute_issuer_change`, `cancel_issuer_change`, `get_issuer_proposal`, `get_issuer_proposal_hash` | Committee, 72 h timelock |
| Administrators | `propose_add_admin`, `propose_remove_admin`, `approve_admin_proposal`, `execute_admin_proposal`, `cancel_admin_proposal`, `propose_rotation`, `approve_rotation_proposal`, `execute_rotation_proposal`, `cancel_rotation_proposal`, `get_admins`, `get_admin`, `get_threshold`, `get_governance_epoch`, `get_governance_timelock` | Committee, 72 h timelock |
| Pause | `propose_pause`, `propose_unpause`, `approve_pause_proposal`, `execute_pause_proposal`, `cancel_pause_proposal` | Committee, no timelock |
| Upgrade | `propose_upgrade`, `approve_upgrade`, `execute_upgrade`, `cancel_upgrade`, `get_last_executed_wasm_hash` | Committee, 72 h timelock |

Each proposal family also exposes `get_*_proposal` and `get_*_proposal_hash`, which return the stored proposal and the digest the contract recomputes.

### Errors

The registry returns typed errors:

| Code | Error | Code | Error |
|---|---|---|---|
| 1 | `NotAdmin` | 14 | `AlreadyAdmin` |
| 2 | `NotTrustedIssuer` | 15 | `AdminNotFound` |
| 3 | `UserNotFound` | 16 | `InvalidThreshold` |
| 4 | `InvalidLevel` | 17 | `InvalidAdminSet` |
| 5 | `InvalidExpiration` | 18 | `ProposalActive` |
| 6 | `RestrictedCountry` | 19 | `NoActiveProposal` |
| 7 | `AlreadyTrustedIssuer` | 20 | `AlreadyApproved` |
| 8 | `IssuerNotFound` | 21 | `InsufficientApprovals` |
| 9 | `CountryAlreadyRestricted` | 22 | `TimelockNotElapsed` |
| 10 | `CountryNotRestricted` | 23 | `ProposalExpired` |
| 11 | `Paused` | 24 | `GovernanceChanged` |
| 12 | `AlreadyPaused` | 25 | `ProposalHashMismatch` |
| 13 | `NotPaused` | 26 | `NotProposer` |

---

## Eara Regulated Tokenization Engine

The token contract is a SEP-41 token deployed once per asset. It is not a plain token: compliance, issuance and administration rules live in the contract.

Source: [`stellar_contracts/contracts/lunarxy-token/`](stellar_contracts/contracts/lunarxy-token/).

### What the contract enforces on its own

| Rule | How |
|---|---|
| Only verified wallets can receive or move the token | `transfer`, `transfer_from`, `burn`, `burn_from`, `user_mint` and `user_mint_with_token` all call the CompliantID registry through one helper. If the registry is missing, unreachable, paused, or answers anything but "compliant", the action is refused (fail-closed). |
| Nobody can mint at will | There is no administrator mint. New supply is created only from a quote signed by the platform's order-signing key, so that key is the issuance authority and its rotation is governed by the committee. |
| Payment is checked on-chain | `user_mint_with_token` pulls the payment from the investor's allowance on an allow-listed token, pays the treasury named in the signed quote, and requires the treasury balance to rise by exactly the quoted total. The treasury cannot be the token contract itself. |
| Supply is capped | A fixed global ceiling (`MAX_SUPPLY`, 10^12 units, the same for every asset) is enforced on every issuance. The supply, price, minimum and dates of each sale phase are enforced by the platform. The token has 0 decimals: one unit is one token. |
| Replays are rejected | Each caller has a nonce that advances before the external payment call; a quote also carries an expiry. |
| Accounts can be frozen and the contract paused | Freezing, unfreezing, seizure and unpausing need M-of-N approval; pausing is available to any single administrator. |
| Recovery and seizure are governed | Seizure applies only to frozen accounts. Recovery (burn or sweep) is timelocked. All need M-of-N approval. |

### The signed mint

The order-signing key authorizes every issuance. The value it signs is the SHA-256 of this canonical preimage:

```text
"EARA_MINT_V2" || network_id(32) || contract_id(32) || caller(32)
  || function_tag(u8: user_mint=1, user_mint_with_token=2)
  || amount(i128 LE) || total_payment(i128 LE)
  || quote_id(16) || nonce(u64 LE) || expires_at(u64 LE)
  || payment_token(32) || treasury(32)      // user_mint_with_token only
```

The version prefix domain-separates this layout from older ones, and the function tag is part of the digest, so a custodial signature can never be replayed as a payment authorization. The contract implements the layout in [`preimage.rs`](stellar_contracts/contracts/lunarxy-token/src/preimage.rs); the backend reproduces it byte for byte in [`mint_preimage.py`](apitokenStellar/blockchain/stellar/mint_preimage.py).

Two paths exist, both signed:

- **`user_mint`**: custodial issuance with no on-chain payment (the fiat flow, see [the platform layer](#the-platform-layer)).
- **`user_mint_with_token`**: self-service purchase with payment pulled on-chain.

Both credit the caller, run the same compliance check on the caller, and respect the same cap. In the crypto flow the caller is the investor's own wallet, so the contract validates the investor's certificate. In the fiat flow the caller is the project's custody (relayer) account: the contract validates that account's certificate, and the platform checks the investor's own certificate before it signs the quote. The custody account therefore has to be certified in CompliantID like any other holder.

### Fail-closed matrix

| Situation | Result |
|---|---|
| No registry stored | refused: `compliance registry not configured` |
| Registry address is not a contract, or the call fails | refused: `address is not compliant` |
| Registry answers `false` | refused: `address is not compliant` |
| Registry answers `true` but is paused | refused: `compliance registry is paused` |
| Registry unreachable | refused (the compliance read fails) |

A denied account consumes no nonce, moves no balance, burns nothing and mints nothing. The deliberate exceptions are the committee actions. A committee-approved recovery (burn or sweep) and a seizure do not consult the registry, so the committee can still act when the registry is paused or has already suspended the target. Seizure also works while the token is paused. Neither validates the destination on-chain: the committee that approves the proposal is the control on where the funds go.

### Contract surface

| Group | Functions |
|---|---|
| SEP-41 (plus `total_supply`) | `balance`, `total_supply`, `decimals`, `name`, `symbol`, `allowance`, `approve`, `transfer`, `transfer_from`, `burn`, `burn_from` |
| Issuance | `user_mint`, `user_mint_with_token`, `get_nonce`, `get_signer_key`, `get_payment_tokens` |
| Compliance | `get_compliance_registry`, `get_min_compliance_level`, `propose_compliance_registry`, `approve_compliance_registry`, `execute_compliance_registry`, `cancel_compliance_registry` |
| Signing key | `propose_signer_rotation`, `approve_signer_rotation`, `execute_signer_rotation`, `cancel_signer_rotation` |
| Payment tokens | `propose_add_payment_token`, `propose_remove_payment_token`, `approve_payment_token_proposal`, `cancel_payment_token_proposal` |
| Freeze | `propose_freeze`, `propose_unfreeze`, `approve_freeze_proposal`, `cancel_freeze_proposal`, `is_frozen` |
| Seizure | `propose_seizure`, `approve_seizure`, `cancel_seizure` |
| Recovery | `propose_recovery_burn`, `propose_sweep`, `approve_recovery`, `execute_recovery`, `cancel_recovery` |
| Committee | `propose_add_admin`, `propose_remove_admin`, `approve_admin_proposal`, `cancel_admin_proposal`, `propose_change_threshold`, `approve_threshold_proposal`, `cancel_threshold_proposal`, `get_admins`, `get_threshold` |
| Pause | `pause`, `propose_unpause`, `approve_unpause`, `cancel_unpause`, `is_paused` |
| Upgrade | `propose_upgrade`, `approve_upgrade`, `execute_upgrade`, `cancel_upgrade`, `get_last_executed_wasm_hash`, `handle_upgrade` (migration hook, currently a no-op) |
| Reads | `version`, `get_network_id`, `get_governance_timelock`, and `get_*_proposal` plus `get_*_proposal_hash` for every proposal family, with two naming exceptions: `get_signer_rotation_hash` for the signing key and `get_compliance_proposal(_hash)` for the registry |

### Events

Governance steps and balance changes emit events, which gives an on-chain audit trail (replacing an expired upgrade or signer-rotation proposal emits only the new `*_proposed` event): `transfer`, `burn`, `approve`, `user_mint`, `user_mint_with_token`, `paused`, `unpaused`, `account_frozen`, `account_unfrozen`, `seizure_executed`, `recovery_executed`, `upgrade_executed`, `compliance_registry_changed`, `signer_key_rotated`, `admin_added`, `admin_removed`, `threshold_changed`, `payment_token_allowed`, `payment_token_removed`, and for every proposal family a `*_proposed` or `*_created`, `*_approved` and `*_cancelled` event (plus `*_superseded` on the registry and recovery families, when a new proposal replaces an expired one).

### Deployment model

Each asset gets its own contract instance, deployed from the admin panel (project → *Deploy contract*). The deployer account only pays fees and keeps no authority over the contract it creates: the constructor writes the administrator committee it receives (3 to 10 administrators).

The constructor takes **eight arguments**. The operator types four; the backend derives the other four and ignores any attempt to send them:

| Argument | Source |
|---|---|
| `admins`, `threshold` | Operator: 3 to 10 distinct addresses and a threshold from 1 to the number of administrators |
| `name`, `symbol` | Operator (pre-filled from the project) |
| `network_id` | Derived: SHA-256 of the active network passphrase |
| `compliance_registry` | Derived: the Compliant-ID contract of the active network; deployment is refused if it is missing, malformed or belongs to another network |
| `signer_key` | Derived: the project's order-signing public key, generated into Vault |
| `payment_tokens` | Derived: the native XLM asset contract plus the project's configured payment token |

Because the registry, the signing key and the payment allowlist are set in the constructor, a new token **can check compliance and verify mints from the first ledger**: no proposal, no timelock and no separate registration call. The constructor validates all three before writing anything: the registry cannot be the token's own address, the signing key must be a canonical, non-zero, non-small-order Ed25519 point, and the allowlist cannot contain duplicates or the token's own address (an empty list is accepted for a fiat-only token).

Construction is the trusted deployment act, so it does not go through the committee. **Every later change is governed**: replacing the registry or the signing key needs the threshold plus the 72 h timelock, and changing the payment allowlist needs the threshold. One consequence is documented: the constructor stores the registry address as given and does not probe it, whereas the later proposal does. A well-formed but wrong address would therefore make every movement fail closed. The backend narrows that risk by deriving the address from configuration. A token upgraded from a revision that predates this constructor has no registry stored and refuses movement until the committee executes a registry proposal ([`docs/compliance-model.md`](docs/compliance-model.md) §5.1 and §6).

The WASM hash of what is deployed is recorded by the backend and checked after deployment ([`docs/deployment-lifecycle.md`](docs/deployment-lifecycle.md)).

---

## Eara Secure Custodian: Multisign Governance

A governance framework designed so that no single person can execute a critical administrative action alone, as long as the committee runs with a threshold above 1 (the recommended profile; a committee at threshold 1 is one person's signature). In regulated asset management the admin key is one of the highest-risk single points of failure, and investors, regulators and auditors need evidence that sensitive changes (freezing, rule updates, key rotation, upgrades) go through a robust and verifiable process.

**How it is built.** Governance is implemented **inside the contracts**. Each contract has an administrator committee with an M-of-N threshold; critical changes go through a proposal: an administrator proposes, others approve with the digest of the content they reviewed, and the change applies at the threshold or, where it carries a timelock, after an explicit execution.

**Governed operations.** Changing the trusted issuers of the registry, the committee itself (and, on the token, its threshold), upgrading either contract, freezing and unfreezing an account, seizure and recovery, rotating the order-signing key, changing the registry a token consults, adding or removing an accepted payment token, and unpausing. The table in [Which operations need what](#which-operations-need-what) gives the threshold, the delay and how each one executes.

**What the product promises and how it is met.**

| Promise | How it is met | Where to check it |
|---|---|---|
| No single person executes a critical action | Every governed change needs the committee threshold. A threshold above 1 is the recommended profile (5 administrators, threshold 3) | `get_admins`, `get_threshold` on each contract; `test_single_admin_cannot_change_registry` (CompliantID administrator changes), `test_signer_rotation_single_admin_refused` (token) |
| Each approver signs what they actually reviewed | An approval carries the digest of the proposal; the contract recomputes it and refuses a mismatch | `test_proposal_hash_mismatch_rejected`, `test_golden_proposal_digests` |
| High-impact changes can be seen and stopped before they land | 72 h timelock on issuers, upgrades, signer rotation, recovery and registry changes; proposals expire on their own | `get_governance_timelock`; `test_issuer_change_timelocked`, `test_upgrade_is_timelocked_and_hash_bound` |
| A verifiable record of who decided what | Every proposal, approval, execution and cancellation emits an event; the committee configuration is readable on-chain | [Events](#events); the committee is readable with `get_admins` and `get_threshold`. The demo does not exercise governance |
| The rules live where the assets live | The threshold is enforced by the contract that holds the state, so it applies to freezes, seizures and issuer changes, which are contract state and not account settings | [Regulatory intervention](#regulatory-intervention) |
| Wallet-compatible signing | Signers approve with their own wallet (Freighter) from the admin console, which rebuilds the digest and compares it with the chain before asking for the signature | [The admin console](#the-admin-console) |

Approval is multi-party and counted on-chain: the committee members are independent Stellar accounts, each approving with its own key, and the contract that holds the state is the one that checks the threshold. This is not a native Stellar account multisignature, where the signer weights belong to one account; here the rule travels with the contract, so it also covers actions that are contract state, such as freezes and issuer changes. One piece is not in this release: delivering a signing request to a signer's wallet (for example as a SEP-7 link) and keeping the history of who was asked. Today a signer opens the console, and the signer operations module is on the [roadmap](#roadmap).

| Contract | Committee | Approval flow |
|---|---|---|
| CompliantID | 3 to 5 administrators | `propose_*` → `approve_*` → `execute_*` |
| Asset token | 3 to 10 administrators | `propose_*` → `approve_*` (→ `execute_*` where timelocked) |

The recommended production profile is **5 administrators, threshold 3, five distinct people with one key each**.

### Four properties of every proposal

1. **Approvals are bound to content.** An approval carries the digest of the proposal the signer reviewed. The contract recomputes the digest from stored state and refuses a mismatch (`ProposalHashMismatch` on the registry), so an approval can never land on a proposal that changed after it was displayed.
2. **Timelocked proposals expire.** Every CompliantID proposal, and the token proposals that carry a timelock (upgrade, signer rotation, recovery, compliance registry), are valid for 7 days from creation; after that they authorize nothing (an expired CompliantID proposal outside the issuer family still occupies its slot until it is cancelled). Because the 7 days run from creation, not from the end of the timelock, the window in which a 72 h proposal can be executed is about 4 days. Token proposals that execute as soon as the threshold is met (administrators, threshold, unpause, freeze, seizure, payment tokens) do not expire: they stay open until executed or cancelled by their proposer.
3. **A changed committee invalidates open proposals.** Each proposal records the committee epoch and threshold it was created under; if either changes, it goes stale (`GovernanceChanged`).
4. **Every step emits an event.** Who proposed, who approved and when is on-chain.

### Digest layout

The token's proposal digests are hashed as `sha256("LXY-GOV" | layout_version(1) | kind | body)`, with each value XDR-encoded so concatenation is unambiguous. The proposer and the approvals are excluded, because they change as a proposal advances.

| Kind | Id | Body |
|---|---|---|
| upgrade | 1 | WASM hash |
| admin | 2 | action (add, remove), target |
| threshold | 3 | new threshold |
| unpause | 4 | none |
| freeze | 5 | action (freeze, unfreeze), target |
| seizure | 6 | target, destination, amount |
| payment token | 7 | action (add, remove), token |
| signer rotation | 8 | new signer key |
| recovery | 9 | kind (burn, sweep), target, amount, `execute_after`, `expires_at` |
| compliance registry | 10 | new registry |

Recovery binds its execution window, so an approval covers the exact interval in which the action can run. The CompliantID issuer governance uses its own digest family (`CID-GOV`, kind 5). The contract and the admin console compute the digest independently and are pinned to the same golden vectors (`test::test_golden_proposal_digests` in the contract, `tests/governanceGuard.test.ts` in the console). Specification: [`docs/governance-console.md`](docs/governance-console.md).

### Which operations need what

| Operation | Contract | Threshold | Timelock | Executes |
|---|---|---|---|---|
| Add / remove / rotate administrator | CompliantID | yes | 72 h | explicit `execute_*` |
| Add / remove administrator | token | yes | no | on threshold |
| Change threshold | token | yes | no | on threshold |
| Upgrade the contract code | both | yes | 72 h | explicit `execute_upgrade` |
| Add / remove a trusted issuer | CompliantID | yes | 72 h | explicit `execute_issuer_change` |
| Change the compliance registry a token uses | token | yes | 72 h | explicit `execute_compliance_registry` |
| Rotate the order-signing key | token | yes | 72 h | explicit `execute_signer_rotation` |
| Freeze / unfreeze an account | token | yes | no | on threshold |
| Seize from a frozen account | token | yes | no | on threshold |
| Recovery burn or sweep | token | yes | 72 h | explicit `execute_recovery` |
| Add / remove an accepted payment token | token | yes | no | on threshold |
| Pause | CompliantID | yes | no | explicit `execute_pause_proposal` |
| Pause | token | **one administrator** | no | immediate (`pause`) |
| Unpause | both | yes | no | CompliantID: explicit · token: on threshold |
| Restrict / unrestrict a country | CompliantID | **one administrator** | no | immediate |

Two operations are deliberately asymmetric. Pausing the token is immediate and needs one administrator, so any member of the committee can stop movement in an emergency; resuming needs the threshold. Restricting a country needs one administrator; this is a known limit (see [known limits](#known-limits)).

### The admin console

The console never signs an approval for content it has not just re-read from the contract: it rebuilds the digest from what it displays and compares it with the on-chain value before asking the wallet to sign. It refuses if the proposal changed, disappeared, expired, or no longer matches the display. Components: [`LunarxyAdminGovernance.vue`](superWebAdminStellar/src/components/LunarxyAdminGovernance.vue) (token) and [`CompliantIdAdminGovernance.vue`](superWebAdminStellar/src/components/CompliantIdAdminGovernance.vue) (registry).

How to run each operation is described in [Operating a regulated issuance](#operating-a-regulated-issuance).

---

## Regulatory intervention

A regulated issuer has to be able to act on a position when an authority, a court or its own compliance function requires it. The token implements three intervention mechanisms for that purpose: **freeze**, **seizure** and **recovery**. They are designed for regulated entities and can be tailored to the entity's own rules (see [Tailoring](#tailoring-to-an-entity)). Each one is a committee proposal bound to a digest, recorded in events, and none of them can be exercised by a single administrator at the recommended threshold above 1. This describes what the software does; it is not legal advice and it does not by itself make an offering compliant with any regime.

| | Freeze / unfreeze | Seizure | Recovery burn | Recovery sweep |
|---|---|---|---|---|
| **Purpose** | Stop an account from moving or receiving tokens without touching its balance | Move tokens from a frozen account to a destination the committee chooses | Destroy tokens of a holder, for example to correct an erroneous issuance or replace a position after a key loss | Move to a chosen address any balance held by the token contract's own address (the contract can hold a balance only if it was certified in the registry or named as a seizure destination) |
| **Preconditions** | Target is not an administrator and is not already frozen (to unfreeze: it is frozen) | Target is frozen; amount is positive and not above its balance; destination is not the target | Amount is positive and not above the target's balance | Amount is positive and not above what the contract holds; destination is not the contract |
| **Approval** | Committee threshold | Committee threshold | Committee threshold | Committee threshold |
| **Delay** | None: applies on the last approval | None: applies on the last approval | 72 h timelock, then an explicit `execute_recovery`; valid 7 days from creation | Same as recovery burn |
| **Re-checked at execution** | Yes | Yes (still frozen, balance still sufficient) | Yes (committee unchanged, digest, balance, window) | Yes |
| **Effect** | The target cannot transfer, receive a transfer, burn, approve or be minted to; it can still be credited as a seizure or sweep destination | Balance moves to the destination; supply unchanged | Balance and total supply decrease | Contract residue moves to the destination |
| **Registry check** | Not consulted | Not consulted | Not consulted | Not consulted |
| **Events** | `account_frozen`, `account_unfrozen` | `seizure_executed` | `recovery_executed` (`burn`) | `recovery_executed` (`sweep`) |
| **Tests** | `test_propose_freeze_and_approve`, `test_cannot_freeze_admin`, `test_frozen_account_cannot_transfer`, `test_frozen_account_cannot_receive_transfer`, `test_frozen_transfer_after_unfreeze_works` | `test_seizure_requires_frozen_target`, `test_seizure_destination_cannot_be_target`, `test_seizure_exceeds_balance`, `test_propose_seizure_and_approve`, `test_seizure_full_balance` | `test_recovery_requires_the_whole_threshold`, `test_recovery_before_the_timelock_is_refused`, `test_recovery_approval_rejected_after_expiry`, `test_recovery_executes_exactly_once`, `test_recovery_burn_is_exempt_from_compliance`, `test_recovery_burn_while_paused` | `test_sweep_destination_cannot_be_the_contract`, `test_sweep_residue_executes_with_threshold_and_event` |
| **Console** | Governance panel, freeze | Governance panel, seizure | Governance panel, recovery | Governance panel, recovery |

**Why seizure and recovery skip the registry.** An intervention has to work on a holder who is no longer compliant, for example after a certificate was revoked. Their authority therefore comes from the committee threshold and not from the registry, and neither validates its destination on-chain. Seizure also does not consult the pause flag (read from the code; no dedicated test pins it). These are deliberate choices and are listed in [known limits](#known-limits).

**Freeze is not revocation.** The issuer can revoke or suspend a wallet's certificate in the registry, which stops every movement at the next ledger without a committee vote and without moving funds. Freezing, seizing and recovering are the committee's tools; revoking is the issuer's tool.

### Tailoring to an entity

The intervention rules are parameters of a deployment, not a fixed policy. A regulated entity can ask for:

- **Committee and threshold**: from 3 to 10 administrators and any threshold up to their number, chosen per asset at deployment. Each administrator is an independent key, so the roles an entity needs (for example compliance officer, legal counsel, custodian) map to separate signers.
- **Delays and windows**: the 72 h timelock and the 7-day proposal validity are values of the contract.
- **Who must approve what**: for instance an additional issuer or authority approval on seizures, or a timelock on freezes.
- **Destination policy**: for instance requiring the seizure destination to hold a valid certificate or to belong to an allowlist.
- **Compliance rules in the registry**: required level, validity period, restricted countries and trusted issuers.

Today every committee member is equivalent, and these parameters are changes to the contract, not runtime switches. A tailored deployment therefore has its own WASM and its own review.

How to run each operation, with commands, is in [Operating a regulated issuance](#operating-a-regulated-issuance).

---

## The platform layer

The contracts are usable without the platform, but the platform is what deploys them, runs KYC, issues quotes and reconciles purchases. Each part below points to the document that specifies it.

### Contract deployment

The deploy route starts a **claim-based, idempotent** deployment: one claim per project, a deterministic contract id, the order-signing key generated into Vault with compare-and-swap storage, and a post-deploy check of the contract id and WASM hash. State is a read-only projection; no route accepts a state value.

| State | Meaning |
|---|---|
| `0` not deployed | No deployment attempted |
| `1` legacy | Value no route assigns any more; kept so old rows still read |
| `2` deployed | A contract id is recorded |
| `3` deploying | A claim is held |
| `4` failed | Last attempt failed; reason recorded; evidence kept |

The order-signing key is generated into Vault once, before the contract exists, and is never rotated by a deployment. Never write a new value over an existing project signer secret: the contract still verifies against the key it was constructed with. Rotation is a governed change (`propose_signer_rotation`, `approve_signer_rotation`, `execute_signer_rotation`, M-of-N plus 72 h), driven from `stellar_contracts/scripts/set-signer-key.sh` or the console.

A failed deployment is reconciled by [`process/reconcile_deployments.py`](apitokenStellar/process/reconcile_deployments.py) without creating a second contract. Full lifecycle and recovery runbook: [`docs/deployment-lifecycle.md`](docs/deployment-lifecycle.md).

### Purchases: two flows

**Crypto self-service** (`user_mint_with_token`). The order is created, the platform signs a single-use quote, and the investor's wallet submits the mint. The backend then verifies the invocation on-chain.

```
created --signed quote--> submitted --verified, on-chain SUCCESS--> confirmed
                                  \--verified, on-chain FAILED---> failed
```

A quote is single use and expires (900 s by default, 3,600 s at most; the window covers the two wallet prompts a crypto purchase needs). It is consumed in the same transaction that signs it, so a replayed quote id cannot authorize a second mint.

**Fiat custodial** (`user_mint`). The investor creates an order and uploads proof of the transfer; an administrator reviews it and approves; the platform mints to the project's treasury and records the investor's custodial position. **Delivery** is a separate step: an administrator delivers the position and the platform signs a token `transfer` from the treasury to the wallet the investor has bound at that moment, after re-checking the binding and the on-chain compliance of the recipient. Delivery is idempotent per `Idempotency-Key`, records its transaction hash with a per-network uniqueness constraint and only then moves the balance from available to delivered. A delivery whose on-chain outcome is unknown stays in `delivering` for manual reconciliation instead of being retried blindly (a known residual risk, recorded in [`docs/security-traceability.md`](docs/security-traceability.md)).

```
pending_payment --proof + admin approval--> approved --signed mint--> confirmed --admin delivery--> delivered
        \--admin reject--> rejected
```

The order snapshots amount, unit price, total, payment token, treasury, network, wallet, phase and country, so an approval never re-reads a moving price. Approval is a conditional update, so two concurrent approvals cannot both win.

Endpoints, states, reconciliation and exit codes: [`docs/purchase-flow.md`](docs/purchase-flow.md).

### Wallet binding

An investor's wallet is their financial identity: KYC derives from it, purchases are charged to it and signed mints are verified against it. The investor proves control with a signed challenge (single use, 5-minute lifetime), either as a SEP-53 message signature, which is what browser wallets such as Freighter produce, or as a raw Ed25519 signature for scripts; a bad signature answers `422`, never `401`. Support staff never edit a wallet. One active wallet per account and one account per wallet, with an append-only history. See [`docs/wallet-binding.md`](docs/wallet-binding.md).

### KYC and personal data

KYC documents are encrypted at rest (fail-closed if the key is missing), served by short-lived signed download URLs, and every access is audited. The chain holds only the certificate. See [`docs/kyc-protection.md`](docs/kyc-protection.md), [`docs/data-handling.md`](docs/data-handling.md) and [`docs/log-retention.md`](docs/log-retention.md).

### Access control

Roles are exact: administrators cannot call investor-only routes. Administrative routes are scoped per project through an `admin_invest_scope` table, and a superadmin tier covers cross-project operations. See [`docs/access-control.md`](docs/access-control.md), [`docs/session-lifecycle.md`](docs/session-lifecycle.md) and [`docs/rate-limits.md`](docs/rate-limits.md).

### Sessions, secrets and environments

| Concern | Behaviour | Reference |
|---|---|---|
| Access token | In memory only, 10 minutes by default | [`docs/session-lifecycle.md`](docs/session-lifecycle.md) |
| Refresh | `eara_refresh` HttpOnly cookie, rotated server-side; reuse revokes the whole family | same |
| CSRF | `eara_csrf` cookie plus `X-CSRF-Token` on refresh and logout | same |
| CORS | `CORS_ALLOWED_ORIGINS`: exact list, no wildcard; empty outside development means no cross-origin | [`apitokenStellar/README.md`](apitokenStellar/README.md) |
| Signing keys | Vault only: platform deploy and compliance keys, and per project signer and treasury. On the purchase path a missing secret is `409` and an unreachable Vault `503`; on the deploy path both answer `503` | [`docs/environments.md`](docs/environments.md) |
| Schema | Alembic owns it; the API refuses a stale revision | [Migrations](#migrations) |
| Throttling | Per account and per IP, `429` with `Retry-After`; Redis in production, fail closed | [`docs/rate-limits.md`](docs/rate-limits.md) |
| KYC documents | Envelope-encrypted with a Vault Transit key, short-lived signed URLs, audited reads | [`docs/kyc-protection.md`](docs/kyc-protection.md) |

Roles are re-read from the database on every request. An out-of-scope resource answers `404`, never `403`, so a response cannot confirm that it exists. Forbidden defaults and the startup checklist: [`docs/environments.md`](docs/environments.md). Production container posture: [`docs/production-containers.md`](docs/production-containers.md).

---

## Operating a regulated issuance

This section describes how an issuer operates a tokenized asset with the suite: who holds which key, how each operation is run today, and what the platform does not yet provide. It explains the operating model the contracts are built for. It is not legal advice, and which approvals, thresholds and controls a given offering needs is for the issuer and its advisers to decide; the contracts make those decisions enforceable and auditable.

### Roles and keys

| Role | Holds | What it can do | What it cannot do |
|---|---|---|---|
| **Contract administrators** (committee) | One key each, held by distinct people | Propose and approve governed changes on the token and the registry | Act alone once the threshold is above 1 |
| **Compliance issuer** (the platform) | One key, in Vault | Write, suspend and revoke compliance certificates | Add itself as an issuer, change the committee, move tokens (on the governed registry; the earlier testnet registry has one administrator who is also a trusted issuer, and this repository does not confirm which key holds that seat) |
| **Order signer** (the platform) | One Ed25519 key per asset, in Vault | Sign purchase quotes that authorize a mint | Mint without a quote; change its own key |
| **Treasury / relayer** | One account per asset, in Vault | Receive custodial mints and pay their fees | Be credited by an administrator mint (there is none) |
| **Deployer** (the platform) | One key, in Vault | Pay the fees of uploading and creating a contract | Keep any authority over the contract it created |
| **Investor** | Their own wallet (Freighter) | Buy tokens, hold and transfer them while compliant | Hold or move tokens without a valid certificate |

The deploy key and the compliance key are different on purpose, so a leak on the deployment path does not hand over compliance authority. The recommended administrator profile is five administrators, threshold three, five distinct people with one key each on separate devices. A threshold of 1 is accepted by the constructor but removes the guarantee that one person cannot act alone. The key-rotation steps are in [`docs/pre-mainnet-key-rotation.md`](docs/pre-mainnet-key-rotation.md).

### How to sign

Every governance signature is made by an administrator's own wallet, in one of two ways:

- **Admin console.** Open a project's governance view, or the registry panel. Connect Freighter with an administrator account. The console shows each active proposal, rebuilds its digest from the displayed values, compares it with the contract's, and only then asks the wallet to sign.
- **Stellar CLI.** The scripts in [`stellar_contracts/scripts/`](stellar_contracts/scripts/) drive the flows that most often need it, always reading the digest back from the contract:

  | Script | Flow |
  |---|---|
  | `deploy-compliant-id.sh deploy \| upgrade \| info` | Registry deployment, upgrade, state |
  | `deploy.sh deploy \| upgrade \| info` | Token deployment, upgrade proposal, state |
  | `set-issuer.sh propose \| approve \| execute \| status` | Trusted issuers |
  | `set-signer-key.sh propose \| approve \| execute \| status` | Order-signing key |
  | `upgrade-lunarxy-token.sh` | Build and upload a new WASM, print its hash |

  Any other operation can be invoked directly. For example, a freeze:

  ```bash
  TOKEN=C...   # the asset's contract id

  # 1. An administrator proposes a freeze
  stellar contract invoke --id $TOKEN --network testnet --source-account admin1 -- \
    propose_freeze --proposer <ADMIN1_G_ADDRESS> --target <ACCOUNT_G_ADDRESS>

  # 2. A second administrator reads the digest from the contract, never from the proposer
  stellar contract invoke --id $TOKEN --network testnet --source-account admin2 -- \
    get_freeze_proposal_hash

  # 3. ...and approves with that digest; at the threshold the freeze applies
  stellar contract invoke --id $TOKEN --network testnet --source-account admin2 -- \
    approve_freeze_proposal --approver <ADMIN2_G_ADDRESS> --proposal_hash <DIGEST>
  ```

The contract never trusts the signer's screen: the digest in step 3 must match the one it recomputes from stored state.

### Lifecycle of an asset

**1. Set up**

> **Registry in this repository versus the testnet default.** The steps below describe the governed registry in `stellar_contracts/contracts/compliant-id`. The backend, on testnet, is wired to one shared registry instance (see [Environments](#environments)) that predates that governance: a single administrator manages its trusted issuers directly, so steps 1 and 2 do not apply to it. Pointing the backend at a different registry is a reviewed code change in `apitokenStellar/config.py`, not an environment setting.

1. Deploy the registry once per environment (`deploy-compliant-id.sh deploy`) with its committee of 3 to 5 administrators.
2. Trust the platform issuer: open an issuer proposal (`set-issuer.sh propose`), approve it to the threshold, wait 72 hours, execute. Until then, KYC approvals fail closed.
3. Create the project and its sale phase in the admin panel.
4. Deploy the token from the project view, giving the administrators and the threshold. The backend creates the project's treasury account and order-signing key in Vault and passes the registry, the signing public key and the payment allowlist in the constructor, so the token is configured on creation.
5. Fund the treasury with XLM so it can pay fees. On testnet, `scripts/fund-treasury.sh <project_id>` creates a missing account with Friendbot and verifies it; it never touches an account that already exists. An unfunded treasury makes orders fail with an explicit `409` that names the account.
6. For fiat sales, certify the project's treasury (relayer) account in CompliantID, as any other holder: it is the account `user_mint` credits and the sender of every delivery.
7. Optional: change the registry, the signing key or the payment allowlist later. Each is a committee proposal (`propose_compliance_registry`, signer rotation with `set-signer-key.sh`, `propose_add_payment_token`) with the timelocks described in [Governance](#eara-secure-custodian-multisign-governance).

A fresh token is therefore usable as soon as its treasury is funded. The fail-closed behaviour still applies when the registry is missing, paused or unreachable, and to a token upgraded from an older revision that has no registry stored: it refuses every transfer and mint with the panic `compliance registry not configured`, which the backend surfaces as a failed transaction, not as a compliance verdict.

**2. Onboard and sell**

1. The investor registers, binds their wallet with a signed challenge and submits KYC.
2. After review, the admin approves the KYC. The platform, acting as trusted issuer, writes a certificate for the wallet and the investor's country. The database flag is only a cache.
3. The investor requests a purchase, by the crypto flow or the fiat flow described in [the platform layer](#the-platform-layer).
4. The contract checks the credited account's certificate (the investor's in the crypto flow, the custody account's in the fiat flow), the signature, the nonce and expiry, the supply cap and, for crypto purchases, the payment, then credits the tokens.
5. The platform confirms the transaction on-chain before marking the order complete.

**3. Run**

| Situation | Action |
|---|---|
| An investor's verification lapses or is withdrawn | Revoke or suspend the certificate. Their tokens can no longer move. The issuer holds that authority, so no committee vote is needed. |
| An investor must be re-admitted | Write a new certificate. |
| An account must be stopped | Freeze it (`propose_freeze`, approve to threshold). |
| Frozen funds must be moved by order of an authority | Seize from the frozen account to a named destination (`propose_seizure`). |
| A wallet's balance must be destroyed, or a balance sits at the contract's own address | Recovery burn destroys a wallet's balance; recovery sweep moves out a balance that ended up at the contract's own address (`propose_recovery_burn`, `propose_sweep`), timelocked 72 h. Neither is blocked by the registry. Giving the holder their position back requires a new signed issuance. |
| Emergency | Any administrator pauses the token. Resuming needs the threshold. |
| An administrator key is lost or compromised | Rotate or replace it through the committee. Proposals open at that moment become stale, and a removed proposer can no longer cancel them, so cancel open proposals first (see known limit 8). |
| The order-signing key is compromised | Rotate it with the timelocked proposal; pause the token meanwhile. |
| A trusted issuer is compromised | Remove it by governed issuer change; its certificates stop counting. |
| A purchase needs to be re-checked | Run the reconciliation described in [`docs/purchase-flow.md`](docs/purchase-flow.md). |
| A wallet changes hands | Rebind through the signed challenge; see [`docs/wallet-binding.md`](docs/wallet-binding.md). |

**4. Change the system.** Code upgrades for both contracts need the threshold, the WASM hash fixed in the proposal and a 72-hour timelock: upload with `deploy.sh upgrade` (token) or `deploy-compliant-id.sh upgrade` (registry), approve to the threshold, wait, execute.

### What the platform does not do yet

The operating model is complete at the contract level. What the platform does not yet provide is a dedicated module to run governance as a team:

- a registry of **who each administrator wallet belongs to** (the contracts know addresses, not people);
- **notifications** to administrators when a proposal needs their approval;
- **signing requests** delivered to a wallet (for example SEP-7 links) instead of the administrator opening the console;
- a **history view** of governance activity across assets.

Until then, the committee coordinates out of band and each administrator signs from the console or the CLI. The audit trail is on-chain regardless: every proposal, approval, execution and cancellation emits an event. These items are on the [roadmap](#roadmap).

### Operational checklist

- [ ] Committee of five distinct people, threshold three, keys on separate devices.
- [ ] Platform issuer trusted on the registry before any KYC approval.
- [ ] Token configured (signer, registry, payment token) before the sale opens.
- [ ] Custody (relayer) account certified in CompliantID before any fiat sale.
- [ ] Open proposals cancelled before an administrator is removed.
- [ ] Relayer account funded with XLM.
- [ ] Reconciliation run after deployments and after incidents.
- [ ] Key-rotation checklist completed before any mainnet use ([`docs/pre-mainnet-key-rotation.md`](docs/pre-mainnet-key-rotation.md)).

---

## Built for regulated issuance

This table maps each control to the mechanism and the test that pins it. It describes what the software does; it is not legal advice and it does not by itself make an offering compliant with any particular regime.

| Control | Mechanism | Test |
|---|---|---|
| Only verified investors can receive tokens | Registry check on every holder-initiated movement and on both mint paths | `test_transfer_to_non_compliant_refused`, `test_mint_to_non_compliant_refused` |
| Compliance is fail-closed | Missing, paused or unreachable registry denies | `test_registry_not_configured_denies_movement`, `test_registry_unreachable_denies_movement`, `test_registry_pause_blocks_token_movement` |
| Revocation is immediate | Per-subject epoch | `test_epoch_advance_invalidates_certificates` |
| A compromised issuer can be removed | Governed issuer change; removed issuer's certificates stop counting | `test_removed_issuer_certificate_ignored` |
| No single person can change the registry's issuers or committee (threshold above 1) | M-of-N with timelock | `test_issuer_change_timelocked` (issuers), `test_single_admin_cannot_change_registry` (committee), CompliantID |
| No administrator can inflate supply | No admin mint; signed quotes only | `test_admin_mint_unavailable`, `test_supply_cap_enforced_on_signed_mint` |
| Order-signing key changes are governed | Timelocked rotation | `test_signer_rotation_single_admin_refused` |
| Approvals match what was reviewed | Digest binding | `test_registry_change_approval_binds_to_the_digest`, `test_proposal_hash_mismatch_rejected` |
| Contract upgrades are reviewed | Timelock and WASM-hash binding | `test_upgrade_is_timelocked_and_hash_bound` (CompliantID; the token's upgrade is built the same way and has its own tests) |
| Digests agree between contract and console | Shared golden vectors | `test_golden_proposal_digests`, `governanceGuard.test.ts` |

### Known limits

Stated so nobody reads more into the controls than is there ([`docs/compliance-model.md`](docs/compliance-model.md) §7):

1. Restricted-country changes need one administrator and are not timelocked. Rotating the committee is the mitigation.
2. A committee at threshold 1 is accepted by the constructor and is one person's signature; the timelock is a delay, not a second reviewer.
3. The token's minimum compliance level is compiled in (`MIN_COMPLIANCE_LEVEL = 1`); raising it requires an upgrade.
4. Ordinary burns are registry-gated, but committee recovery and seizure are deliberately not, and neither validates its destination on-chain. Seizure also works while the token is paused.
5. The registry-address probe checks that the address answers `is_compliant`, not that it is the registry intended; the digest and the committee review are the controls against a wrong-but-live address.
6. The token does not consult the restricted-country list; it only asks the registry whether the wallet is compliant. The country restriction is applied by the platform when it authorizes a purchase.
7. In the fiat flow the contract validates the custody account, not the investor; the investor's certificate is checked by the platform before it signs.
8. Cancelling a proposal needs a current administrator who is also its proposer. If its proposer is removed, nobody can cancel it, and in the families that do not replace an expired proposal the slot stays occupied until that address is added back: on the token, administrators, threshold, unpause, freeze, seizure and payment tokens (a stuck unpause proposal leaves a paused token paused); on CompliantID, administrators, rotation, pause and upgrade. Cancel open proposals before removing an administrator or rotating the committee. (Read from the code; not yet covered by a test.)
9. The 7-day validity of a timelocked proposal runs from its creation, which leaves about 4 days to execute after the 72 h timelock.
10. Mainnet is fail-closed and not ready ([`docs/stellar-network.md`](docs/stellar-network.md)).

---

## Repository structure

```
.
├── stellar_contracts/            Soroban contracts (Rust workspace)
│   ├── contracts/compliant-id/   CompliantID registry
│   ├── contracts/lunarxy-token/  Regulated token
│   ├── contracts/simple-token/   Test fixture, excluded from production deployment
│   └── scripts/                  deploy, upgrade, issuer and signer helpers
├── apitokenStellar/              FastAPI backend (Soroban integration, KYC, orders)
│   ├── api/v1/                   endpoints, services, models
│   ├── blockchain/stellar/       deploy, mint preimage, keypairs, network
│   ├── vault/                    Vault client
│   ├── process/                  reconciliation jobs
│   └── tests/
├── superWebAdminStellar/         Admin panel (Vue 3)
├── superWebStellar/              Investor app (Vue 3)
├── docker/ , docker-compose.yml  Local stack
├── Makefile                      make verify and its sub-targets
└── docs/                         Specifications and operations (see index below)
```

The two frontends started from the same codebase and have diverged: about 60% of the files they have in common are identical, so a change that applies to both has to be checked in both.

---

## Quick start

Everything below runs from a module directory; there is no root build or workspace. `make verify` at the root runs the checks of all modules.

### Prerequisites

| Tool | Needed for | Check |
|---|---|---|
| Docker Engine and Compose v2 | the whole local stack | `docker compose version` |
| Rust with the pinned toolchain | `cargo test`, contract builds (installs itself through `rustup` from `stellar_contracts/rust-toolchain.toml`) | `cd stellar_contracts && cargo --version` |
| [Stellar CLI](https://developers.stellar.org/docs/tools/cli) | contract reads, deploy and governance scripts | `stellar --version` |
| Python 3.10 and [uv](https://docs.astral.sh/uv/) | backend, migrations, jobs | `uv --version` |
| Node 18 to 22 and yarn | a fresh `node_modules` for either frontend (the Vue CLI rejects Node 23 and later) | `node -v` |

```bash
git clone <url of this repository>
cd Eara-Stellar-Suite
```

### Contracts: build and test

```bash
cd stellar_contracts
cargo test --workspace           # 296 tests: 72 compliant-id, 213 token contract, 11 simple-token
stellar contract build
```

### Full local stack

The stack runs MySQL, Vault, the API and both frontends. It is a development convenience, not a deployment path.

**1. Provide the environment file.** Compose interpolates **seven mandatory values** and accepts no defaults. Keep them in a file outside the repository with mode `600`, and do not create a `.env` at the repository root (Compose would read it silently):

```bash
export ENVF="$HOME/.config/eara/testnet.env"
stat -c '%a %U:%G %n' "$ENVF"          # expect 600 (macOS: stat -f '%Lp %Su:%Sg %N' "$ENVF")
```

| Variable | Used for |
|---|---|
| `MYSQL_ROOT_PASSWORD` | MySQL container and one-time user provisioning |
| `MYSQL_APP_PASSWORD` | the DML-only application user (`eara_app`) |
| `MYSQL_MIGRATE_PASSWORD` | the DDL-only migration user (`eara_migrate`) |
| `JWT_SECRET_KEY` | session tokens (`openssl rand -hex 32`) |
| `VAULT_DEV_TOKEN` | the API's scoped Vault token id |
| `ADMIN_USER` | one-time back-office bootstrap |
| `ADMIN_PASSWORD` | one-time back-office bootstrap (12 characters or more) |

Optional and production-only variables, and the defaults the stack refuses to accept, are in [`docs/environments.md`](docs/environments.md). Validate the model before starting anything:

```bash
docker compose --env-file "$ENVF" config --quiet && echo "compose model OK"
```

**2. Start it.**

```bash
docker compose --env-file "$ENVF" up -d --build    # first run, or after a dependency or Dockerfile change
docker compose --env-file "$ENVF" up -d            # later runs
```

`up` does not rebuild: after editing `pyproject.toml`, `uv.lock`, a `package.json`, a `yarn.lock` or a Dockerfile, run it again with `--build`. The first image build compiles the token WASM and takes 15 to 25 minutes; later boots take 1 to 3. The image keeps the compiled WASM where the deploy service finds it, so no host build is needed. Startup is ordered and finishes unattended:

```
mysql (healthy)
  └─ api-migrate   alembic upgrade head, as the DDL user
       └─ api-init  first back-office administrator (there is no admin registration endpoint)
            └─ api-seed   demo projects, including the governance demos
                 └─ vault-seed   per-project signer and treasury keys, platform keys
                      └─ api      re-checks the schema revision at import
                           └─ admin, investor
```

If `api-migrate` exits non-zero the API refuses to start: it never serves a stale schema.

**3. Check it.** `docker compose --env-file "$ENVF" ps` should show `Up (healthy)` for `mysql`, `api` and `vault`, plain `Up` for `admin` and `investor`, and `Exited (0)` for the four one-shot jobs.

| Service | Address | Notes |
|---|---|---|
| Admin panel | `http://127.0.0.1:8081/earastellaradmin/` | sign in with `ADMIN_USER` and `ADMIN_PASSWORD` |
| Investor app | `http://127.0.0.1:8082/earastellarapp/` | |
| API | `http://127.0.0.1:8123` | `/docs` is served but intentionally empty |
| MySQL | `127.0.0.1:3307` | the application user has no DDL rights |
| Vault | `127.0.0.1:8200` | server mode, file storage, loopback only |

Browse both apps at `127.0.0.1`, not `localhost`: the API address is compiled into the apps at build time and mixing host names makes cookie and CORS behaviour look broken.

**Reset.** `docker compose --env-file "$ENVF" down` stops the stack and keeps the data. Adding `-v` also drops the database, the Vault data and the `node_modules` volumes. Dropping Vault regenerates the signing keys, so a contract on testnet that already registered a signer stops verifying signed mints; to keep Vault, drop only the database volume.

**Without Docker** (backend only):

```bash
cd apitokenStellar
cp .env.example .env              # SQLALCHEMY_DATABASE_URL and JWT_SECRET_KEY are required at import
uv sync
uv run alembic upgrade head       # run as the DDL user, or with DDL grants
uv run uvicorn main:app --reload
```

### Migrations

Alembic owns the schema and the application never creates or alters tables. At import the backend compares the database revision with the packaged head and refuses to start on a mismatch. Two MySQL users make the boundary real: `eara_app` (`SELECT`, `INSERT`, `UPDATE`, `DELETE`) for the API and the seed jobs, and `eara_migrate` (DDL and DML) for `api-migrate` only. Running `alembic upgrade head` as `eara_app` fails with `CREATE command denied`, which is the expected result. Revision rules specific to MySQL are in [`apitokenStellar/README.md`](apitokenStellar/README.md).

### Deploy a project contract

Deployment is an **admin panel action**, not a shell script: the backend uploads the WASM, creates the instance, derives everything the client must not control and records the evidence. The sequence is in [Lifecycle of an asset](#lifecycle-of-an-asset) and the eight constructor arguments are in [Deployment model](#deployment-model). The same call over HTTP, as an administrator with scope on the project:

```bash
curl -sS -X POST "$API/v1/private/invest/phases_mint/deploy_contract/$INVEST_ID" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Idempotency-Key: deploy-invest-$INVEST_ID-1" \
  -F 'admins=["GADMIN1...","GADMIN2...","GADMIN3..."]' -F threshold=2 \
  -F 'name=Demo Asset' -F symbol=DMO
```

A successful response carries `contract_address`, `signer_public_key`, `wasm_hash` and `deploy_state: 2`. Repeating the request with the same idempotency key replays the recorded result; a different key against a deployed project is `409`. To verify against the chain, run `cd apitokenStellar && uv run python -m process.reconcile_deployments`: it never deploys and never writes a contract id, and a stale claim or a WASM mismatch exits `2`.

**Deploy a standalone token with the CLI** (a demo or a rehearsal outside the backend). The registry comes first, then the token with all of its constructor values:

```bash
cd stellar_contracts

./scripts/deploy-compliant-id.sh deploy --network testnet --source admin1 \
  --admin-keys "admin1,admin2,admin3" --threshold 2

./scripts/deploy.sh deploy --network testnet --source admin1 \
  --admins "$(stellar keys address admin1),$(stellar keys address admin2),$(stellar keys address admin3)" \
  --threshold 2 --name "Example Asset" --symbol "EXA" \
  --compliance-registry C... \
  --signer-key <64-hex-ed25519-public-key> \
  --payment-tokens C...
```

`--payment-tokens` may be omitted for a fiat-only token. The script refuses fewer than 3 or more than 10 administrators, a threshold above the administrator count and a malformed signer key before it spends a fee. `--source` is a `stellar keys` profile name: keys are never accepted as arguments, and mainnet asks for a typed confirmation.

### Run a purchase on testnet

The testnet registry the backend is wired to trusts only the platform's own issuer key. Steps 1 to 3 below, and the contract tests, can be run by anyone; step 4 (writing a certificate) and therefore the purchase need that key, which Eara holds, and the recorded [demo](#demo) is the end-to-end evidence. A third party who wants the whole flow under its own control must deploy its own registry and change `apitokenStellar/config.py` as described above.

With the stack up and an administrator signed in:

1. Deploy a project from the admin panel, with a threshold of 2 or more.
2. Fund its treasury: `scripts/fund-treasury.sh <project_id> --dry-run` resolves the address and reports; without `--dry-run` it creates a missing account with Friendbot and verifies it. It is testnet only, never touches an account that exists, and exits `3` when an existing account holds too little XLM.
3. Create a sale phase with a price and a quota, and configure the project's payment token.
4. As an investor, bind a wallet and complete KYC. After the administrator approves, the platform writes the certificate on chain.
5. Buy through the crypto flow, with Freighter signing `user_mint_with_token`, or through the fiat flow, where an administrator approves the order and then delivers it. Both are described in [Purchases: two flows](#purchases-two-flows).

The formal rehearsal, with its evidence and acceptance criteria, is [`docs/testnet-rehearsal.md`](docs/testnet-rehearsal.md).

### Environments

| | Development | Testnet | Mainnet |
|---|---|---|---|
| Network selector | `STELLAR_NETWORK=testnet` (default) | `testnet` | `mainnet` |
| RPC and registry | defaults for the selected network | defaults for the selected network | **both required, no defaults** |
| Status | works | target environment | **not ready** |

Mainnet is fail-closed on purpose: the Stellar Development Foundation publishes no mainnet Soroban RPC endpoint, so the backend refuses to start on mainnet without an explicit `STELLAR_RPC_URL` and `COMPLIANT_ID_CONTRACT_ID`, or when either carries a testnet value. The pre-mainnet checklist is [`docs/pre-mainnet-key-rotation.md`](docs/pre-mainnet-key-rotation.md) and the network selector is documented in [`docs/stellar-network.md`](docs/stellar-network.md).

---

## Testing

| Suite | Command | Count |
|---|---|---|
| Contracts | `cd stellar_contracts && cargo test --workspace` | 296 tests, all passing: 72 `compliant-id`, 213 token contract, 11 `simple-token` |
| Backend | `cd apitokenStellar && uv run pytest` | 625 tests: 621 passing and 4 skipped because they need MySQL, Docker or an external tool that the test host lacked |
| Admin panel | `cd superWebAdminStellar && yarn lint --no-fix && yarn test` | 256 tests, all passing (governance console, investor-data rendering, CSV export, CMS sanitization, CSP policy, money, token amounts, contract explorer) |
| Investor app | `cd superWebStellar && yarn lint --no-fix && yarn test` | 229 tests, all passing (wallet binding, purchase form and confirmation, money display, assets, locale override, CSP) |
| Everything | `make verify` (`verify-contracts`, `verify-backend`, `verify-frontend`) | |
| Docker host check | `make verify-log-encryption` (read-only operations gate, run on the Docker host, not part of `verify`) | |

The counts were reproduced on a clean clone of this release: the contracts with the pinned toolchain, the backend with Python 3.10 and the frontends with Node 20 and Node 22. Lint reports warnings and no errors. The backend suite uses SQLite fixtures and replays the migration chain against a throwaway database, so it needs neither MySQL nor Vault.

How tests map to controls: the table in [Built for regulated issuance](#built-for-regulated-issuance); to security decisions: [`docs/security-test-matrix.md`](docs/security-test-matrix.md) and [`docs/security-traceability.md`](docs/security-traceability.md).

---

## Demo

A recorded walkthrough of the flow below has been delivered to the Stellar Development Foundation with this release. It runs the platform locally against Stellar testnet, with the contracts deployed on the public network.

1. Create a project and a sale phase in the admin panel.
2. Deploy the asset's contract from the project view. The constructor receives the compliance registry, the order-signing key and the payment allowlist, so the contract is ready to sell as soon as it exists.
3. As an investor, connect Freighter and buy tokens. The purchase is paid in XLM and the contract credits the investor's balance.
4. Inspect the contract and the transaction on a testnet explorer.

**Evidence on testnet.** Everything below is public and can be checked without the video.

| What | Value |
|---|---|
| Token contract | [`CAGV6VP3R5RVXYZ4KIENFSASRIHC7MSCZIFNLUW6PNFMIGS7NYKNBXBS`](https://stellar.expert/explorer/testnet/contract/CAGV6VP3R5RVXYZ4KIENFSASRIHC7MSCZIFNLUW6PNFMIGS7NYKNBXBS) |
| Contract WASM hash | `cff32afc869467b27ef28e5c7b65d6dd57042855ffb4e604c4857ce30e3707a7` |
| Purchase transaction | [`e60dcf2cac8ace116c364c18b747206e145350c56852091330ca1dc890e64489`](https://stellar.expert/explorer/testnet/tx/e60dcf2cac8ace116c364c18b747206e145350c56852091330ca1dc890e64489): 500 tokens for 4,538.4406 XLM, ledger 6179811 |
| Compliance registry used by the demo (an earlier version, see below) | [`CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC`](https://stellar.expert/explorer/testnet/contract/CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC) |

**About the registry in the demo.** The CompliantID instance the token consulted was deployed on testnet before the governance described in this README existed. It has a single administrator and manages its trusted issuers directly (its entry points are `get_admin`, `add_trusted_issuer`, `is_compliant` and the like), with no committee, proposals, pause or timelocks. The token's compliance check (`is_compliant`) is the same call against either version, so the demo shows the token consulting a registry on a real network; the registry's own governance, as described above, is exercised by the contract tests and has not been deployed in a recorded testnet run.

**The deployed code is the code in this repository.** The WASM is reproducible: building the token contract with the pinned toolchain gives exactly the hash above, which is the hash the network recorded for the contract in the demo. The contract sources are the ones the demo ran: this release changes no contract code.

```bash
cd stellar_contracts
cargo rustc --manifest-path=contracts/lunarxy-token/Cargo.toml \
  --crate-type=cdylib --target=wasm32v1-none --release
sha256sum target/wasm32v1-none/release/lunarxy_token.wasm
# cff32afc869467b27ef28e5c7b65d6dd57042855ffb4e604c4857ce30e3707a7
```

This demonstrates the tokenization engine on a real network: deployment, the sale phase, a signed purchase and the transaction on chain. The controls that the demo does not show (a purchase refused for lack of a certificate, a freeze, a seizure, a signer rotation) are covered by the automated tests mapped in [Built for regulated issuance](#built-for-regulated-issuance), and the formal rehearsal of the governance operations on testnet is still pending ([`docs/testnet-rehearsal.md`](docs/testnet-rehearsal.md)).

---

## Security and audit status

- The code was reviewed internally: a static security audit, a disposition of every medium and low finding, and a traceability matrix of the security decisions. The findings and what became of them are summarised in [`docs/security-audit-summary.md`](docs/security-audit-summary.md) ([`docs/security-test-matrix.md`](docs/security-test-matrix.md), [`docs/security-traceability.md`](docs/security-traceability.md)).
- **No independent external audit has been completed.** This release targets testnet. Mainnet deployment is gated on an independent audit and on the key-rotation checklist in [`docs/pre-mainnet-key-rotation.md`](docs/pre-mainnet-key-rotation.md).
- **Dependencies.** The release was built and tested with the versions pinned in the lock files. They should be refreshed, with a full test run and a WASM rebuild, before mainnet; see [`docs/security-audit-summary.md`](docs/security-audit-summary.md#dependency-versions).
- To report a vulnerability, write to [team@earaglobal.com](mailto:team@earaglobal.com) with "Security" in the subject. Please do not open a public issue for it.

---

## Documentation index

| Topic | Document |
|---|---|
| Compliance model, certificate, fail-closed matrix, limits | [`docs/compliance-model.md`](docs/compliance-model.md) |
| Governance console, digest layout, golden vectors | [`docs/governance-console.md`](docs/governance-console.md) |
| Deployment lifecycle and recovery runbook | [`docs/deployment-lifecycle.md`](docs/deployment-lifecycle.md) |
| Purchase flows, endpoints, reconciliation | [`docs/purchase-flow.md`](docs/purchase-flow.md) |
| Wallet binding and rebinding | [`docs/wallet-binding.md`](docs/wallet-binding.md) |
| KYC document protection | [`docs/kyc-protection.md`](docs/kyc-protection.md) |
| Access control and roles | [`docs/access-control.md`](docs/access-control.md) |
| Sessions, rate limits, uploads, sanitization | [`docs/session-lifecycle.md`](docs/session-lifecycle.md), [`docs/rate-limits.md`](docs/rate-limits.md), [`docs/uploads.md`](docs/uploads.md), [`docs/content-sanitization.md`](docs/content-sanitization.md) |
| Data handling and log retention | [`docs/data-handling.md`](docs/data-handling.md), [`docs/log-retention.md`](docs/log-retention.md) |
| Environments and secrets | [`docs/environments.md`](docs/environments.md) |
| Network selection | [`docs/stellar-network.md`](docs/stellar-network.md) |
| Production containers | [`docs/production-containers.md`](docs/production-containers.md) |
| API client conventions | [`docs/api-client-conventions.md`](docs/api-client-conventions.md) |
| Security audit summary | [`docs/security-audit-summary.md`](docs/security-audit-summary.md) |
| Security traceability and test matrix | [`docs/security-traceability.md`](docs/security-traceability.md), [`docs/security-test-matrix.md`](docs/security-test-matrix.md) |
| Pre-mainnet key rotation | [`docs/pre-mainnet-key-rotation.md`](docs/pre-mainnet-key-rotation.md) |
| Testnet rehearsal | [`docs/testnet-rehearsal.md`](docs/testnet-rehearsal.md) |
| Contract code conventions | [`stellar_contracts/AGENTS.md`](stellar_contracts/AGENTS.md) |

---

## Roadmap

- On-chain Registry & Notary: ledger-derived cap table and document notarization.
- NAV Oracle: signed valuations from authorized providers, aggregated on-chain.
- Automated payouts and virtual wallets.
- Signer operations module: identity of governance signers, notifications and signing requests (including SEP-7) on top of the existing proposal flow.
- Independent audit and mainnet.

**Standards.** The token implements the SEP-41 interface (plus `total_supply`). Issuance, seizure, sweep and recovery burn emit their own events (`user_mint`, `seizure_executed`, `recovery_executed`) and not the standard `mint`, `transfer` or `burn` events, so an indexer that follows only the standard events will not see those balance changes. Wallet ownership is proven with SEP-53 message signing (or a raw Ed25519 signature). SEP-10 web authentication and SEP-7 signing URIs are not implemented: sessions are JWT with a rotating refresh cookie, and governance signing happens in the admin console. The `approve` event uses the SDK's default data layout (named fields) while SEP-41 describes a vector of amount and expiry; no test pins this, so an indexer that depends on approval events should check it first. Changing it means a new WASM (a governed upgrade or a redeploy) and therefore a new hash, so it is left as is in this release.

---

## Contact

Eara develops tokenization infrastructure designed for regulated issuers and institutional use.

- Website: [earaglobal.com](https://earaglobal.com/)
- Email: team@earaglobal.com
- LinkedIn: [Eara Tokenization](https://linkedin.com/company/earaglobal/)

The modules are available for licensing individually.

Eara Stellar Suite is funded by a grant from the [Stellar Development Foundation](https://stellar.org/foundation).
