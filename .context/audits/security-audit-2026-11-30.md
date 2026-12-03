# Eara Stellar Suite — Security Audit Report

| Field | Value |
|---|---|
| Date | 2026-11-30 |
| Commit audited | `e048a1d` |
| Audit type | Read-only static security analysis |
| Scope | Soroban contracts, FastAPI backend, both Vue frontends, Docker/Compose/Vault/deploy scripts |
| Overall conclusion | **NOT production-ready** |

## 1. Executive summary

The repository is **not production-ready**. The most serious problems are not isolated implementation bugs; they are trust-boundary failures across the backend, contracts, and client applications. An attacker can potentially obtain tokens without paying the intended amount, submit a copied mint authorization from a different caller, receive ledger credit for an unrelated transaction, bypass phase and supply rules, or manipulate compliance status. Several financial paths also permit negative or concurrent balance claims, and deployment defaults can create administrator control when used without overrides.

The audit records **nine confirmed critical themes**, listed as `C-01` through `C-09` below. Related high-severity findings are listed separately where they represent a distinct attack surface or remediation dependency. Overlaps are explicitly mapped in Section 5 so that the same root cause is not counted or fixed repeatedly under different labels.

### Risk summary

- **Financial integrity:** Signed mint authorizations are not bound to the caller, `payment_amount` is treated as a unit price rather than a total, transaction verification accepts unrelated or replayed hashes, and multiple investment/contribution paths can record value without payment evidence. These issues can lead to uncompensated minting, false internal balances, duplicate claims, and trapped contract payments.
- **Authorization and governance:** A single administrator can invoke privileged minting or replace the signer without the advertised M-of-N process. Governance screens also have display-versus-signing races. Compliant-ID has a single immutable administrator.
- **KYC and compliance:** KYC approval grants an investor wallet global trusted-issuer authority. Wallet binding lacks ownership proof. Some KYC paths fail open or do not enforce country-aware compliance, and LunarXY does not itself enforce Compliant-ID policy on-chain.
- **Session and access control:** JWT claims are not revalidated against current account state, refresh tokens are usable as bearer access tokens, and both frontends persist tokens in `localStorage`. Compose defaults can introduce known administrator credentials and a fixed JWT configuration.
- **XSS and sensitive-data handling:** Investor-controlled profile data reaches an administrator view through raw HTML/jQuery rendering. CMS and KYC HTML is rendered with `v-html`. Logs capture authorization headers and sensitive bodies. The backend image build can include `.env`, logs, and upload directories.
- **Secrets and infrastructure:** Vault uses a shared root token persisted on disk, MySQL uses root/default credentials in Compose, migrations are not operational, and network settings can mix mainnet and testnet components.

No real funds, user data, services, or on-chain state were exercised during this audit. The findings are static and must be validated with focused tests before and after remediation.

## 2. Scope, methodology, and limitations

### 2.1 Scope

The review covered:

- `stellar_contracts/contracts/compliant-id/`
- `stellar_contracts/contracts/lunarxy-token/`
- `stellar_contracts/contracts/simple-token/`
- `apitokenStellar/` — FastAPI application, Stellar integration, models, Vault client, Docker seed/support scripts, and Alembic configuration
- `superWebAdminStellar/` — administrator Vue application
- `superWebStellar/` — investor Vue application
- Root `docker-compose.yml`, `docker/backend.Dockerfile`, `docker/frontend.Dockerfile`, and `docker/vault/entrypoint.sh`

### 2.2 Methodology

1. Performed a read-only static review of the full repository at commit `e048a1d`.
2. Traced security-sensitive flows across client, API, database, Vault, Horizon/Soroban RPC, and contract boundaries.
3. Compared client-supplied values with backend validation and on-chain verification.
4. Reviewed authorization helpers, JWT lifecycle, wallet ownership, KYC synchronization, payment evidence, nonce handling, proposal execution, deployment state, and secret handling.
5. Recorded exact source references for critical and high findings.
6. Deduplicated overlapping symptoms while preserving distinct root causes and remediation tasks.
7. Identified positive controls observed in source.
8. Classified remaining items as initial medium/low static observations unless independently revalidated.

No `.codegraph/` index or Engram context was available. The audit did not use network requests, access secret values, run builds or tests, start services, perform runtime exploitation, or validate behavior on-chain.

### 2.3 Limitations

- Findings reflect commit `e048a1d`; later changes may alter line numbers or behavior.
- Static analysis cannot prove exploitability in a specific deployment, especially where configuration, wallet control, chain state, or administrator behavior is a precondition.
- No dynamic exploitation, transaction submission, contract deployment, fuzzing, load testing, or browser exploitation was performed.
- No real KYC documents or PII uploads were found. Image exposure of `.env` and logs is confirmed; exposure of real PII is unconfirmed.
- The validation matrix distinguishes findings independently revalidated during the audit from items retained as static leads.
- No aggregate counts are asserted beyond the nine critical themes supplied by the audit record.

## 3. Severity and status definitions

| Label | Meaning |
|---|---|
| Critical | Direct path to financial loss/inflation, administrator-equivalent control, or systemic compliance failure. |
| High | Serious exploit or sensitive-data exposure, often requiring a specific precondition or user interaction. |
| Medium | Meaningful weakness that should be remediated but has narrower impact or additional prerequisites. |
| Low | Hardening or maintainability issue with limited direct security impact. |
| Confirmed | The defective code path or configuration was identified in static evidence. Deployment impact may still depend on configuration. |
| Conditional | Impact depends on policy, compromise of another component, or a deployment assumption. |

## 4. Critical findings

### C-01 — Signed mint authorization is not bound to the caller

- **Severity:** Critical
- **Status:** Confirmed
- **Affected components:** LunarXY contract, backend signature generation, investor self-submit flow

**Evidence**

- `stellar_contracts/contracts/lunarxy-token/src/contract.rs:338-347` — `user_mint` authenticates the submitting caller.
- `stellar_contracts/contracts/lunarxy-token/src/contract.rs:360-401` — the signed message covers amount, price, nonce, UID, and contract, but not the caller.
- `stellar_contracts/contracts/lunarxy-token/src/contract.rs:403-412` — the contract increments the caller's nonce and credits that same caller.
- `stellar_contracts/contracts/lunarxy-token/src/contract.rs:433-528` — `user_mint_with_token` repeats the same defect.
- `stellar_contracts/contracts/lunarxy-token/src/storage_types.rs:44-46` — nonce state is per `Address`.
- `apitokenStellar/blockchain/nft_utils.py:241-252,270-295` — backend custodial relayer signature path.
- `apitokenStellar/api/v1/endpoints/private/tokens.py:79-81,193-201` — backend self-submit signature path.
- `superWebStellar/src/services/stellar/StellarService.ts:233,299-315` — investor client submits the signed mint.
- `stellar_contracts/contracts/lunarxy-token/src/contract.rs:403-406,505-508` — nonce TTL is not extended after use, permitting delayed replay after archival/restoration.

**Attack/impact scenario**

A valid signature is visible to the submitting client or otherwise disclosed. Because the signature does not bind the intended caller, an attacker can submit the same authorization using the attacker's own address and nonce state. `caller.require_auth()` proves control of the attacker's address, not that the signature was issued for that address. The contract then credits the attacker. A nonce that is archived and later restored can also permit delayed replay if its TTL is not extended.

**Remediation**

