# Governance console: review before signing

The admin governance console (`superWebAdminStellar/src/components/LunarxyAdminGovernance.vue` for a
LunarXY token, `CompliantIdAdminGovernance.vue` for the Compliant-ID registry) never signs an
approval for content it has not just read back from the contract. This document records the binding,
the digest layouts and the one operational consequence: each console and the contract it drives must
be deployed together.

## Flow

1. **Display.** `getContractState()` reads each active proposal and its digest
   (`get_*_proposal_hash`). `buildProposalReview()` turns that into the review the administrator
   sees: target, destination, amount, WASM hash, proposer, approvals and the proposal hash.
2. **Re-read.** On *Approve*, `signProposalApproval()` calls `getContractState()` again, immediately
   before signing, and rebuilds the review from that fresh read.
3. **Compare.** `verifyProposalReview()` aborts, and nothing is signed, when:
   - the proposal is gone (`missing`),
   - a recovery or registry proposal reports no execution window (`window-unavailable`, which
     identifies a pre-D-10 contract),
   - it is past `expiresAt` (`expired`),
   - the contract did not return a digest (`digest-unavailable`),
   - the contract digest differs from the digest computed from the displayed values
     (`onchain-mismatch`), or
   - any field changed, or the digest changed, since it was displayed (`changed`, with the
     differing fields listed).
4. **Confirm.** The confirmation prompt lists the exact values and the proposal hash.
5. **Sign.** The approval passes that hash; the contract recomputes it from stored state and refuses
   the approval when it differs (`proposal hash mismatch`).

Steps 3 and 5 are independent: the console check catches a stale display before the wallet is
touched, and the contract check catches anything that changed after the signature was produced.

## Digest layout

`stellar_contracts/contracts/lunarxy-token/src/governance.rs` and
`superWebAdminStellar/src/services/stellar/proposalDigest.ts` implement the same layout. Each value
is XDR-encoded, so concatenation is unambiguous.

```text
sha256( "LXY-GOV" | layout_version:u8 (1) | kind:u8 | body... )
```

| kind | id | body |
|---|---|---|
| upgrade | 1 | `wasm_hash` BytesN\<32\> |
| admin | 2 | action u32 (1 add, 2 remove), target Address |
| threshold | 3 | new_threshold u32 |
| unpause | 4 | — |
| freeze | 5 | action u32 (1 freeze, 2 unfreeze), target Address |
| seizure | 6 | target Address, destination Address, amount i128 |
| payment_token | 7 | action u32 (1 add, 2 remove), token Address |
| signer_rotation | 8 | `new_signer` BytesN\<32\> |
| recovery | 9 | kind u32 (1 burn, 2 sweep), target Address, amount i128, execute_after u64, expires_at u64 |
| compliance_registry | 10 | new_registry Address |

`proposer` and `approvals` are excluded on purpose: approvals are appended as a proposal advances, so
the digest has to stay stable across them. The domain separator and the kind byte keep digests of
different proposal families apart.

`LAYOUT_VERSION` remains `1`. The kind-9 body gained its two trailing `u64` fields with D-10 without
bumping the shared version byte: bumping it would change every digest, including an open signer
rotation (kind 8) whose approvals are already being collected. Kinds 1–8 and 10 are byte-for-byte
unchanged, so a pending rotation keeps its digest; only recovery (kind 9) is new.

The console implements the new kind-9 body: `RecoveryProposal.executeAfter` / `expiresAt` are hashed
after the amount, so an approval covers the exact window the action can run in. The shared golden
vector is the burn of 1000 on `GAAAA…WHF` with a 72 h timelock and 7-day validity, which both sides
pin:

```text
09b56a348a0bdfb734388d77363f409289b103b68ed674e169b4154f0e09cb17
```

`ComplianceRegistryProposal` also carries the window, but kind 10 does **not** bind it; the contract
revalidates timelock and expiry at execution, so an open registry proposal keeps its digest. The
console shows the window, calls `LunarxyAdminService.executeComplianceRegistry` (which signs
`execute_compliance_registry(caller, proposal_hash)`) and gates it on the window.

Golden vectors are pinned on both sides — `test::test_golden_proposal_digests` in the contract and
`tests/governanceGuard.test.ts` in the console. A change to either implementation without the other
fails one of those tests.

## Deployment consequence

Approvals gained a `proposal_hash: BytesN<32>` argument and the contract gained ten
`get_*_proposal_hash` view functions. D-10 then added
`execute_compliance_registry(caller, proposal_hash)`, a timelock/expiry window on recovery and
registry proposals, and the two `u64` fields to digest kind 9. The ABI therefore changed again:

- **Do not** deploy the new console against an already-deployed contract: the kind-9 digest the
  console computes no longer matches the contract's stored proposal, so a recovery approval is
  rejected with `proposal hash mismatch`; and a recovery or registry proposal that reports no
  execution window is refused before signing (`window-unavailable`), because that identifies a
  contract that predates D-10. For the registry this matters even though kind 10 is unchanged: the
  old contract applies the change at threshold, so the window check is what keeps the new console
  from authorising it. All of it is fail-closed — nothing is signed into effect and nothing is lost.
- **Do not** upgrade the contract while keeping the old console: the old console signs recovery
  approvals with the old kind-9 body (rejected), and it still believes a registry approval applies
  itself, so it never calls `execute_compliance_registry` and the registry never changes.

Deploy both together. Redeploying the console requires no rebuild-time contract address for LunarXY
(the console resolves the contract per invest at runtime); the constraint is on the pair of versions,
not on the build.

The compliance registry is a constructor argument, with a fixed deployment order and no fail-closed
window on a fresh token. The current `lunarxy-token` stores the registry, the invest signer key and
the initial payment-token allowlist in `__constructor` (eight arguments), so a newly deployed token
can check compliance and verify mints immediately — no proposal, no 72 h timelock, no separate
initialise call. Deploy the Compliant-ID contract first, record its address, and let the backend
derive it from `COMPLIANT_ID_CONTRACT_ID` for the active network; the backend refuses to deploy when
that value is missing, malformed, or belongs to another network.

Changing the registry on a live token is still governed: `propose_compliance_registry` probes the
candidate with `is_compliant`, `approve_compliance_registry` collects the M-of-N threshold, and
`execute_compliance_registry` applies it inside `[execute_after, expires_at]` (72 h timelock, 7-day
window, digest kind 10). Reaching the threshold only records the last approval, and a single
administrator cannot make the change unless the token's threshold is 1.

That proposal path is the **only** path for a contract upgraded from a revision that predates the
eight-argument constructor: it has no registry stored and every `transfer`, `transfer_from`,
`user_mint` and `user_mint_with_token` fails closed until the proposal executes. Do not create or
move holder positions in that window. See `docs/deployment-lifecycle.md` §9 and
`docs/compliance-model.md` §5.1 and §6.

Trusted-issuer management on that registry is driven from the same console
(`CompliantIdAdminGovernance.vue`, reached from *Compliant-ID Registry*). Adding or removing an
issuer is an M-of-N, timelocked decision; there is no single-administrator write.

## Compliant-ID issuer governance (CID-GOV, kind 5)

The registry has its own digest family. Do not confuse it with `LXY-GOV`: same construction,
different domain separator and kind table.

```text
sha256( "CID-GOV" | layout_version:u8 (1) | kind:u8 | body... )
```

| kind | id | body |
|---|---|---|
| admin | 1 | action u32 (1 add, 2 remove), target Address |
| pause | 2 | action u32 (1 pause, 2 unpause) |
| upgrade | 3 | `wasm_hash` BytesN\<32\> |
| rotation | 4 | `old_admin` Address, `new_admin` Address |
| issuer | 5 | action u32 (1 add, 2 remove), issuer Address |

`superWebAdminStellar/src/services/stellar/compliantIdDigest.ts` implements kind 5 (the only family
this console drives); `compliantIdProposal.ts` builds the review and runs the guard. Values are
XDR-encoded exactly as in the contract, including the SCVal wrapper around the `u32` action.

Flow for a trusted-issuer change:

1. **Propose.** With no open proposal, pick Add or Remove, enter the issuer address, press *Review
   Proposal*, then type the issuer address again to confirm. The review shows the action, the
   issuer, the approval threshold, the timelock and the computed proposal hash. `POST` the proposal
   with `propose_issuer_change(proposer, IssuerAction, issuer)`. Add and remove share one slot: a
   second proposal while one is open returns `ProposalActive`.
2. **Approve.** On *Approve Issuer Change* the console re-reads `get_issuer_proposal` and
   `get_issuer_proposal_hash`, rebuilds the review and runs the same fail-closed guard described
   above: a missing proposal, an expiry, a missing digest, a digest the contract would not
   reproduce, or any changed field aborts before the wallet is touched. It then signs
   `approve_issuer_change(approver, digest)`.
