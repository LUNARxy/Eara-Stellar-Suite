# Compliance model

This document describes who may attest compliance, how the attestation is represented and
invalidated, what the registry returns, and how a LunarXY token enforces it on-chain. It is the
semantic companion to [`deployment-lifecycle.md`](deployment-lifecycle.md) §"Compliance registry:
deploy Compliant-ID first, then bind the token" (deployment order and the fail-closed upgrade
window).

The source of truth is the implementation:

- `stellar_contracts/contracts/compliant-id/src/` — `contract.rs` (entry points), `admin.rs`
  (committee, proposals, timelock), `governance.rs` (proposal digests), `upgrade.rs`, `event.rs`,
  `storage_types.rs` (`UserComplianceRecord`, errors, bounds).
- `stellar_contracts/contracts/lunarxy-token/src/compliance.rs` — registry storage, fail-closed read,
  registry-change proposal; `contract.rs` for the call sites.
- `apitokenStellar/api/v1/services/compliance.py` — the backend's use of the registry (writes with the
  platform issuer, country comparison, cache correction).
- `stellar_contracts/scripts/deploy-compliant-id.sh` — the Compliant-ID deployment entry point.

If this document and the code disagree, the code wins and this document is wrong.

## 1. Two contracts, two roles

| Contract | Role | Authority |
|---|---|---|
| `compliant-id` | Authoritative attestation registry: trusted issuers, per-wallet certificates, restricted countries, pause. | A 3–5 member administrator committee with an M-of-N threshold. |
| `lunarxy-token` | Enforces the registry before any holder position moves or is created. Stores one registry address, set at construction. | Its own administrator committee; the registry is configured at construction and later changes only by threshold proposal and timelock. |

The database (`users.kyc_valid`) is a cache. It carries no authority: the backend re-reads the
registry on every sensitive decision and corrects or denies on a mismatch.

## 2. Who may attest

There are two distinct privileges and they are never conflated:

- **Administrator** — governs the registry itself (committee, pause, upgrade, issuers, restricted
  countries).
- **Trusted issuer** — writes compliance certificates. Being an issuer grants nothing else, and
  approving an investor's KYC never adds that investor's wallet as an issuer. The platform holds one
  dedicated issuer key in Vault (`eara/platform/compliance-admin`) and every record is attributed to
  it.

### 2.1 Administrator committee

`__constructor(admins: Vec<Address>, threshold: u32)`:

- `admins` must contain **3 to 5 distinct** addresses (`MIN_ADMINS = 3`, `MAX_ADMINS = 5`).
- `threshold` must be `1..=admins.len()`.
- The constructor panics on a wrong size, a zero/oversized threshold or a duplicate address. There is
  no single-admin key and no default threshold.

The set bounds are re-checked when an add/remove proposal is created **and** when it executes, so a
committee cannot drift outside 3–5 or below its own threshold. `execute_admin_proposal` also refuses a
removal that would leave fewer administrators than the threshold.

### 2.2 What requires a proposal

| Change | Entry points | Threshold | Timelock | Executes |
|---|---|---|---|---|
| Add administrator | `propose_add_admin`, `approve_admin_proposal`, `execute_admin_proposal`, `cancel_admin_proposal`, `get_admin_proposal`, `get_admin_proposal_hash` | yes | yes | explicit `execute_*` inside the window |
| Remove administrator | same family | yes | yes | explicit |
| Rotate one administrator | `propose_rotation`, `approve_rotation_proposal`, `execute_rotation_proposal`, `cancel_rotation_proposal`, `get_rotation_proposal`, `get_rotation_proposal_hash` | yes | yes | explicit |
| Pause / unpause the registry | `propose_pause`, `propose_unpause`, `approve_pause_proposal`, `execute_pause_proposal`, `cancel_pause_proposal`, `get_pause_proposal`, `get_pause_proposal_hash` | yes | **no** | explicit, as soon as the approvals exist |
| Upgrade the WASM | `propose_upgrade`, `approve_upgrade`, `execute_upgrade`, `cancel_upgrade`, `get_upgrade_proposal`, `get_upgrade_proposal_hash` | yes | yes | explicit |
| **Add/remove a trusted issuer** | `propose_issuer_change`, `approve_issuer_change`, `execute_issuer_change`, `cancel_issuer_change`, `get_issuer_proposal`, `get_issuer_proposal_hash` | yes | yes | explicit |
| **Add/remove a restricted country** | `add_restricted_country`, `remove_restricted_country` | **no — one administrator** | no | immediately |