- Include `caller.to_xdr()` in the signed preimage.
- Add a versioned, domain-separated preimage containing the function name and Stellar network passphrase/network identifier.
- Bind the order/quote identifier, phase, contract, payment token, amount, unit price, total payment, UID, and nonce.
- Extend the nonce entry TTL when it is read and updated, and define an explicit archival/replay policy.
- Ensure the backend only returns self-submit signatures for the authenticated user's bound wallet.
- Add cross-caller rejection tests, wrong-network tests, modified-field tests, duplicate-submission tests, and TTL archival/restoration replay tests.

**Overlap:** This is the authorization defect. `H-01` is the separate policy/phase bypass on the same signed-mint path; fixing caller binding alone does not enforce phase or supply policy.

---

### C-02 — `payment_amount` is a unit price, not the total payment

- **Severity:** Critical
- **Status:** Confirmed
- **Affected components:** Backend token issuance, investor payment flow, LunarXY contract

**Evidence**

- `apitokenStellar/api/v1/endpoints/private/tokens.py:152-156,193-201,209-216` — the backend signs and processes `payment_amount`.
- `superWebStellar/src/services/stellar/StellarService.ts:242,273-282,299-315` — the client uses the value as the transfer amount and mint input.
- `stellar_contracts/contracts/lunarxy-token/src/contract.rs:510-528` — `user_mint_with_token` transfers `payment_amount` and mints `amount`.

**Attack/impact scenario**

If one token costs one unit of the payment asset and the investor requests `N` tokens, the flow can transfer only one unit while minting `N` tokens. The signature and contract both treat the unit price as if it were the total consideration.

**Remediation**

- Compute the signed total with exact `Decimal` arithmetic: `unit_price * amount`.
- Reject `amount <= 0`, non-finite values, excessive precision, and amounts outside contract/backend limits.
- Bind the quote ID, phase ID, unit price, total payment, token decimals, and expiry in the signed message.
- Make the contract and backend independently verify the expected total for the requested mint amount.
- Add zero, one, multi-token, rounding, maximum-supply, and decimal-boundary tests.

**Overlap:** `C-01` concerns who may use the signature; `C-02` concerns whether the signed economic value is correct. Both must be fixed before signed minting is safe.

---

### C-03 — `check_transaction` accepts unrelated or replayed hashes and creates false ledger credit

- **Severity:** Critical
- **Status:** Confirmed
- **Affected components:** Backend transaction verification, investment records, user wallet ledger

**Evidence**

- `apitokenStellar/blockchain/stellar/stellar_utils.py:431-446` — transaction acceptance primarily checks successful status and amount.
- `apitokenStellar/blockchain/stellar/stellar_utils.py:267-307` — event validation checks the event topic name without binding the full event payload.
- `apitokenStellar/api/v1/endpoints/private/tokens.py:259-287` — accepted hashes credit `current_user` and the received investment.
- `apitokenStellar/api/v1/models/models_user.py:207` — transaction hash is not unique.

**Attack/impact scenario**

A user can submit a successful but unrelated transaction, an event with a matching topic, or a previously consumed hash. The backend can then create an internal investment or wallet credit that is not backed by the intended payment. Replaying the same hash can duplicate credit.

**Remediation**

- Validate the configured network, destination contract ID, invoked function, event name and full decoded payload, caller, UID, investment ID, phase, payment token, and expected amount.
- Require evidence of the intended payment/mint operation, not merely a successful transaction containing an amount.
- Enforce a database uniqueness constraint on `(network, transaction_hash)` and use an idempotent credit operation.
- Make verification and ledger credit atomic, with a pending/submitted/confirmed state and reconciliation path.
- Add unrelated-transaction, wrong-contract, wrong-network, wrong-user, wrong-investment, duplicate-hash, and concurrent-submission tests.

**Overlap:** `H-06` is the broader idempotency/concurrency control gap. `M-01` and `M-02` concern client consent and UI confirmation; they do not replace server-side verification.

---

### C-04 — A single administrator can mint or replace the signer, bypassing M-of-N

- **Severity:** Critical
- **Status:** Confirmed
- **Affected components:** LunarXY privileged contract methods

**Evidence**

- `stellar_contracts/contracts/lunarxy-token/src/contract.rs:130-140` — `mint` requires only `require_admin`.
- `stellar_contracts/contracts/lunarxy-token/src/contract.rs:298-307` — `set_signer_key` requires only `require_admin`.
- `stellar_contracts/contracts/lunarxy-token/src/admin.rs:29-38` — administrator membership check.
- The backend does not invoke the administrator-only `mint` path, which is a positive control, but the contract publicly exposes it.

**Attack/impact scenario**

One compromised or malicious administrator can inflate supply directly or replace the signer used for user mint authorization. This defeats the advertised M-of-N threshold for the contract's most powerful operations.

**Remediation**

- Remove administrator-only minting or convert it into an M-of-N proposal with explicit supply and recipient binding.
- Convert signer rotation into a governed proposal with old/new signer, effective block, and event emission.
- Enforce an on-chain supply cap and complete pause coverage for privileged mint paths.
- Add single-admin rejection tests and threshold-boundary tests.

**Overlap:** `H-13`, `M-18`, and `M-19` concern governance execution and upgrade invariants. `C-04` is the direct absence of M-of-N on `mint` and `set_signer_key`.

---

### C-05 — KYC approval grants the investor wallet global trusted-issuer authority

- **Severity:** Critical
- **Status:** Confirmed
- **Affected components:** Backend KYC approval, Compliant-ID contract, Stellar private endpoints

**Evidence**

- `apitokenStellar/api/v1/endpoints/private/users.py:618-632` — KYC approval adds the user's wallet as a trusted issuer.
- `stellar_contracts/contracts/compliant-id/src/contract.rs:90-113` — trusted issuers are global.
- `stellar_contracts/contracts/compliant-id/src/contract.rs:159-251` — a trusted issuer can create, update, suspend, or revoke third-party compliance.
- `apitokenStellar/api/v1/endpoints/private/private_stellar.py:56-65` — KYC is auto-approved through trusted-issuer status.

**Attack/impact scenario**

An investor who controls an approved wallet receives authority over other users' compliance records. The investor can potentially mark unrelated addresses compliant, suspend legitimate users, or revoke compliance, depending on the exact methods invoked with that wallet.

**Remediation**

- Remove the automatic `add_trusted_issuer(user_wallet)` grant from KYC approval.
- Use a dedicated platform issuer whose authority is separated from investor wallets.
- Audit existing grants and revoke unintended investor issuer authority.
- Add tests proving KYC approval cannot create a global trusted issuer.
- Keep KYC status and issuer authority as separate concepts and permissions.

**Overlap:** `C-08` concerns proving ownership of the wallet; `H-16` concerns fail-closed/country-aware KYC checks; `H-15` concerns issuer removal. All are compliance defects, but each has a distinct control.

---

### C-06 — Investment and contribution flows can record value and mint without payment evidence

- **Severity:** Critical
- **Status:** Confirmed
- **Affected components:** Marketplace, base marketplace logic, NFT/mint helpers, administrator contribution flows

**Evidence**

- `apitokenStellar/api/v1/endpoints/private/marketplace.py:442-474` — buy flow records an investment and proceeds toward minting.
- `apitokenStellar/api/v1/base/base_marketplace.py:106-139` — shared marketplace creation logic.
- `apitokenStellar/blockchain/nft_utils.py:131-166,270-295` — mint/relayer logic.
- `apitokenStellar/api/v1/endpoints/private/marketplace.py:228-258,311-338` — administrator contribution paths.
- `type_buy` is client-controlled but is stored as a `BUY` record; no payment proof is required.