3. **Execute.** *Execute Issuer Change* is disabled until the approval count reaches
   `threshold_snapshot` **and** `now >= execute_after`, and stays disabled once
   `now > expires_at`. It re-reads, re-verifies and signs `execute_issuer_change(caller, digest)`.
4. **Cancel.** Only the proposer sees *Cancel Proposal*; `cancel_issuer_change(caller)` clears the
   slot.

The panel shows action, issuer, proposer, approvals vs threshold, `execute_after`, `expires_at`, a
single status label (awaiting approvals / timelocked / executable / expired) and the digest read
back from the contract. Execution is never offered before the 72 h timelock or after the 7-day
expiry; the contract returns `TimelockNotElapsed` and `ProposalExpired` respectively if a client
tries anyway. Opening a proposal emits `IssuerProposalCreated` with `execute_after`, `expires_at`,
`threshold_snapshot` and `committee_epoch`, so an indexer can reconstruct the window and the committee
that will be asked to execute it; replacing an expired proposal additionally emits
`IssuerProposalSuperseded` with the previous proposer and digest.

### Deployment consequence for the registry pair

The console and the Compliant-ID contract must be deployed together:

- **New console against an old registry** fails closed. The console probes
  `get_issuer_proposal_hash`; a simulation failure means the entry point does not exist, so the
  panel states the issuer-proposal ABI is unavailable and disables propose, approve, execute and
  cancel. Nothing is signed. An old registry also lacks `propose_issuer_change`, so an attempt
  would fail at simulation.
- **Old console against the new registry** cannot change the trusted set: it would call the removed
  `add_trusted_issuer` / `remove_trusted_issuer`, which no longer exist.

The registry address is baked into the console build (`VUE_APP_COMPLIANT_ID_CONTRACT_ADDRESS`), so
replacing the contract requires rebuilding the console with the new address. Until both are
updated, drive issuer changes with `stellar_contracts/scripts/set-issuer.sh propose|approve|execute|status`
against a contract that already implements the proposal flow; that script reads the digest back from
the contract and never recomputes it.

Golden vectors for kind 5 are pinned in `tests/compliantIdGovernance.test.ts` (add/remove for two
fixed addresses), derived independently from the documented layout and the contract's `issuer_hash`.
The contract pins the same four digests in
`stellar_contracts/contracts/compliant-id/src/test.rs::test_issuer_digest_matches_the_console_golden_vectors`,
so a layout change fails the Rust suite and the console suite together. A green contract suite with a
red console suite (or the reverse) means the two were built against different digests; redeploy them
as a pair.

## Timelock and expiry

The console reads `execute_after` and `expires_at` from each proposal, shows the remaining time and
disables approval once the proposal is past its expiry. The contract stores both fields on upgrades,
signer rotations, recovery actions (`RecoveryProposal`) and compliance-registry changes
(`ComplianceRegistryProposal`): reaching the threshold records the last approval but does not
execute, and an administrator must call `execute_upgrade` / `execute_signer_rotation` /
`execute_recovery` / `execute_compliance_registry` inside the window. The window is the governance
timelock (`get_governance_timelock()`, 72 h by default), and the proposal stays valid for 7 days from its creation, so the window to execute is about 4 days. If a proposal
from an older contract version has no timing fields, `ProposalTiming` is null and the console states
plainly that no timelock or expiry is configured. Do not sign against such a contract; it predates
task 13.5. Recovery is stricter: kind 9 binds the window, so against a pre-D-10 contract the console's
digest cannot match and the guard refuses the approval (`digest-unavailable` or `proposal hash
mismatch`).

Any proposal that is past `expires_at` authorizes nothing and a fresh proposal may replace it without
waiting for a cancel, so an operator who missed the window re-proposes instead of asking the old
proposer to clean up.

Signer rotation is the only way to replace the mint signer: the single-admin entry point no longer
exists, and `scripts/set-signer-key.sh` drives propose / approve / execute against the digest read
back from the contract.

## Running the console tests

```bash
cd superWebAdminStellar
yarn test:governance   # tsc -p tsconfig.test.json && node --test .test-dist/tests/
```

The suite covers the digest layout and its golden vectors (including the kind-9 recovery window),
recovery and registry window state, execution readiness (threshold, timelock, expiry), a changed
proposal hash, a display that no longer matches the fresh read, a proposal that disappeared, a
missing contract digest, and an expired proposal. `tests/compliantIdGovernance.test.ts` adds the same
coverage for the Compliant-ID issuer digest (CID-GOV kind 5) and its approval/execution gate.
`make verify` runs it with the contract suite.