Timelock and validity:

- `DEFAULT_GOVERNANCE_TIMELOCK = 72 * 60 * 60` (72 h), stored per contract under
  `DataKey::GovernanceTimelock` (`get_governance_timelock`). A deployment may shorten it in
  development by writing that key; the code does not expose a setter.
- `PROPOSAL_VALIDITY = 7 * 24 * 60 * 60` (7 days) from proposal time. After it, approvals and
  execution return/panic `ProposalExpired` and the change must be re-proposed.
- Pause is deliberately **not** timelocked: an emergency deny should not wait 72 h. It is still
  threshold-gated, and an unpause runs through the same machine.
- Add and remove share one open `AdminProposal` slot; rotation, pause, upgrade and issuer changes each
  have their own (`DataKey::{AdminProposal,RotationProposal,PauseProposal,UpgradeProposal,IssuerProposal}`).
  Proposing into an occupied add/remove, rotation, pause or issuer slot returns `ProposalActive` while
  the stored proposal is still valid; an upgrade slot returns
  `panic!("an upgrade proposal is already active")` unless the stored proposal has already expired,
  and an issuer slot may likewise be replaced once expired, which lets a new proposal replace a dead
  one. Cancelling a valid proposal is restricted to its proposer; for issuer changes a non-proposer
  administrator gets `NotProposer` (the other families return `NotAdmin`), and once an issuer proposal
  has expired any administrator may cancel it.

### 2.3 Proposal digests

Every `approve_*` and `execute_*` takes a `BytesN<32>` digest of the proposal the signer reviewed.
The contract recomputes it from stored state and returns `ProposalHashMismatch` when the two differ,
so an approval can never land on a proposal whose content changed after it was displayed. Layout
(`governance.rs`):

```text
sha256( "CID-GOV" | layout_version:u8 (=1) | kind:u8 | body... )
```

| kind | family | body |
|---|---|---|
| 1 | add/remove admin | action `u32` (1 add, 2 remove), target `Address` |
| 2 | pause/unpause | action `u32` (1 pause, 2 unpause) |
| 3 | upgrade | wasm_hash `BytesN<32>` |
| 4 | rotation | old_admin `Address`, new_admin `Address` |
| 5 | issuer change | action `u32` (1 add, 2 remove), issuer `Address` |

Proposer, approvals, `execute_after` and `expires_at` are excluded because approvals are appended as
the proposal advances. A console that rebuilds these digests off-chain must reproduce the layout
byte-for-byte; a mismatch fails closed.

### 2.4 Invalidation of open proposals

Each proposal stores `committee_epoch` and `threshold_snapshot`. Both are re-checked before an approval
is recorded and again before execution; a mismatch returns `GovernanceChanged`. Executing an add,
remove or rotation bumps `GovernanceEpoch`, so every other open proposal becomes stale: its stored
epoch no longer matches and any approval or execution against it returns `GovernanceChanged` until it
is re-proposed. The executed family's own slot is cleared immediately. An issuer-change execution
does not bump the epoch — the committee did not change — but it does re-validate the current trusted
set, so an add of an already-trusted issuer or a removal of an absent one fails closed instead of
silently applying a stale intent.

A proposal also carries an `expires_at` (proposal time + `PROPOSAL_VALIDITY`, 7 days). Once the ledger
timestamp is past it the proposal authorizes nothing: `approve_*` refuses with `ProposalExpired`
instead of recording consent, execution refuses, and the slot can be reused. On the registry, an
expired issuer proposal may be replaced by a fresh proposal from any administrator; while it is still
valid only its proposer may cancel it (`NotProposer` otherwise), but after expiry any administrator
may clear it. On the token, replacing an expired recovery or registry proposal emits a
`*ProposalSuperseded` event with the previous proposer and reviewed digest before the slot is
overwritten, so the superseded intent stays auditable.

### 2.5 Recovery

- **Lost administrator, set still meets threshold:** propose a `rotation` from the lost address to a
  replacement (`propose_rotation`). It is timelocked and requires the threshold, then the remaining
  administrators execute it. The administrator count is unchanged.