**Attack/impact scenario**

A caller can create a `BUY` investment record and reach minting without proving that the corresponding payment occurred. Administrator contribution paths similarly lack a consistent evidence/approval gate. Internal records can therefore represent value that was never received.

**Remediation**

- Introduce an explicit payment state machine: `pending`, `submitted`, `confirmed`, `failed`, and `reconciled`.
- Do not create a final `BUY` record or mint until payment is cryptographically confirmed.
- Validate payment on-chain using the controls in `C-03`.
- Make wallet debit, payment confirmation, investment creation, and mint intent atomic or safely compensatable.
- Require evidence and approval for off-chain or custodial contributions.
- Remove client authority to determine the economic transaction type.

**Overlap:** `H-06` addresses retries and concurrency around these flows. `C-06` is the absence of payment evidence itself.

---

### C-07 — Negative or concurrent wallet claims can inflate balances

- **Severity:** Critical
- **Status:** Confirmed
- **Affected components:** Wallet claims, base wallet mutation, administrator claim validation

**Evidence**

- `apitokenStellar/api/v1/endpoints/private/wallet.py:150-185` — `value_to_refund` is parsed as a float without a positive-value check and without locking.
- `apitokenStellar/api/v1/base/base_wallet.py:24-30` — the claim is subtracted from wallet state, so a negative claim increases the balance.
- `apitokenStellar/api/v1/endpoints/private/wallet.py:193-250` — administrator validation uses check-then-insert without a lock or uniqueness constraint.

**Attack/impact scenario**

A negative claim can increase the user's balance. Concurrent claims can both pass validation and withdraw or refund more than the available amount, depending on transaction isolation and update order.

**Remediation**

- Require finite, positive, correctly scaled monetary values at every boundary.
- Use row locks or conditional updates such as `balance = balance - amount WHERE balance >= amount`.
- Add an idempotency key and unique claim/refund identifier.
- Make claim creation and balance mutation one transaction.
- Add negative, zero, NaN/infinity, precision, duplicate, and high-concurrency tests.

**Overlap:** This is a specific instance of the broader financial race/idempotency finding `H-06`.

---

### C-08 — Wallet binding and KYC can use another person's wallet without ownership proof

- **Severity:** Critical
- **Status:** Confirmed
- **Affected components:** User profile/wallet binding, token checks, private Stellar/KYC endpoints

**Evidence**

- `apitokenStellar/api/v1/endpoints/private/users.py:688-730` — stores an arbitrary wallet address.
- `apitokenStellar/api/v1/endpoints/private/tokens.py:112-116` — compares wallet strings only.
- `apitokenStellar/api/v1/endpoints/private/private_stellar.py:25-69,78-129` — queries arbitrary wallet state and can auto-approve KYC.

**Attack/impact scenario**

A user can bind a wallet they do not control, impersonate another wallet's compliance or holdings, or cause KYC decisions to be made for an unrelated address. A string match does not prove control of the private key.

**Remediation**

- Require a signed, expiring nonce challenge bound to the authenticated user, wallet, domain, and network.
- Enforce a unique active wallet binding and an auditable rebinding process.
- Query and authorize only the current user's bound wallet.
- Do not treat `is_trusted_issuer` as proof of KYC or wallet ownership.
- Add wrong-signer, expired-challenge, replay, duplicate-binding, and rebinding tests.

**Overlap:** `C-05` is the excessive authority granted after approval; `C-08` is the missing proof that the approved user controls the wallet.

---

### C-09 — Default credentials and JWT configuration can yield administrator control

- **Severity:** Critical
- **Status:** Confirmed
- **Exposure condition:** Deployment uses Compose defaults or otherwise retains the referenced defaults.
- **Affected components:** Docker Compose, administrator seed, JWT authentication, role authorization

**Evidence**

- `docker-compose.yml:80` — fixed JWT configuration.
- `docker-compose.yml:94-95` and `apitokenStellar/docker/seed_admin.py:24-25` — default administrator credentials.
- `docker-compose.yml:30,55,79,93` — Vault/MySQL default configuration and credentials.
- `apitokenStellar/api/v1/base/base_login.py:59-72` — authentication trusts token claims.
- `apitokenStellar/api/v1/base/base.py:38-43` — role authorization.
- `apitokenStellar/config.py:15,37` — positive control: database URL and JWT secret are required at import.

**Attack/impact scenario**

When Compose defaults are used, an attacker who knows the default administrator credentials or fixed JWT configuration can obtain administrator-equivalent access. The application's environment validation does not neutralize defaults supplied by Compose itself.

**Remediation**

- Replace defaults with mandatory `${VAR:?}` expressions for JWT, database, Vault, and administrator bootstrap values.
- Remove the default administrator account or require a one-time, externally supplied bootstrap credential.
- Use strong unique secrets and rotate any secret that may have been embedded in images or logs.
- Require TLS or a trusted loopback/reverse-proxy boundary for authentication traffic.
- Add startup checks that reject weak, default, or reused secrets.

**Overlap:** `H-03` concerns Vault root authority, `H-08` concerns database root/migrations, and `H-19` concerns secret/image leakage. They share deployment hardening but require separate remediations.

## 5. Deduplication and overlap map

| Related findings | Shared surface | Distinct root causes retained |
|---|---|---|
| `C-01`, `H-01`, `M-22` | Signed mint path | `C-01`: caller binding; `H-01`: phase/offer/supply policy; `M-22`: trusted payment asset and received-balance verification. |
| `C-02`, `C-06`, `H-01` | Mint economics | `C-02`: total-price arithmetic; `C-06`: payment evidence; `H-01`: phase, cap, ticket, whitelist, pause, and quote policy. |
| `C-03`, `H-06`, `M-01`, `M-02` | Transaction-to-ledger flow | `C-03`: transaction/event authenticity and uniqueness; `H-06`: concurrency/idempotency; `M-01`: client order comparison; `M-02`: premature UI confirmation. |
| `C-04`, `H-13`, `H-17`, `M-18`, `M-19` | Privileged contract governance | `C-04`: single-admin mint/signer; `H-13`: approval TOCTOU; `H-17`: immutable Compliant-ID admin; `M-18`: execution-time invariants; `M-19`: upgrade timelock/staleness. |
| `C-05`, `C-08`, `H-12`, `H-15`, `H-16`, `H-18` | KYC/compliance | `C-05`: global issuer grant; `C-08`: wallet ownership; `H-12`: unsafe HTML rendering; `H-15`: issuer removal; `H-16`: fail-open/country checks; `H-18`: on-chain policy enforcement. |
| `C-06`, `C-07`, `H-06` | Financial state transitions | `C-06`: missing payment evidence; `C-07`: negative/racing wallet claims; `H-06`: cross-cutting retry, lock, uniqueness, and reconciliation gaps. |
| `C-09`, `H-03`, `H-08`, `H-19` | Secrets and deployment | `C-09`: app admin/JWT defaults; `H-03`: Vault root token; `H-08`: DB root/migrations; `H-19`: image/log leakage. |
| `H-10`, `H-12`, `M-05` | XSS sinks | `H-10`: investor profile data into admin HTML/jQuery; `H-12`: CMS/KYC `v-html`; `M-05`: API error `innerHTML`. |
| `H-02`, `H-11` | Token lifecycle | `H-02`: stale server-side claims; `H-11`: client storage and refresh-as-access. |

