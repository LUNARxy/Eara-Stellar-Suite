# Governance console: review before signing

The admin governance console (`superWebAdminStellar/src/components/LunarxyAdminGovernance.vue`)
never signs an approval for content it has not just read back from the contract. This document
records the binding, the digest layout and the one operational consequence: the console and the
`lunarxy-token` contract must be deployed together.

## Flow

1. **Display.** `getContractState()` reads each active proposal and its digest
   (`get_*_proposal_hash`). `buildProposalReview()` turns that into the review the administrator
   sees: target, destination, amount, WASM hash, proposer, approvals and the proposal hash.
2. **Re-read.** On *Approve*, `signProposalApproval()` calls `getContractState()` again, immediately
   before signing, and rebuilds the review from that fresh read.
3. **Compare.** `verifyProposalReview()` aborts, and nothing is signed, when:
   - the proposal is gone (`missing`),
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
| recovery | 9 | kind u32 (1 burn, 2 sweep), target Address, amount i128 |
| compliance_registry | 10 | new_registry Address |

`proposer` and `approvals` are excluded on purpose: approvals are appended as a proposal advances, so
the digest has to stay stable across them. The domain separator and the kind byte keep digests of
different proposal families apart.

Golden vectors are pinned on both sides — `test::test_golden_proposal_digests` in the contract and
`tests/governanceGuard.test.ts` in the console. A change to either implementation without the other
fails one of those tests.

## Deployment consequence

Approvals gained a `proposal_hash: BytesN<32>` argument and the contract gained ten
`get_*_proposal_hash` view functions. The ABI therefore changed:

- **Do not** deploy the new console against an already-deployed contract: the digest read fails, the
  console reports `digest-unavailable` and refuses to sign (fail-closed, no loss), and an approval
  built with the new argument would not match the old entry point.
- **Do not** upgrade the contract while keeping the old console: the old console sends approvals
  without the digest and they are rejected.

Deploy both together. Redeploying the console requires no rebuild-time contract address for LunarXY
(the console resolves the contract per invest at runtime); the constraint is on the pair of versions,
not on the build.

The compliance registry is the same kind of pair, with a fixed order. A LunarXY token created by this
contract has no registry until the committee executes a `compliance_registry` proposal (digest kind
10). Until then every `transfer`, `transfer_from`, `user_mint` and `user_mint_with_token` fails
closed. Deploy the Compliant-ID contract first and record its address, then propose, approve and
execute `propose_compliance_registry` / `approve_compliance_registry` on the token. The proposal
probes `is_compliant` on the proposed address, so proposing an address that is not yet a live
registry is rejected; a single administrator cannot make the change unless the token's threshold is
1. See `docs/deployment-lifecycle.md` and `docs/compliance-model.md`.

## Timelock and expiry

The console reads `execute_after` and `expires_at` from each proposal, shows the remaining time and
disables approval once the proposal is past its expiry. The contract now stores both fields: reaching
the threshold records the last approval but does not execute, and an administrator must call
`execute_upgrade` / `execute_signer_rotation` inside the window. If a proposal from an older contract
version has no timing fields, `ProposalTiming` is null and the console states plainly that no
timelock or expiry is configured. Do not sign against such a contract; it predates task 13.5.

Signer rotation is the only way to replace the mint signer: the single-admin entry point no longer
exists, and `scripts/set-signer-key.sh` drives propose / approve / execute against the digest read
back from the contract.

## Running the console tests

```bash
cd superWebAdminStellar
yarn test:governance   # tsc -p tsconfig.test.json && node --test .test-dist/tests/
```

The suite covers the digest layout and its golden vectors, a changed proposal hash, a display that no
longer matches the fresh read, a proposal that disappeared, a missing contract digest, and an expired
proposal. `make verify` runs it with the contract suite.