- **Lost administrator, removal needed:** an add/remove proposal works only while the resulting set
  stays within 3–5 and at or above the threshold. Removing below the threshold is
  `InvalidAdminSet`; add the replacement first, then remove.
- **Compromised issuer:** removal is itself a governed change. An administrator opens
  `propose_issuer_change(..., IssuerAction::Remove, issuer)`, the committee approves, and after the
  timelock `execute_issuer_change` applies it. Once executed it takes effect immediately for reads —
  every read re-checks the certificate's issuer against the trusted set, so the removed issuer's
  existing certificates stop counting without touching the records. Removal is not instant because a
  single administrator can no longer change the set; rotating an administrator or pausing the registry
  are the faster emergency levers.
- **Paused registry:** unpause requires the threshold. While paused, reads deny and `set_compliance`
  is refused; only the deny-only writes (revoke, suspend) still land.

Events cover every step: `AdminProposalCreated` / `AdminProposalApproved`, `AdminAdded` /
`AdminRemoved`, `RotationProposed` / `RotationApproved` / `AdminRotated`, `PauseProposed` /
`UnpauseProposed` / `PauseProposalApproved` / `Paused` / `Unpaused`, `UpgradeProposed` /
`UpgradeApproved` / `UpgradeExecuted`, `IssuerProposalCreated` / `IssuerProposalApproved` /
`IssuerChangeExecuted` / `IssuerProposalCancelled` / `IssuerProposalSuperseded`, plus the `*Cancelled`
events and `TrustedIssuerAdded` / `TrustedIssuerRemoved` / `CountryRestricted` / `CountryUnrestricted`.
Record writes emit `ComplianceUpdated`.

### 2.6 Mainnet governance profile (product decision)

Mainnet is deferred (D-08, see [`security-traceability.md`](security-traceability.md)), but the
governance profile to apply when it is configured is decided:

| Parameter | Value |
|---|---|
| Administrators | 5 |
| Threshold | 3 |
| People | five distinct individuals, one key each |

- **Bootstrap uses the constructor.** The registry is deployed with
  `__constructor(admins, threshold)`, so the five addresses and threshold `3` are set in the
  deployment transaction. There is no single-admin bootstrap and no post-deploy initialise call. The
  constructor bound is 3–5 distinct administrators (§2.1), so 5 is the maximum the contract accepts.
- **Every later change is governed.** Adding, removing or rotating an administrator, upgrading the
  WASM and adding or removing a trusted issuer all require the M-of-N threshold plus the 72 h
  timelock and the 7-day proposal window (§2.2, §2.3). Pause stays immediate but still needs the
  threshold. Restricted-country changes remain single-administrator (§7).
- **The token should use the same 5/3 profile** unless separate committees are decided for the token
  and the registry. The token constructor accepts 3–10 administrators and a threshold of
  `1..=admins.len()`, so 5/3 is inside both contracts' bounds. A token committee at `threshold = 1`
  still lets one person change the registry after the timelock (§5.4); the 5/3 profile is what makes
  the "one administrator cannot change it" property real.
- This is a profile, not a roster: the five people, their key custody and the deployment date are
  operational decisions and are deliberately not recorded here.

## 3. The certificate

`set_compliance` stores one `UserComplianceRecord` per wallet:

| Field | Meaning |
|---|---|
| `status` | `Unverified`, `Verified`, `Suspended`, `Revoked`. |
| `level` | Attestation level. Writes reject `0` with `InvalidLevel`. |
| `expires_at` | Ledger timestamp after which the certificate stops counting. Writes reject a value `<= now` with `InvalidExpiration`. |
| `country_code` | `Symbol` country of the subject at write time. |
| `issuer` | The authority that wrote the record. A read requires it to still be trusted. |
| `epoch` | The subject's epoch at write time. A read requires it to equal the current epoch. |

### 3.1 Read validity

`certificate_is_valid` requires **all** of the following; any failure denies:

1. the registry is not paused,
2. `status == Verified`,
3. `level >= min_level`,
4. `expires_at > ledger.timestamp` (an expired certificate denies),
5. `record.epoch == subject_epoch`,
6. `record.issuer` is currently in the trusted set.