## 6. High-severity findings

### H-01 — Signed mint path bypasses phase, offer, and supply rules

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** Backend phase selection and signature issuance, marketplace validation, LunarXY mint path

**Evidence**

- `apitokenStellar/api/v1/endpoints/private/tokens.py:63-74,97-128,152-201` — signed-mint preparation and issuance.
- `apitokenStellar/api/v1/base/base_invest_mint_phases.py:80-120` — phase selection can choose a future or finished phase.
- `apitokenStellar/api/v1/endpoints/private/marketplace.py:465-474` → `apitokenStellar/api/v1/base/base_marketplace.py:53-104` — marketplace path contains validation that the signature-to-mint path bypasses.

**Attack/impact scenario**

A caller can obtain a signed mint that does not respect the active phase, supply cap, minimum ticket, private-offer whitelist, pause state, or quote expiry. Backend validation in one flow does not protect a separate signature flow.

**Remediation**

Validate the active phase, positive amount, remaining cap, minimum ticket, private whitelist, pause state, quote expiry, and phase ID before signing and again before minting. Bind the phase and quote in the signature. Enforce cap/assignment invariants on-chain where feasible. Add future-phase, finished-phase, cap-exhaustion, whitelist, pause, and expired-quote tests.

---

### H-02 — JWT and refresh flows do not re-check current account state

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** Login/refresh endpoints, token-protected endpoints, user status/KYC fields

**Evidence**

- `apitokenStellar/api/v1/base/base_login.py:51-106` — JWT decode and refresh behavior.
- `apitokenStellar/api/v1/endpoints/public/public_login.py:93-113,128-198` — login and refresh issuance.
- `apitokenStellar/api/v1/endpoints/private/tokens.py:97-116` — protected operation uses token identity.
- `apitokenStellar/api/v1/endpoints/private/users.py:611-616` — user status/KYC state.

**Attack/impact scenario**

A deactivated user, a user whose KYC became invalid, or a user whose role changed can continue using an existing access token. Refresh can reissue stale claims without consulting current database state.

**Remediation**

Load current `is_active`, role, and KYC validity for protected requests. Enforce token purpose (`access` versus `refresh`). Add `token_version` or JTI-based revocation and refresh-token rotation. Invalidate sessions on disablement, role change, wallet rebinding, or KYC revocation. Add stale-token and revoked-refresh tests.

---

### H-03 — Vault root token is shared and persisted on disk

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** Compose Vault service, Vault entrypoint, backend Vault client, seed jobs

**Evidence**

- `docker-compose.yml:30,78-95,111,130,152` — Vault service and shared token plumbing.
- `docker/vault/entrypoint.sh:51-57,64-70` — root-token creation/storage and unseal behavior.
- `apitokenStellar/vault/vault_client.py:66-82` — client uses the root token.

**Attack/impact scenario**

Compromise of the API process, a seed job, or the persisted token file grants broad Vault access, potentially including all deploy, compliance, signer, and relayer secrets.

**Remediation**

Issue separate least-privilege tokens for API and seed workloads. Scope each token to required paths and capabilities. Do not run the API with the Vault root token. Protect Vault with TLS, use auto-unseal/KMS where appropriate, and avoid long-lived root-token files in runtime containers. Add token-scope and negative-access tests.

---

### H-04 — Logs expose authorization headers and sensitive bodies/PII

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** FastAPI middleware/logging

**Evidence**

- `apitokenStellar/main.py:87-118,128-156,167-177,180-182` — request/response and error logging captures headers and bodies.

**Attack/impact scenario**

Anyone with log access can recover bearer tokens, signatures, KYC data, bank information, or other sensitive request content. Logs may also be copied into images or centralized systems, widening exposure.

**Remediation**

Use structured logging with an allowlist of safe fields. Redact `Authorization`, cookies, signatures, credentials, KYC/bank documents, and personal data. Never log raw request/response bodies for sensitive routes. Add automated log-redaction tests and retention/access controls.

---

### H-05 — Upload and PDF processing lack resource limits

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** Upload middleware, file helpers, KYC/user processing

**Evidence**

- `apitokenStellar/main.py:76-81` — upload handling lacks explicit resource limits in the reviewed path.
- `apitokenStellar/api/v1/base/base_files.py:261-262,299-321,356-362` — file/PDF processing.
- `apitokenStellar/api/v1/endpoints/private/users.py:331-360` — user upload flow.
- `apitokenStellar/api/v1/base/base_user.py:119-131` — shared user file handling.

**Attack/impact scenario**

Large files, excessive page counts, or pathological image dimensions can exhaust memory, CPU, disk, or worker capacity and deny service to other users.

**Remediation**

Enforce streaming request/proxy size limits, per-file size limits, page limits, decoded image dimension limits, and processing timeouts. Run PDF/image processing in an isolated worker with memory/CPU limits. Reject unsupported or malformed content before expensive parsing.

---

### H-06 — Financial operations lack idempotency and concurrency controls

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** Marketplace, profit distribution, user transactions, contribution retries

**Evidence**

- `apitokenStellar/api/v1/base/base_marketplace.py:76-104,127-151` — marketplace balance/investment mutations.
- `apitokenStellar/api/v1/endpoints/private/invest_profits.py:147-228,241-348` — profit calculation and distribution.
- `apitokenStellar/api/v1/models/models_user.py:191-213` — transaction records lack sufficient uniqueness/idempotency.
- `apitokenStellar/api/v1/endpoints/private/marketplace.py:286-338` — contribution retry path.

**Attack/impact scenario**

Retries or concurrent requests can duplicate contributions, claims, profit allocations, or wallet changes. Ambiguous on-chain results are especially dangerous because a blind retry can repeat an external side effect.

**Remediation**

Require idempotency keys for financial commands. Use row locks or conditional updates and unique constraints for period/claim/hash records. Persist pending/confirmed state and reconcile ambiguous on-chain results. Do not broadly retry on-chain side effects without checking prior submission/result. Add duplicate, concurrent, timeout, and crash-recovery tests.

---

### H-07 — Concurrent contract deployment can create duplicate contracts and overwrite signer/Vault state

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** Administrator deployment endpoint, Vault signer persistence

**Evidence**

- `apitokenStellar/api/v1/endpoints/private/invest_phases.py:414-427,453-458,475-491` — deployment state and contract creation.
- `apitokenStellar/vault/vault_client.py:126-127,202-211` — signer writes have no compare-and-swap protection.

**Attack/impact scenario**

Two concurrent deploy requests can both observe an undeployed investment, create two contracts, and race to overwrite the stored signer or contract address. The database and chain can diverge, orphaning one deployment.

**Remediation**

Use a durable `deploying` state and database lock/conditional transition. Persist deployment intent before external calls. Reuse a stable signer or store signer intent atomically. Record the resulting contract ID with compare-and-swap semantics and reconcile incomplete deployments. Add concurrent-deploy and crash-recovery tests.

---

### H-08 — MySQL uses root/default credentials and migrations are not operational

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** Compose MySQL, backend startup/schema creation, administrator seed, Alembic

**Evidence**

- `docker-compose.yml:55,79` — MySQL root/default configuration.
- `apitokenStellar/main.py:48-52` — schema creation at import.
- `apitokenStellar/docker/seed_admin.py:20-22` — seed database access.
- `apitokenStellar/alembic/env.py:7` — invalid/missing import; no migration versions are present.