`get_compliance` is the exception: it returns the **raw stored record** and performs none of these
checks. Use it to display or compare the record (the backend does this for the order-country
comparison), never as a compliance decision.

### 3.2 Epoch and O(1) invalidation

The epoch is per subject (`DataKey::SubjectEpoch(user)`), starting at `0` when absent.

| Write | Epoch |
|---|---|
| `revoke_user` when the record is not already `Revoked` | bumped (`+1`) |
| `set_compliance` with `Verified` when the previous record was `Revoked` (re-admit) | bumped (`+1`) |
| `revoke_user` on an already `Revoked` record | unchanged |
| `suspend_user` | unchanged |
| `set_compliance` with any other transition | unchanged |

Because the read compares the certificate's epoch to the subject's current epoch, a revoke or a
re-admit makes every earlier certificate for that subject fail **without scanning any record** — the
cost is one extra read, independent of how many records exist. `suspend_user` does not need an epoch
bump: it rewrites the single record's status to `Suspended`, which the status check already denies,
and it preserves the previous level, expiry and country.

Removing an issuer is also O(1) per read for the same reason: the issuer check is a set membership
test, not a scan of certificates.

### 3.3 Pause interaction

While paused:

- `is_compliant` and `check_compliance_with_country` return `false`.
- `set_compliance` returns `Paused` (issuance is refused).
- `revoke_user` and `suspend_user` are **not** gated by the pause flag; they only reduce access, and
  the read denies anyway.
- `is_trusted_issuer` reads the trusted set and is not gated, so configuration stays inspectable.

## 4. Entry points and their results

`CompliantIdError` values referenced below live in `storage_types.rs`.

| Entry point | Auth | Succeeds when | Fails with |
|---|---|---|---|
| `set_compliance(issuer, user, status, level, expires_at, country_code)` | `issuer.require_auth()` + trusted issuer | issued a certificate signed by `issuer`, stamped with the current subject epoch | `Paused` 11, `NotTrustedIssuer` 2, `InvalidLevel` 4, `InvalidExpiration` 5 |
| `suspend_user(issuer, user)` | issuer | record rewritten to `Suspended`, level/expiry/country kept | `NotTrustedIssuer` 2, `UserNotFound` 3 |
| `revoke_user(issuer, user)` | issuer | record rewritten to `Revoked`; epoch bumped unless already revoked | `NotTrustedIssuer` 2, `UserNotFound` 3 |
| `get_compliance(user)` | none (view) | returns the raw `UserComplianceRecord` | `UserNotFound` 3 |
| `get_subject_epoch(user)` | none (view) | returns the current epoch (`0` if never bumped) | — |
| `is_compliant(user, min_level)` | none (view) | `true` only when every condition in §3.1 holds | never errors; `false` on anything else, including no record |
| `check_compliance_with_country(user, min_level)` | none (view) | `is_compliant` **and** the certificate's `country_code` is not in the restricted list | never errors; `false` on anything else |
| `is_trusted_issuer(issuer)` | none (view) | issuer is in the trusted set | never errors |
| `propose_issuer_change(proposer, action, issuer)` / `approve_issuer_change(approver, hash)` / `execute_issuer_change(caller, hash)` / `cancel_issuer_change(caller)` | administrator | governed set change, events emitted | `NotAdmin` 1, `AlreadyTrustedIssuer` 7 / `IssuerNotFound` 8 at propose or execution, `ProposalActive` 18, `NoActiveProposal` 19, `AlreadyApproved` 20, `InsufficientApprovals` 21, `TimelockNotElapsed` 22, `ProposalExpired` 23, `GovernanceChanged` 24, `ProposalHashMismatch` 25 |
| `get_issuer_proposal()` / `get_issuer_proposal_hash()` | none (view) | active issuer proposal and its digest, or `None` | — |
| `add_restricted_country(admin, code)` / `remove_restricted_country(admin, code)` | administrator | list updated, event emitted | `NotAdmin` 1, `CountryAlreadyRestricted` 9 / `CountryNotRestricted` 10 |
| `get_trusted_issuers()` / `get_restricted_countries()` | none (view) | current lists | — |
| `is_country_restricted(code)` | none (view) | membership test | — |

Behaviour worth naming explicitly:

- **`check_compliance_with_country` takes no country argument.** It compares the *certificate's*
  `country_code` against the registry's restricted list. Matching the record's country to the
  *order's* country is a backend responsibility: `compliance.assert_wallet_compliance` calls
  `check_compliance_with_country` and then reads `get_compliance` and requires
  `record["country_code"].upper() == expected_country.upper()`. Both halves must pass; either denies.
- **Country is attested, then frozen into the certificate.** Changing a subject's country means
  writing a new certificate; the read never consults user data.
- **A missing record is `false`, not an error.** `is_compliant` / `check_compliance_with_country`
  return `false`; `get_compliance` / `suspend_user` / `revoke_user` return `UserNotFound` (`3`).
- **`suspend_user` and `revoke_user` overwrite `issuer`.** The record is re-attributed to the issuer
  that suspended or revoked it, so the read's issuer check applies to that authority.

### 4.1 Level and country floor

- Level `0` is not a valid attestation; writes reject it. Level `>= 1` is accepted at write time.
- Reads take `min_level` from the caller. A certificate with `level < min_level` denies even if it is
  otherwise valid.
- The LunarXY token and the backend both use **1** (`MIN_COMPLIANCE_LEVEL = 1`,
  `DEFAULT_COMPLIANCE_LEVEL = 1`). Because `min_level` is a call argument, raising the token's floor
  requires a token upgrade, not a registry change; the registry still accepts higher levels for
  other consumers.
- Restricted countries are an additional deny list evaluated only by
  `check_compliance_with_country`. `is_compliant` ignores it.

## 5. LunarXY enforcement

### 5.1 Stored registry

The token stores one address under `DataKey::ComplianceRegistry` (`get_compliance_registry()`) and
exposes `get_min_compliance_level()` (always `1`). The address is a constructor argument, so a
freshly deployed token is bound to its registry in the deployment transaction: it can check
compliance immediately, there is no single-admin setter and no post-deploy initialise call. A live
contract upgraded from a revision that predates the 8-argument constructor has **no** registry yet
and fails closed until the committee executes a registry proposal (§5.4, §6).

The same constructor takes the mint signer key (`BytesN<32>`) and the initial payment-token
allowlist (`Vec<Address>`), so a new token can also mint and accept payments without a proposal.
All three values are validated before anything is written: the registry cannot be the token's own
address, the signer key must be a canonical, non-zero, non-small-order Ed25519 point, and the
allowlist cannot contain duplicates or the token's own address (an empty allowlist is accepted for a
fiat-only token).

Construction is not a governance bypass for later edits. Replacing the registry uses the
`propose_/approve_/execute_compliance_registry` family (§5.4), replacing the signer key uses
`propose_/approve_/execute_signer_rotation`, and adding or removing a payment token uses
`propose_add_payment_token` / `propose_remove_payment_token` with
`approve_payment_token_proposal`. Registry and signer changes carry the M-of-N threshold and the
72 h timelock with an explicit `execute_*`; payment-allowlist changes need the threshold and are
applied when the last approval lands (no timelock, no separate execute step).

One asymmetry with the proposal path: `__constructor` stores the registry address as given and does
not call `is_compliant` on it, while `propose_compliance_registry` probes the candidate. A
wrong-but-well-formed address is therefore accepted at construction and every movement fails closed
afterwards. The backend narrows that risk by deriving the address from configuration and refusing a
missing, malformed or wrong-network registry before it deploys (`resolve_compliance_registry`).

### 5.2 Where the registry is consulted

`compliance::require_compliant(account)` is called before any balance or supply mutation:

| Entry point | Addresses validated |
|---|---|
| `transfer(from, to, amount)` | `from` and `to` |
| `transfer_from(spender, from, to, amount)` | `from` and `to` |
| `burn(from, amount)` | `from` — the holder whose position is destroyed |
| `burn_from(spender, from, amount)` | `from`; the spender is only an authorized caller, not a holder |
| `user_mint(caller, ...)` | `caller` — this entry point has no recipient parameter, it credits `caller` |
| `user_mint_with_token(caller, ...)` | `caller` — same |

Ordering inside `transfer` / `transfer_from` / `burn` / `burn_from`: `require_auth`, token pause,
amount check, freeze checks, registry reads, then balances. Inside `user_mint` /
`user_mint_with_token`: `require_auth`, token pause, amount and total checks, freeze check, registry
read, supply capacity, then signature verification and the nonce write. A denied account therefore
consumes no nonce, moves no balance, burns nothing and mints nothing.

The M-of-N recovery actions (`execute_recovery` burn and sweep) are **not** gated by the registry.
They are the emergency route: a committee-approved burn must remain possible when the registry is
paused, unreachable or has already suspended the target, which is often why the recovery is needed.
They already require the administrator threshold, the committee epoch, a reviewed proposal digest and
the same 72 h timelock / 7-day expiry as the other token proposals, and the ordinary `burn` /
`burn_from` paths stay closed. Do not extend the compliance check into recovery without revisiting
that tradeoff.

### 5.3 Fail-closed matrix

Every outcome other than an explicit successful `true` denies the action:

| Situation | Result |
|---|---|
| No registry stored | panic `compliance registry not configured` |
| Registry address is not a contract, or the call reverts | `is_compliant` read fails ⇒ panic `address is not compliant` |
| Registry answers `false` | panic `address is not compliant` |
| Registry answers `true` but `is_paused()` answers `true` | panic `compliance registry is paused` |
| Registry answers `true` and has no `is_paused` entry point | allowed to continue; `is_compliant` still gates |
| Registry is unreachable (timeout / missing contract) | the pause probe is treated as "not paused", then `is_compliant` fails ⇒ denied |

The pause probe tolerates a failed `is_paused` call so a registry predating the pause feature still
works. That is not a fail-open: `is_compliant` must succeed immediately after, so an unreachable
registry is denied by the compliance read either way. A registry that publishes `is_paused` is
authoritative for it.

The matrix applies unchanged to `transfer`, `transfer_from`, `burn`, `burn_from` and both mint paths:
they all call the same `compliance::require_compliant` helper, so there is one deny table, not six.

### 5.4 Changing the registry address

Entry points on the token: `propose_compliance_registry(proposer, new_registry)`,
`approve_compliance_registry(approver, proposal_hash)`,
`execute_compliance_registry(caller, proposal_hash)`, `cancel_compliance_registry(caller)`,
`get_compliance_proposal()`, `get_compliance_proposal_hash()`.

- One shared proposal. Proposing while one is open panics; an expired proposal authorizes nothing —
  approvals against it are refused, a new one may replace it without a cancel, and the replacement
  emits `ComplianceProposalSuperseded` with the previous proposer and digest.
- Any current administrator may propose; the proposer's approval is recorded immediately.
- `propose` and the execution path both probe the proposed contract by calling `is_compliant` on it
  with this token's own address as the subject (level 1). An address that does not answer is rejected,
  so a typo cannot freeze every movement; a live address that answers `false` is accepted, because the
  proposer may simply not be compliant.
- The digest is layout kind **10** (`new_registry Address`), recomputed and compared before every
  approval and again before execution.
- `committee_epoch` and `threshold_snapshot` are re-checked at approval and at execution
  (`governance committee changed` / `governance threshold changed` otherwise).
- **The change is timelocked and expiring, and reaching the threshold only records the last
  approval.** `execute_compliance_registry` applies it between `execute_after` (proposal time + the
  governance timelock, 72 h by default) and `expires_at` (proposal time + 7 days); before the window
  it panics `registry change timelock not elapsed`, after it `registry change proposal expired`.
  Execution refuses fewer approvals than the snapshot, and revalidates that the address is still
  different from the configured one and still answers `is_compliant`. With a committee configured at
  `threshold = 1`, a single administrator can still change the registry after the timelock — the
  guarantee is "the threshold configured on this token plus a 72 h review window", not "always more
  than one person". Deploy with a threshold above 1 for the documented property to hold.
- Emits `ComplianceProposalCreated` (with the window), `ComplianceProposalApproved`,
  `ComplianceRegistryChanged` (old, new, approvals) and `ComplianceProposalCancelled`.

## 6. Deployment order and the fail-closed window

The order is fixed for a fresh deployment:

1. **Deploy or upgrade Compliant-ID first.** Record the contract id.
2. **Ensure the platform issuer is trusted** on that registry. This is a governed change: an
   administrator opens `propose_issuer_change(proposer, IssuerAction::Add, platform_issuer)`, the
   committee approves, and after the 72 h timelock any administrator executes it (driven by the
   admin console's *Trusted Issuer Governance* panel or by
   `stellar_contracts/scripts/set-issuer.sh`). The backend no longer adds it: a KYC approval against a
   registry where the platform issuer is missing fails closed with a 409 pointing at the governance.