**Attack/impact scenario**

Default/root database credentials increase blast radius if exposed. Because migrations are not functional, deployments can fail with schema drift or silently omit required constraints and columns.

**Remediation**

Use a least-privilege application user. Remove root/default runtime credentials. Implement real pre-start migrations and test them from an empty database and from each supported prior schema. Add schema assertions for uniqueness, foreign keys, and required columns.

---

### H-09 — Stellar network configuration can mix mainnet and testnet

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** Backend configuration, Horizon/Soroban clients, deployment logic, SAC derivation

**Evidence**

- `apitokenStellar/config.py:26-28` — separate network-related settings.
- `apitokenStellar/.env.example:18-20` — example network configuration.
- `apitokenStellar/blockchain/stellar/stellar_utils.py:38-43,79` — client construction.
- `apitokenStellar/blockchain/stellar/stellar_deploy.py:109,124,134` — deployment uses network-sensitive values.

**Attack/impact scenario**

A Horizon URL, RPC URL, passphrase, or derived Stellar Asset Contract address can come from different networks. This can produce invalid signatures, failed transactions, or operations against the wrong network.

**Remediation**

Use one authoritative network selector. Derive and validate Horizon URL, Soroban RPC URL, network passphrase, and SAC address from that selector. Reject inconsistent combinations at startup and before signing/deployment. Add mainnet/testnet mismatch tests.

---

### H-10 — Stored XSS from investor profile data into the administrator console

- **Severity:** High (downgraded from Critical)
- **Status:** Confirmed
- **Affected components:** Investor profile submission, backend storage/retrieval, administrator profit view

**Evidence**

- `superWebStellar/src/components/ProfilePersonalData.vue:347` — investor-controlled profile data is submitted.
- `superWebStellar/src/services/UserServices.ts:108-115` — client payload handling.
- `apitokenStellar/api/v1/endpoints/private/users.py:744-745` and `apitokenStellar/api/v1/base/base_user.py:227-250` — raw values are stored/returned.
- `apitokenStellar/api/v1/endpoints/private/invest_profits.py:118-144` — raw values are returned to the administrator view.
- `superWebAdminStellar/src/views/InvestProfitsListView.vue:212-226,247-262` — HTML strings and jQuery rendering.

**Attack/impact scenario**

An investor stores markup or script-bearing content in a profile field. An administrator opens the profit view, which renders the value as HTML, causing script execution in the administrator origin.

**Remediation**

Render values with Vue text interpolation, `textContent`, or CSV export without DOM construction. Treat profile fields as plain text and validate them server-side. Add a restrictive Content Security Policy. Add stored-payload tests for all administrator views that display investor data.

---

### H-11 — Access and refresh tokens are persisted in `localStorage`; refresh tokens work as bearer tokens

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** Both frontend stores and HTTP clients, backend JWT validation

**Evidence**

- `superWebAdminStellar/src/store.ts:2-15` and `superWebStellar/src/store.ts:2-28` — token persistence.
- `superWebAdminStellar/src/services/Http-common.ts:30-34` and `superWebStellar/src/services/Http-common.ts:31-35` — bearer-token attachment.
- `apitokenStellar/api/v1/base/base_login.py:59-95` — token validation does not reject `is_refresh`.
- The audit notes additionally cite `src/index.ts:34,53-54`; that app-relative reference was retained as supplied and was not independently revalidated.

**Attack/impact scenario**

Any script running in the frontend origin, including an XSS payload, can read long-lived tokens from `localStorage`. A stolen refresh token can be used directly as an access bearer token because token purpose is not enforced.

**Remediation**

Keep access tokens in memory. Store refresh tokens in Secure, HttpOnly, SameSite cookies with rotation and revocation. Enforce token purpose server-side and bind refresh tokens to a session/device record. Clear all sensitive client state on logout. Add refresh-as-access rejection and token-theft response tests.

---

### H-12 — Unsanitized CMS/KYC HTML is rendered with `v-html`

- **Severity:** High
- **Status:** Conditional on administrator/CMS compromise or attacker-controlled stored HTML reaching the sink
- **Affected components:** Investor CMS/KYC views, administrator KYC view, backend CMS/KYC responses

**Evidence**

- `superWebStellar/src/views/InvestDetailView.vue:73,233,284,292,301,320,383` — CMS HTML rendering.
- `superWebStellar/src/components/ProfileKYC.vue:29` and `superWebStellar/src/views/dashboard/DashboardView.vue:18` — KYC/dashboard HTML rendering.
- `superWebAdminStellar/src/components/ProfileKYC.vue:57` — administrator KYC rendering.
- `apitokenStellar/api/v1/endpoints/private/invest.py:480-485,531-536,602-607,656-661` and `apitokenStellar/api/v1/endpoints/private/users.py:595-615` — raw HTML/reason fields returned.

**Attack/impact scenario**

If an attacker can influence CMS/KYC HTML, the application executes it in a privileged frontend origin. This can become an administrator takeover when the sink is in the admin app or when an administrator views investor content.

**Remediation**

Sanitize on the backend and, where HTML is truly required, sanitize on the client with a strict DOMPurify allowlist. Render KYC rejection reasons and other operational text as text, not HTML. Add a restrictive CSP and tests for script, event-handler, SVG, URL, and style payloads.

**Overlap:** `H-10` is a different stored-XSS source and sink; `M-05` covers API error rendering.

---

### H-13 — Governance approval has a display-versus-signing TOCTOU race

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** Administrator governance UI/service, LunarXY admin and seizure execution

**Evidence**

- `superWebAdminStellar/src/components/LunarxyAdminGovernance.vue:864-876,1089-1098,1240-1249,1297-1307` — proposal display and approval interactions.
- `superWebAdminStellar/src/services/stellar/LunarxyAdminService.ts:398-400,486-488,562-564` — proposal submission/approval.
- `stellar_contracts/contracts/lunarxy-token/src/admin.rs:132-155` and `stellar_contracts/contracts/lunarxy-token/src/seizure.rs:72-95` — proposal execution.

**Attack/impact scenario**

An administrator reviews one target, destination, or amount, but the proposal changes or is substituted before signing. The signed approval may authorize a different operation than the one displayed.

**Remediation**

Bind the exact proposal ID and proposal hash in the signing flow. Re-read and display the exact target, destination, amount, and operation immediately before signing. Reject stale or mismatched proposals in the service and contract. Add changed-proposal and replay tests.

---

### H-14 — Contract payments are trapped in the LunarXY contract

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** LunarXY `user_mint_with_token` payment handling

**Evidence**

- `stellar_contracts/contracts/lunarxy-token/src/contract.rs:510-524` — `transfer_from` moves payment assets into the contract.
- No withdraw, sweep, treasury-transfer, or rescue function is present in the reviewed contract surface.

**Attack/impact scenario**

Native XLM/SAC or token payments accumulate in the contract with no intended recovery path. Funds can become permanently inaccessible.

**Remediation**

Route payments directly to a treasury where possible. Otherwise implement an M-of-N-controlled rescue/treasury transfer with explicit events, balance accounting, and reentrancy protection. Add payment-routing and rescue authorization tests.

---

### H-15 — Removing a trusted issuer does not invalidate existing compliance

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** Compliant-ID issuer removal and compliance reads

**Evidence**

- `stellar_contracts/contracts/compliant-id/src/contract.rs:126-145` — issuer removal.
- `stellar_contracts/contracts/compliant-id/src/contract.rs:275-290` — compliance status reads.

**Attack/impact scenario**

A removed or compromised issuer can leave previously created compliance records valid. Revocation of issuer authority therefore does not revoke the authority's prior attestations.

**Remediation**

Validate the current issuer on every compliance read, or atomically revoke all compliance records attributed to a removed issuer. Emit revocation events and provide an audit trail. Add remove-issuer and stale-compliance tests.

---

### H-16 — KYC checks fail open and do not consistently enforce country matching

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** Backend KYC synchronization, token checks, user approval, Compliant-ID country checks

**Evidence**

- `apitokenStellar/api/v1/endpoints/private/private_stellar.py:100-125` — KYC synchronization/approval behavior.
- `apitokenStellar/api/v1/endpoints/private/tokens.py:97-101` — mint eligibility check.
- `apitokenStellar/api/v1/endpoints/private/users.py:628-639` — KYC approval fields.
- `stellar_contracts/contracts/compliant-id/src/contract.rs:275-320` — compliance/country checks.

**Attack/impact scenario**

Unknown, stale, or failed KYC lookups can be treated as acceptable, and a user's country can differ from the compliance record's country. This undermines jurisdiction-specific eligibility.

**Remediation**

Fail closed on unknown, error, or stale KYC state. Synchronize backend and chain state bidirectionally. Check compliance on-chain at signing/minting where policy requires it. Use country-aware `check_compliance_with_country` and bind the expected country to the order/signature. Add mismatch, timeout, stale-record, and revoked-record tests.

---

### H-17 — Compliant-ID has a single immutable administrator

- **Severity:** High
- **Status:** Confirmed
- **Affected components:** Compliant-ID constructor and administrator authorization

**Evidence**

- `stellar_contracts/contracts/compliant-id/src/contract.rs:28-33,78-84` — single administrator initialization and authorization.

**Attack/impact scenario**

Compromise or loss of the administrator key prevents recovery and grants unilateral control over the global compliance registry.

**Remediation**

Introduce M-of-N administrator rotation, a timelock for sensitive changes, and a recovery process. Emit administrator-change events and test threshold, rotation, and recovery scenarios.

---

### H-18 — LunarXY lacks on-chain compliance checks

- **Severity:** High
- **Status:** Conditional on the intended RWA compliance policy
- **Affected components:** LunarXY transfer/mint paths, Compliant-ID integration boundary

**Evidence**

- `stellar_contracts/contracts/lunarxy-token/src/contract.rs:171-182,338-350,433-448` — transfer and mint paths do not consult Compliant-ID.

**Attack/impact scenario**

If policy requires on-chain enforcement, a holder or mint recipient can transact without a current compliance check because the token contract relies entirely on off-chain behavior.

**Remediation**

Integrate Compliant-ID checks into relevant transfer/mint paths, or explicitly document and approve an off-chain compliance model with its residual risk. Add compliant, suspended, revoked, expired, and wrong-country on-chain tests.

---

### H-19 — Backend image build can embed `.env`, logs, and upload directories

- **Severity:** High
- **Status:** Confirmed for `.env`/log exposure; PII exposure unconfirmed
- **Affected components:** Root Docker build context, backend Dockerfile, Compose mounts, application logging

**Evidence**

- `docker-compose.yml:73-77` — root directory is used as the backend build context.
- `docker/backend.Dockerfile:75` — copies the backend tree into the image.
- No root `.dockerignore` applies; a backend-local `.dockerignore` does not protect a root build context.
- `log.txt` exists in the reviewed workspace, and `apitokenStellar/main.py:87-118,128-156,167-177,180-182` logs headers/bodies.
- `public/` and `private/` directories are within the copied backend tree. No real PII uploads were found.

**Attack/impact scenario**

Anyone who obtains an image layer or registry artifact can recover included environment files, logs, and upload content. Confirmed exposure is `.env`/log content; real PII exposure is not established.

**Remediation**

Use an allowlisted `COPY` strategy and add a root `.dockerignore` covering `.env*`, logs, uploads, Vault material, caches, and local artifacts. Rebuild and delete old images. Rotate any secret that may have been included. Scan final images for secret files and sensitive content.

## 7. Additional medium/low observations

The following are **initial static findings**. They were not all independently revalidated one-by-one. They should be triaged, reproduced, and promoted or closed with evidence.

### 7.1 Medium observations