3. **Deploy the token with that address in the constructor.** `--compliance-registry` in
   `stellar_contracts/scripts/deploy.sh`, and for an invest the backend derives it from
   `COMPLIANT_ID_CONTRACT_ID` for the active network. The constructor stores it directly: no
   proposal, no timelock, and the token does not start inside the fail-closed window.

The second path still exists and is the only one for a live contract upgraded from a revision without
the 8-argument constructor — it has no registry stored and starts inside the fail-closed window:

1. **Propose the registry on the token** with `propose_compliance_registry`. This fails if the address
   does not answer `is_compliant`.
2. **Approve until the threshold is reached, wait out the 72 h timelock, then execute.** Neither the
   last approval nor the threshold applies the change: `execute_compliance_registry` does, inside the
   `[execute_after, expires_at]` window. The admin console offers that call
   (`executeComplianceRegistry` in `LunarxyAdminGovernance.vue` / `LunarxyAdminService.ts`), so the
   operator reads `get_compliance_proposal_hash` and executes from the console; no manual signing is
   required.

Constructor binding is the trusted deployment act and deliberately skips that committee review, which
is also why it skips the liveness probe (§5.1). A fresh deployment is therefore usable immediately,
while an upgraded live token cannot `transfer`, `transfer_from`, `user_mint` or `user_mint_with_token`
until the registry proposal executes. Do not create or move holder positions in that window; the
treasury is not exempt. The failure is the contract panic `compliance registry not configured`; the
backend surfaces it as a failed transaction, not a compliance verdict.

Rollback has no bypass. To move to a different registry, run the same proposal against the new address;
to recover from a bad address, propose a working one. Removing the check is not an option and no
"temporarily unchecked" path exists.

## 7. Current limitations

These are deliberate, known gaps in the current revision — document them rather than implying
otherwise:

1. **Restricted-country management is single-administrator.** `add_restricted_country` and
   `remove_restricted_country` each need one current administrator and are not timelocked. The M-of-N
   machine covers **administrators, pause, upgrade, rotation and trusted issuers** on the registry, and
   the **registry address** on the token. A compromised administrator key can therefore restrict a
   country without a second approval. Rotating the committee (rotation proposal) is the mitigation.
2. **Registry changes require M-of-N plus a 72 h review window**, and recovery likewise; a committee
   at `threshold = 1` is still one person's signature, and the window is a delay, not a second
   reviewer.
3. **`threshold = 1` is accepted by the constructor.** The "one administrator cannot change it"
   property assumes a threshold above 1.
4. **The token's compliance floor is compiled in** (`MIN_COMPLIANCE_LEVEL = 1`); raising it requires a
   token upgrade.
5. **Committee recovery and seizure are not registry-gated** (see §5.2). Ordinary `burn` and `burn_from` are.
6. **The registry address probe is a best-effort liveness check**, not a schema check. It proves the
   address answers `is_compliant`, not that it is the registry you intended; the digest and the
   committee review are the controls against a wrong-but-live address.

## 8. Tests

Contract tests live in `stellar_contracts/contracts/<contract>/src/test.rs` and run with `cargo test`.
Backend tests live in `apitokenStellar/tests/` and run with `uv run pytest`. The authoritative
traceability is [`security-test-matrix.md`](security-test-matrix.md); these are the compliance ones:

| Behaviour | Test |
|---|---|
| Single administrator cannot change the committee | `compliant-id:test_single_admin_cannot_change_registry` |
| Admin change is timelocked and emits an event | `compliant-id:test_admin_change_timelocked_and_emitted` |
| Lost administrator is recovered by rotation | `compliant-id:test_lost_administrator_recovery` |
| Removal cannot drop below the minimum set | `compliant-id:test_remove_admin_respects_minimum_set` |
| Committee change invalidates open proposals | `compliant-id:test_committee_change_invalidates_open_proposals` |
| Digest mismatch and duplicate approval are rejected | `compliant-id:test_proposal_hash_mismatch_rejected`, `test_duplicate_approval_rejected` |
| Pause/unpause need the threshold; unpause needs a pause | `compliant-id:test_pause_and_unpause_require_threshold`, `test_unpause_requires_paused_state` |
| Upgrade is timelocked and hash-bound | `compliant-id:test_upgrade_is_timelocked_and_hash_bound` |
| Issuer change needs threshold and timelock; digest-bound | `compliant-id:test_issuer_change_adds_after_threshold_and_emits`, `test_issuer_change_requires_threshold`, `test_issuer_change_timelocked`, `test_issuer_change_expires`, `test_issuer_change_hash_mismatch_rejected`, `test_issuer_change_duplicate_approval_rejected` |
| Issuer change is revalidated and stale after a committee change | `compliant-id:test_issuer_change_revalidated_at_execution`, `test_remove_issuer_change_revalidated_at_execution`, `test_issuer_change_stale_committee_rejected` |
| Issuer proposal slot is single; cancel is proposer-only | `compliant-id:test_issuer_change_proposal_slot_is_single`, `test_cancel_issuer_change_only_by_proposer` |
| Removed issuer's certificate is ignored | `compliant-id:test_removed_issuer_certificate_ignored` |
| Epoch advance invalidates earlier certificates | `compliant-id:test_epoch_advance_invalidates_certificates` |
| Invalidation is O(1) with many records | `compliant-id:test_epoch_advance_o1_with_many_records` |
| Issuer write path, level, expiry, suspend, revoke | `compliant-id:test_set_compliance*`, `test_suspend_user*`, `test_revoke_user*` |
| Country-aware read and restricted country | `compliant-id:test_check_compliance_with_country_*` |
| Transfers validate both sides | `lunarxy-token:test_transfer_to_non_compliant_refused`, `test_transfer_by_non_compliant_holder_refused`, `test_transfer_from_non_compliant_sender_refused`, `test_transfer_from_non_compliant_recipient_refused` |
| Mints validate the caller/recipient | `lunarxy-token:test_mint_to_non_compliant_refused`, `test_mint_with_token_to_non_compliant_refused` |
| Paused, unreachable and unset registries deny | `lunarxy-token:test_registry_pause_blocks_token_movement`, `test_registry_unreachable_denies_movement`, `test_registry_not_configured_denies_movement` |
| A registry without `is_paused` still enforces compliance | `lunarxy-token:test_registry_without_pause_entry_point_still_enforces_compliance` |
| Registry change needs the threshold and emits an event | `lunarxy-token:test_registry_address_change_requires_threshold` |
| Registry approval is digest-bound; proposer-only cancel | `lunarxy-token:test_registry_change_approval_binds_to_the_digest`, `test_registry_change_requires_admin`, `test_registry_change_cancel_only_by_proposer` |
| KYC neither grants issuer authority nor changes the issuer | `apitokenStellar/tests/test_kyc_compliance.py::test_kyc_approval_writes_platform_attributed_record`, `::test_kyc_approval_fails_closed_when_platform_issuer_is_untrusted` |
| Investor issuer grants are reported for governance and reissued | `apitokenStellar/tests/test_compliance_issuer_grants.py::test_run_reports_and_reissues_idempotently`, `::test_dry_run_plans_without_writing` |
| A cached `kyc_valid` never overrides the chain | `apitokenStellar/tests/test_compliance.py::test_cached_kyc_does_not_override_chain` |
| A registry failure denies rather than allows | `apitokenStellar/tests/test_compliance.py::test_registry_failure_denies`, `test_compliance_issuer_grants.py::test_unreadable_registry_fails_closed` |
| A country mismatch is denied; the country-aware check is used | `apitokenStellar/tests/test_compliance.py::test_country_mismatch_denied`, `::test_approval_uses_country_aware_check` |

### Re-verifying this document

Run from the repository root after touching either contract or the compliance services:

```bash
cd stellar_contracts && cargo test -p compliant-id && cargo test -p lunarxy-token
cd ../apitokenStellar && uv run pytest tests/test_compliance.py tests/test_kyc_compliance.py \
  tests/test_compliance_issuer_grants.py
```

Then re-read `compliant-id/src/contract.rs` and `lunarxy-token/src/compliance.rs` against §2–§6. A
diff between this document and those files is a documentation bug; the code wins.