| ID | Observation | Evidence / note | Recommended action |
|---|---|---|---|
| M-01 | `PaymentView` does not compare `sigData` with the requested order. | `superWebStellar/src/views/dashboard/PaymentView.vue:519-531`; `superWebStellar/src/services/stellar/StellarService.ts:234-244,273-282`. Backend recomputation/signing and contract verification limit normal investor tampering, but API/client compromise can still break informed consent. | Compare amount, UID, contract, payment token, payment amount/total, and quote ID before signing. |
| M-02 | UI marks mint confirmed before on-chain completion. | `superWebStellar/src/services/stellar/StellarService.ts:309-320,330-335`; `superWebStellar/src/views/dashboard/PaymentView.vue:533-547`. | Await transaction success and `checkTransaction`; show pending on timeout and reconcile by hash. |
| M-03 | KYC client defaults fail open. | `superWebStellar/src/views/dashboard/PaymentView.vue:198,231-232`; `superWebStellar/src/functions.ts:147-165`. Backend current-state enforcement remains authoritative. | Deny unknown/error states in the client and surface a retry/support path. |
| M-04 | Administrator deployment has insufficient address and summary validation. | `superWebAdminStellar/src/views/DeployContractView.vue:85-90,168-173,208-216`. | Validate Stellar addresses, threshold/admin set, token metadata, network, and a canonical deployment summary before signing. |
| M-05 | API errors are rendered with `innerHTML` in both apps. | `superWebAdminStellar/src/functions.ts:22-26,63-74`; `superWebStellar/src/functions.ts:28-32,69-80`. | Render errors as text and sanitize any intentionally supported markup. |
| M-06 | External links lack scheme and `rel` validation. | `superWebAdminStellar/src/views/InvestProjectsDetailView.vue:302,336`; `superWebStellar/src/views/InvestDetailView.vue:282,317`. | Allow only `https`/`mailto` as appropriate; add `rel="noopener noreferrer"`. |
| M-07 | Logout leaves sensitive persisted state. | `superWebStellar/src/store.ts:31-37`; `superWebAdminStellar/src/store.ts:18-22`. | Clear tokens, wallet/KYC/profile data, and cached financial state on logout. |
| M-08 | Administrator signer hex validation checks length only. | `superWebAdminStellar/src/services/stellar/LunarxyAdminService.ts:289-299,335-345`; `superWebAdminStellar/src/components/LunarxyAdminGovernance.vue:219,348`. | Validate exact hex length, allowed characters, decoded key length, and display the canonical signer summary. |
| M-09 | Investor allowance remains if the second payment step fails. | `superWebStellar/src/services/stellar/StellarService.ts:269-284`; `superWebStellar/src/views/dashboard/PaymentView.vue:552-575`. | Provide a safe allowance-reset/reconciliation flow and avoid unlimited approvals where possible. |
| M-10 | Administrator KYC blockchain/backend update is non-atomic. | `superWebAdminStellar/src/components/ProfileKYC.vue:144-164,229-247`. | Persist intent, reconcile partial failure, and make retries idempotent. |
| M-11 | CORS configuration permits credentials too broadly. | `apitokenStellar/main.py:56-68`. | Restrict allowed origins; avoid wildcard credentialed CORS; validate production proxy headers. |
| M-12 | No rate limit/reset protections are evident on public authentication. | `apitokenStellar/api/v1/endpoints/public/public_login.py:32-124,201-251`. | Add per-account/IP throttling, lockout/backoff, reset-token expiry, and abuse monitoring. |
| M-13 | KYC file encryption, permissions, and retention are unclear. | `apitokenStellar/api/v1/base/base_files.py:254-264`; `docker-compose.yml:155-161`. | Encrypt at rest, restrict filesystem permissions, define retention/deletion, and audit access. |
| M-14 | Portfolio may expose other users' financial activity by `invest_id`; needs runtime validation. | `apitokenStellar/api/v1/endpoints/private/portfolio.py:66-98`. | Enforce ownership/authorization in the query and add cross-user negative tests. |
| M-15 | Arbitrary transaction wait can tie up workers. | `apitokenStellar/api/v1/endpoints/private/tokens.py:265`; `apitokenStellar/blockchain/stellar/stellar_utils.py:429-472`. | Use bounded waits, asynchronous jobs, timeouts, and reconciliation. |
| M-16 | Containers run with broad privileges, reload/build tooling, writable mounts, and no resource limits. | `docker/backend.Dockerfile:37-93`; `docker-compose.yml:145-176`. | Run non-root, remove build/reload tooling from production, use read-only mounts where possible, and set CPU/memory/PID limits. |
| M-17 | Numeric precision and range controls are incomplete. | `apitokenStellar/api/v1/models/models_user.py:199-212`; `apitokenStellar/api/v1/endpoints/private/invest_phases.py:93-99`; `apitokenStellar/api/v1/endpoints/private/invest_profits.py:147-177`. | Use fixed-scale decimals, explicit bounds, and database constraints. |
| M-18 | Governance invariants are not revalidated at execution. | `stellar_contracts/contracts/lunarxy-token/src/admin.rs:99-103,182-214,221-229,307-323`. | Re-check proposal state, threshold, target, and execution preconditions atomically. |
| M-19 | Upgrade has no timelock/deadline and can retain stale approvals. | `stellar_contracts/contracts/lunarxy-token/src/upgrade.rs:19-47,100-124`; `stellar_contracts/contracts/lunarxy-token/src/storage_types.rs:74-78`. | Add upgrade deadlines, timelock, proposal hashes, and approval invalidation on change. |
| M-20 | Pause coverage is incomplete for mint/burn/approve; conditional on policy. | `stellar_contracts/contracts/lunarxy-token/src/contract.rs:131-168,202-217`; `stellar_contracts/contracts/lunarxy-token/src/test.rs:732-760`. | Define pause semantics for every state-changing public method and test them. |
| M-21 | Signer rotation emits no event. | `stellar_contracts/contracts/lunarxy-token/src/contract.rs:300-307`. | Emit an old/new signer event for monitoring and audit. |
| M-22 | Contract trusts an arbitrary `payment_token` transfer; conditional on policy. | `stellar_contracts/contracts/lunarxy-token/src/contract.rs:433-524`. | Allowlist SAC/token assets and verify the contract's received balance delta. |
| M-23 | Backend administrator scope is global unless intentionally designed that way. | `apitokenStellar/api/v1/models/models_user.py:8-14`; `apitokenStellar/api/v1/endpoints/public/public_login.py:57-63`; `apitokenStellar/api/v1/endpoints/private/invest.py:200-203,243-245`; `apitokenStellar/api/v1/base/base_invest.py:136-139`. | Confirm the intended role model; if scoped administration is required, enforce investment/organization ownership. |

### 7.2 Low observations

These are triage leads from the static review. Exact line evidence was not supplied for every item, so none should be treated as independently revalidated.

| ID | Observation |
|---|---|
| L-01 | Constructor/nonce TTL extension behavior needs focused review. |
| L-02 | `add_admin` has a maximum administrator count of 10; verify this is intentional and documented. |
| L-03 | `simple-token` exposes administrator minting and lacks adequate event coverage. |
| L-04 | Signature console logging and nonce-zero fallback behavior should be removed or justified. |
| L-05 | Detailed validation errors may disclose internal structure or sensitive state. |
| L-06 | Child CRUD operations may not consistently verify parent linkage/ownership. |
| L-07 | A `status_code` typo exists at `apitokenStellar/api/v1/endpoints/private/invest_phases.py:182`. |
| L-08 | API path parameters are not consistently URL-encoded in clients. |
| L-09 | The administrator HTTP client lacks a response guard in the reviewed path. |
| L-10 | Seed/support scripts may log seed material or use risky `eval`-style behavior; inspect without executing. |

## 8. Positive controls verified in static review

The following controls were observed and reduce risk. They do not offset the critical and high findings above.

- **Authentication coverage:** 92 private endpoints were authenticated. User endpoints generally force `current_user.id` rather than trusting a client-supplied user ID.
- **Input/query security:** No mass assignment, SQL injection, or SSRF was found in the reviewed paths.
- **Privileged mint separation:** The backend does not invoke the contract's administrator-only `mint` function, although the contract exposes it.
- **Signed-message coverage:** The signed message includes amount, price/payment, nonce, UID, contract, and payment token. Caller, domain/network, and some policy fields remain missing.
- **Nonce ordering:** The contract checks and increments nonce state before the external token call.
- **Vault behavior:** Vault reads are strict, with no database fallback. Deploy and compliance keys are deliberately separate.
- **Price-feed safety:** Coinbase requests have timeout/TTL handling, and feed failure returns a fatal 503 rather than signing an estimated price.
- **Stellar reserve safety:** Relayer funding checks use spendable XLM after selling liabilities and reserve, and funding failures return 409 before signing.
- **Upload hygiene:** Upload handling uses MIME magic checks and randomized filenames, though resource limits are missing.
- **Compose exposure:** Vault and MySQL are bound to loopback in Compose rather than exposed publicly.
- **Contract constructor validation:** LunarXY validates 3–10 unique administrators and a threshold.
- **Proposal controls:** Duplicate-proposal and proposer checks are present.
- **Upgrade controls:** Upgrade threshold and rollback mechanisms exist, though timelock/deadline controls are missing.
- **Token arithmetic:** Amount, balance, allowance, underflow, overflow, and freeze checks are present in reviewed contract paths.
- **Compliant-ID checks:** Authentication, level, expiry, and country checks exist, but fail-closed and issuer-lifecycle gaps remain.
- **Frontend build hygiene:** Production sourcemaps are disabled, and no frontend secrets were found.

## 9. Validation matrix

`Revalidated` means the finding was independently checked during the static audit pass. `Static-only` means it remains an audit finding but was not independently revalidated one-by-one. `Conditional` means policy/deployment assumptions must be resolved. No row implies dynamic exploitation.

| Finding | Validation status | Notes |
|---|---|---|
| C-01 Caller binding/nonce replay | Revalidated | Signature preimage, per-address nonce, crediting caller, and TTL behavior reviewed. |
| C-02 Unit-price payment | Revalidated | Backend, client, and contract amount flow reviewed. |
| C-03 Transaction replay/unrelated hash | Revalidated | Verification checks and missing hash uniqueness reviewed. |
| C-04 Single-admin mint/signer | Revalidated | Privileged methods use `require_admin` only. |
| C-05 KYC issuer grant | Revalidated | Approval-to-`add_trusted_issuer` path reviewed. |
| C-06 Mint without payment | Revalidated | Buy/contribution record-to-mint paths reviewed. |
| C-07 Negative/racing refunds | Revalidated | Float parsing, negative subtraction, and check-then-insert reviewed. |
| C-08 Wallet binding | Revalidated | Arbitrary wallet storage and string-only checks reviewed. |
| C-09 Default credentials/JWT | Revalidated | Defaults and claim trust reviewed; impact remains deployment-dependent. |
| H-01 Phase bypass | Revalidated | Signature path compared with marketplace phase validation. |
| H-02 Stale JWT | Revalidated | Current-state revalidation and refresh behavior reviewed. |
| H-03 Vault root token | Revalidated | Compose, entrypoint, and client token use reviewed. |
| H-04 Sensitive logging | Revalidated | Header/body logging paths reviewed. |
| H-05 Upload/PDF DoS | Revalidated | Missing size/page/dimension controls reviewed. |
| H-06 Financial races/idempotency | Revalidated | Marketplace, profit, transaction, and retry paths reviewed. |
| H-07 Deployment race | Revalidated | Deploy state and non-CAS Vault writes reviewed. |
| H-08 DB root/migrations | Revalidated | Compose credentials and broken Alembic setup reviewed. |
| H-09 Network mismatch | Revalidated | Independent network settings reviewed. |
| H-10 Stored XSS to admin | Revalidated | Investor source, backend storage, and admin sink traced. |
| H-11 `localStorage`/refresh bearer | Revalidated | Stores, HTTP clients, and token-purpose gap reviewed. |
| H-12 CMS/KYC `v-html` | Revalidated | Raw backend fields and frontend sinks reviewed; exploitability conditional on content control. |
| H-13 Governance TOCTOU | Revalidated | UI/service/contract approval flow reviewed. |
| H-14 Trapped payments | Static-only | No dynamic contract balance test performed. |
| H-15 Issuer removal/stale compliance | Static-only | Requires contract-level state-transition validation. |
| H-16 KYC fail-open/country mismatch | Static-only | Related KYC paths reviewed, but not independently revalidated one-by-one. |
| H-17 Immutable Compliant-ID admin | Static-only | Constructor/admin surface retained from audit evidence. |
| H-18 Missing on-chain compliance | Conditional | Depends on approved RWA policy and intended enforcement model. |
| H-19 `.env`/log image exposure | Revalidated | Build context/copy behavior and log presence reviewed; real PII exposure unconfirmed. |
| M-01 Order/`sigData` mismatch | Revalidated | Client order comparison gap reviewed. |
| M-02 False on-chain confirmation | Revalidated | Client success/timeout sequencing reviewed. |
| M-03 Client KYC guards | Revalidated | Client fail-open defaults reviewed. |
| M-23 Global admin scope | Revalidated | Role model and unscoped query paths reviewed; may be intentional. |
| Remaining M-04–M-22 and L-01–L-10 | Static-only | Initial static observations; reproduce and validate individually. |

## 10. Remediation roadmap

The roadmap is ordered by dependency and risk reduction, not by calendar estimates.

### P0 — Stop direct loss, unauthorized minting, and administrator compromise

1. **Contain signed minting:** Disable or gate the self-submit signed-mint path until `C-01`, `C-02`, `H-01`, and relevant `M-22` controls are implemented.
2. **Fix payment integrity:** Implement exact total-price arithmetic, confirmed-payment state, full transaction/event verification, hash uniqueness, and atomic ledger credit (`C-02`, `C-03`, `C-06`).
3. **Close privileged contract bypasses:** Remove or govern administrator-only minting and signer replacement (`C-04`).
4. **Repair compliance authority:** Remove investor trusted-issuer grants, audit/revoke existing grants, require wallet ownership proof, and make KYC checks fail closed (`C-05`, `C-08`, `H-16`).
5. **Protect balances:** Reject negative/non-finite claims and add conditional balance updates, uniqueness, and idempotency (`C-07`, `H-06`).
6. **Rotate and remove unsafe defaults:** Replace Compose defaults, rotate potentially exposed JWT/Vault/MySQL/admin secrets, remove default admin bootstrap, and stop sensitive logging (`C-09`, `H-04`, `H-19`).

**P0 exit criteria:** No path can mint or credit without validated caller authorization, correct total payment, confirmed payment evidence, active phase/policy, and an idempotent ledger transition. Default credentials are rejected at startup. Cross-caller, replay, unrelated-transaction, negative-claim, and concurrent-request tests pass.

### P1 — Harden authentication, infrastructure, financial concurrency, and web sinks

1. Enforce current user state and token purpose; add refresh rotation/revocation and move tokens out of `localStorage` (`H-02`, `H-11`).
2. Replace Vault root runtime access with scoped service identities (`H-03`).
3. Add financial idempotency/locking and safe reconciliation across marketplace, profits, wallet, and contributions (`H-06`).
4. Make deployment single-flight and crash-recoverable with durable intent and compare-and-swap state (`H-07`).
5. Add upload/PDF resource limits and isolated processing (`H-05`).
6. Repair stored XSS, CMS/KYC HTML, API error rendering, and CSP (`H-10`, `H-12`, `M-05`).
7. Use least-privilege MySQL credentials and real pre-start migrations (`H-08`).
8. Derive all Stellar network settings from one validated selector (`H-09`).
9. Bind governance approvals to exact proposal hashes and re-read execution targets (`H-13`).

**P1 exit criteria:** Tokens cannot be reused across purpose/session/account state, Vault/MySQL access is scoped, financial retries are idempotent, deployments cannot race, uploads are bounded, and stored payload tests cannot execute script in either frontend origin.

### P2 — Complete contract governance, recovery, and compliance invariants

1. Add M-of-N governance and recovery for Compliant-ID administration (`H-17`).
2. Add treasury routing or governed rescue for trapped contract payments (`H-14`).
3. Invalidate compliance when issuer authority is removed (`H-15`).
4. Decide and enforce the on-chain compliance model for LunarXY (`H-18`).
5. Add execution-time proposal validation, upgrade timelock/deadlines, complete pause coverage, and signer-rotation events (`M-18`, `M-19`, `M-20`, `M-21`).
6. Add nonce TTL/archival tests and signature version/domain migration tests (`C-01`, `L-01`).

**P2 exit criteria:** Privileged operations require the intended threshold, stale approvals cannot execute, issuer revocation is effective, payment recovery is governed, and the approved compliance policy is enforced or explicitly documented.

### P3 — Close medium/low leads and establish continuous assurance

1. Reproduce and disposition every remaining medium/low observation with evidence.
2. Add rate limiting, reset protections, strict CORS, KYC file retention/encryption, and portfolio authorization tests.
3. Add numeric/range constraints, URL encoding, client response guards, logout cleanup, and allowance reconciliation.
4. Harden containers: non-root runtime, no reload/build tooling, read-only filesystems where possible, and resource limits.
5. Add automated security regression tests for signatures, payments, KYC, JWT lifecycle, XSS, idempotency, concurrency, deployment, and migrations.
6. Add secret/image scanning, log-redaction checks, dependency review, and deployment configuration checks.

## 11. Final recommendation

Do not deploy this system with real funds, production KYC data, or production signing keys until the P0 items and the relevant P1 controls are complete and independently verified. The current design has multiple independent paths to unauthorized value creation and compliance manipulation; fixing only the client UI or only one contract method will not make the system safe.
