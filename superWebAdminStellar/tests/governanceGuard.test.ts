/**
 * Governance console truth tests.
 *
 * These cover the three scenarios the security-hardening spec attaches to the
 * governance console: a proposal whose hash changed after display, a displayed
 * review that no longer matches the fresh read, and an expired proposal. They
 * run with the Node test runner against the compiled sources
 * (`yarn test:governance`), because this app has no browser test harness.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  buildProposalDigestPreimage,
  computeProposalDigest,
  type ProposalDigestInput,
} from '../src/services/stellar/proposalDigest'
import {
  buildProposalReview,
  describeExecutionReadiness,
  describeProposalWindow,
  proposalApprovalCount,
  verifyProposalReview,
  type ProposalReview,
} from '../src/services/stellar/proposalReview'
import type { ProposalKind } from '../src/services/stellar/proposalDigest'
import type { LunarxyContractState } from '../src/services/stellar/StellarTypes'

// Fixed addresses, so the digests below are stable golden vectors shared with
// the contract test `test::test_golden_proposal_digests`.
const ACCOUNT_A = 'GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF'
const ACCOUNT_B = 'GCEZWKCA5VLDNRLN3RPRJMRZOX3Z6G5CHCGSNFHEYVXM3XOJMDS674JZ'
const WASM_HASH = '01'.repeat(32)
const NEW_SIGNER = '09'.repeat(32)

const FIXED_NOW = 1_800_000_000
// Recovery binds its review window into digest kind 9; the contract pins the
// same pair in `test_golden_proposal_digests` (proposal time + 72 h / 7 d).
const RECOVERY_EXECUTE_AFTER = 259_200
const RECOVERY_EXPIRES_AT = 604_800
// Absolute window used by the state/review tests, so `FIXED_NOW` sits inside it.
const STATE_WINDOW_START = FIXED_NOW + 72 * 60 * 60
const STATE_WINDOW_END = FIXED_NOW + 7 * 24 * 60 * 60

function emptyState(overrides: Partial<LunarxyContractState> = {}): LunarxyContractState {
  return {
    admins: [ACCOUNT_A, ACCOUNT_B],
    threshold: 2,
    paused: false,
    version: 1,
    upgradeProposal: null,
    adminProposal: null,
    thresholdProposal: null,
    unpauseProposal: null,
    freezeProposal: null,
    seizureProposal: null,
    paymentTokenProposal: null,
    signerRotationProposal: null,
    recoveryProposal: null,
    complianceProposal: null,
    signerKey: null,
    governanceTimelock: null,
    complianceRegistry: { status: 'none' },
    ...overrides,
  }
}

/** Build the review for a kind that the test knows is active. */
function reviewOf(state: LunarxyContractState, kind: ProposalKind = 'admin'): ProposalReview {
  const review = buildProposalReview(state, kind)
  assert.ok(review, `expected an active ${kind} proposal`)
  return review
}

function adminState(target: string, digest: string | null = null) {
  return emptyState({
    adminProposal: {
      action: 'add',
      target,
      proposer: ACCOUNT_A,
      approvals: [ACCOUNT_A],
      digest,
      executeAfter: null,
      expiresAt: null,
    },
  })
}

describe('canonical proposal digest', () => {
  it('matches the golden vectors shared with the contract', () => {
    const vectors: Array<[ProposalDigestInput, string]> = [
      [{ kind: 'upgrade', wasmHash: WASM_HASH }, 'fe1753b6c7d49b4add39c10a232bc605352ab720015a3097edb94d81dd7d766b'],
      [{ kind: 'admin', action: 'add', target: ACCOUNT_A }, '63c2ece874b1dfe545204c2a5a32424ef8939193c5b483b7c0812d12f4d34e4d'],
      [{ kind: 'admin', action: 'remove', target: ACCOUNT_A }, '5ce6ea05a4d1605845bf19227d37f5f72fdcb3b4272238c2547496358e410bd9'],
      [{ kind: 'threshold', newThreshold: 2 }, 'fcaccae00ee1be65671cd0fa2d0c7831c6cb1afd6bac7f1e0d5f2d1ebf442e79'],
      [{ kind: 'unpause' }, '0dee4189112f6c343a21100157b59ce667c4719d5606c8ced07a6338c5dd355e'],
      [{ kind: 'freeze', action: 'freeze', target: ACCOUNT_A }, '4ead815a701d678bfaa6c781562793faf115fb84c8e644d395f268a33aa4d71d'],
      [{ kind: 'seizure', target: ACCOUNT_A, destination: ACCOUNT_B, amount: '1000' }, '97892e808c0ade3692e0ee3be9606d51bb4a23c9d83fe4bcc9f92e98fa0b67b5'],
      [{ kind: 'payment_token', action: 'add', token: ACCOUNT_B }, '3eb6802013e3c280bbabe7a1e1cecc9dab0b26460b31f01e5c4229885d9fe1f0'],
      // kind 8 — pinned on both sides: `test::test_golden_proposal_digests` uses
      // a [9u8; 32] signer key.
      [{ kind: 'signer_rotation', newSigner: NEW_SIGNER }, 'e9cab53cdc128d9dcae97ecf4bf089abcb96fa853c1ca928b0d7e4a72ae7be5b'],
      // kind 9 — pinned on both sides: `test::test_golden_proposal_digests`
      // asserts the same window (72 h / 7 d) with the same golden value.
      [{ kind: 'recovery', recoveryKind: 'burn', target: ACCOUNT_A, amount: '1000', executeAfter: RECOVERY_EXECUTE_AFTER, expiresAt: RECOVERY_EXPIRES_AT }, '09b56a348a0bdfb734388d77363f409289b103b68ed674e169b4154f0e09cb17'],
      [{ kind: 'recovery', recoveryKind: 'sweep', target: ACCOUNT_B, amount: '500', executeAfter: RECOVERY_EXECUTE_AFTER, expiresAt: RECOVERY_EXPIRES_AT }, 'bc43695f8dbaa1e7300dcf24b9331097ff332d025a6f77a51dd6d99734bb4663'],
      // kind 10 — pinned on both sides: `test::test_golden_proposal_digests`
      // asserts `compliance_registry_hash(GOLDEN_ACCOUNT_B)`.
      [{ kind: 'compliance_registry', newRegistry: ACCOUNT_B }, '6e2a8b2aa401f3f003127e0f9bd7a985cddc571395b67932a587c013340bbcbf'],
    ]

    for (const [input, expected] of vectors) {
      assert.equal(computeProposalDigest(input), expected, `digest for ${input.kind}`)
    }
  })

  it('prefixes the preimage with the domain, layout version and kind byte', () => {
    const preimage = buildProposalDigestPreimage({ kind: 'unpause' })
    assert.equal(preimage.subarray(0, 7).toString('ascii'), 'LXY-GOV')
    assert.equal(preimage[7], 1, 'layout version')
    assert.equal(preimage[8], 4, 'unpause kind id')
    assert.equal(preimage.length, 9)
  })

  it('hashes only the XDR Address as the kind 10 body', () => {
    const preimage = buildProposalDigestPreimage({
      kind: 'compliance_registry',
      newRegistry: ACCOUNT_B,
    })

    assert.equal(preimage.subarray(0, 7).toString('ascii'), 'LXY-GOV')
    assert.equal(preimage[7], 1, 'layout version')
    assert.equal(preimage[8], 10, 'compliance registry kind id')
    // Body is the whole SCVal for the address: 4 type bytes + 8 discriminant
    // padding + 32 key bytes, big-endian.
    assert.equal(preimage.length, 9 + 44)
    assert.equal(
      preimage.subarray(9).toString('hex'),
      '000000120000000000000000899b2840ed5636c56ddc5f14b23975f79f1ba2388d2694e4c56ecdddc960e5ef',
    )
  })

  it('gives every kind a distinct digest even with identical payloads', () => {
    const add = computeProposalDigest({ kind: 'admin', action: 'add', target: ACCOUNT_A })
    const token = computeProposalDigest({ kind: 'payment_token', action: 'add', token: ACCOUNT_A })
    assert.notEqual(add, token)

    // Same address, different proposal family: the kind byte keeps them apart.
    assert.notEqual(
      computeProposalDigest({ kind: 'compliance_registry', newRegistry: ACCOUNT_B }),
      computeProposalDigest({ kind: 'payment_token', action: 'add', token: ACCOUNT_B }),
    )
  })

  it('covers every field that changes what executes', () => {
    const base = computeProposalDigest({ kind: 'admin', action: 'add', target: ACCOUNT_A })
    assert.notEqual(base, computeProposalDigest({ kind: 'admin', action: 'remove', target: ACCOUNT_A }))
    assert.notEqual(base, computeProposalDigest({ kind: 'admin', action: 'add', target: ACCOUNT_B }))

    const seizure = computeProposalDigest({
      kind: 'seizure',
      target: ACCOUNT_A,
      destination: ACCOUNT_B,
      amount: '1000',
    })
    assert.notEqual(
      seizure,
      computeProposalDigest({ kind: 'seizure', target: ACCOUNT_A, destination: ACCOUNT_B, amount: '1001' }),
    )
    assert.notEqual(
      seizure,
      computeProposalDigest({ kind: 'seizure', target: ACCOUNT_A, destination: ACCOUNT_A, amount: '1000' }),
    )

    assert.notEqual(
      computeProposalDigest({ kind: 'threshold', newThreshold: 2 }),
      computeProposalDigest({ kind: 'threshold', newThreshold: 3 }),
    )
    assert.notEqual(
      computeProposalDigest({ kind: 'freeze', action: 'freeze', target: ACCOUNT_A }),
      computeProposalDigest({ kind: 'freeze', action: 'unfreeze', target: ACCOUNT_A }),
    )

    // kind 8: the key is the whole proposal.
    assert.notEqual(
      computeProposalDigest({ kind: 'signer_rotation', newSigner: NEW_SIGNER }),
      computeProposalDigest({ kind: 'signer_rotation', newSigner: '0a'.repeat(32) }),
    )

    // kind 9: action, target, amount and the execution window all change what
    // executes, and all are bound into the digest.
    const burn = computeProposalDigest({
      kind: 'recovery',
      recoveryKind: 'burn',
      target: ACCOUNT_A,
      amount: '1000',
      executeAfter: RECOVERY_EXECUTE_AFTER,
      expiresAt: RECOVERY_EXPIRES_AT,
    })
    assert.notEqual(
      burn,
      computeProposalDigest({ kind: 'recovery', recoveryKind: 'sweep', target: ACCOUNT_A, amount: '1000', executeAfter: RECOVERY_EXECUTE_AFTER, expiresAt: RECOVERY_EXPIRES_AT }),
    )
    assert.notEqual(
      burn,
      computeProposalDigest({ kind: 'recovery', recoveryKind: 'burn', target: ACCOUNT_B, amount: '1000', executeAfter: RECOVERY_EXECUTE_AFTER, expiresAt: RECOVERY_EXPIRES_AT }),
    )
    assert.notEqual(
      burn,
      computeProposalDigest({ kind: 'recovery', recoveryKind: 'burn', target: ACCOUNT_A, amount: '1001', executeAfter: RECOVERY_EXECUTE_AFTER, expiresAt: RECOVERY_EXPIRES_AT }),
    )
    assert.notEqual(
      burn,
      computeProposalDigest({ kind: 'recovery', recoveryKind: 'burn', target: ACCOUNT_A, amount: '1000', executeAfter: RECOVERY_EXECUTE_AFTER + 1, expiresAt: RECOVERY_EXPIRES_AT }),
    )
    assert.notEqual(
      burn,
      computeProposalDigest({ kind: 'recovery', recoveryKind: 'burn', target: ACCOUNT_A, amount: '1000', executeAfter: RECOVERY_EXECUTE_AFTER, expiresAt: RECOVERY_EXPIRES_AT + 1 }),
    )
  })

  it('rejects a malformed signer key instead of hashing garbage', () => {
    assert.throws(
      () => computeProposalDigest({ kind: 'signer_rotation', newSigner: 'abc' }),
      /32-byte/,
    )
  })

  it('rejects a malformed WASM hash instead of hashing garbage', () => {
    assert.throws(
      () => computeProposalDigest({ kind: 'upgrade', wasmHash: 'not-a-hash' }),
      /32-byte/,
    )
  })
})

describe('approval guard', () => {
  it('accepts an unchanged proposal that the contract digest agrees with', () => {
    const state = adminState(ACCOUNT_A)
    const digest = reviewOf(state).digest
    const reviewed = reviewOf(adminState(ACCOUNT_A, digest))
    const fresh = reviewOf(adminState(ACCOUNT_A, digest))

    const verdict = verifyProposalReview({ reviewed, fresh, nowSeconds: FIXED_NOW })
    assert.equal(verdict.ok, true)
    assert.equal(verdict.differences.length, 0)
  })

  it('refuses an approval when the proposal hash changed after it was displayed', () => {
    // Displayed: add ACCOUNT_A. On-chain now: add ACCOUNT_B, i.e. the same slot
    // but a different proposal with a different hash.
    const reviewed = reviewOf(adminState(ACCOUNT_A))
    const changedDigest = reviewOf(adminState(ACCOUNT_B)).digest
    const fresh = reviewOf(adminState(ACCOUNT_B, changedDigest))

    const verdict = verifyProposalReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'changed')
    assert.notEqual(reviewed.digest, fresh.digest)
    const diff = verdict.differences.find(d => d.label === 'Target')
    assert.ok(diff, 'the target difference is reported')
    assert.equal(diff.reviewed, ACCOUNT_A)
    assert.equal(diff.fresh, ACCOUNT_B)
  })

  it('refuses when the on-chain hash drifted from the displayed values even without a field diff', () => {
    // Same content, but the read pair was taken across a replacement: the
    // contract digest describes something else.
    const reviewed = reviewOf(adminState(ACCOUNT_A))
    const otherDigest = reviewOf(adminState(ACCOUNT_B)).digest
    const fresh = reviewOf(adminState(ACCOUNT_A, otherDigest))

    const verdict = verifyProposalReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'onchain-mismatch')
  })

  it('refuses when the contract does not return a digest', () => {
    const reviewed = reviewOf(adminState(ACCOUNT_A))
    const fresh = reviewOf(adminState(ACCOUNT_A, null))

    const verdict = verifyProposalReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'digest-unavailable')
  })

  it('refuses when the proposal is gone', () => {
    const reviewed = reviewOf(adminState(ACCOUNT_A))
    const fresh = buildProposalReview(emptyState(), 'admin')

    const verdict = verifyProposalReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'missing')
  })

  it('refuses when nothing was displayed for review', () => {
    const digest = reviewOf(adminState(ACCOUNT_A)).digest
    const fresh = reviewOf(adminState(ACCOUNT_A, digest))

    const verdict = verifyProposalReview({ reviewed: null, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'changed')
  })

  it('refuses an expired proposal', () => {
    const digest = reviewOf(adminState(ACCOUNT_A)).digest
    const expiredState = adminState(ACCOUNT_A, digest)
    expiredState.adminProposal.expiresAt = FIXED_NOW - 1

    const reviewed = reviewOf(expiredState)
    const fresh = reviewOf(expiredState)

    const verdict = verifyProposalReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'expired')
  })

  it('still accepts the last second before expiry', () => {
    const digest = reviewOf(adminState(ACCOUNT_A)).digest
    const state = adminState(ACCOUNT_A, digest)
    state.adminProposal.expiresAt = FIXED_NOW + 1

    const verdict = verifyProposalReview({
      reviewed: reviewOf(state),
      fresh: reviewOf(state),
      nowSeconds: FIXED_NOW,
    })

    assert.equal(verdict.ok, true)
  })
})

describe('execution window display', () => {
  function reviewWith(executeAfter: number | null, expiresAt: number | null): ProposalReview {
    const digest = reviewOf(adminState(ACCOUNT_A)).digest
    return {
      ...reviewOf(adminState(ACCOUNT_A, digest)),
      executeAfter,
      expiresAt,
    }
  }

  it('shows the remaining timelock and blocks execution before the window', () => {
    const review = reviewWith(FIXED_NOW + 3_600, null)
    const window = describeProposalWindow(review, FIXED_NOW)

    assert.equal(window.state, 'blocked-early')
    assert.match(window.label, /1h 0m/)
  })

  it('reports a proposal past its expiry as expired', () => {
    const review = reviewWith(null, FIXED_NOW - 1)
    const window = describeProposalWindow(review, FIXED_NOW)

    assert.equal(window.state, 'expired')
    assert.match(window.label, /Expired at/)
  })

  it('says so explicitly when the contract version has no timelock or expiry', () => {
    const window = describeProposalWindow(reviewWith(null, null), FIXED_NOW)

    assert.equal(window.state, 'no-window')
    assert.match(window.label, /No timelock or expiry/)
    // This contract version never auto-executes at threshold, so the copy must
    // not claim it does.
    assert.match(window.label, /execute it explicitly/)
  })
})

// ─── Signer key rotation (digest kind 8) ─────────────────────────────────────

function signerRotationState(newSigner: string, digest: string | null = null, extra: Partial<LunarxyContractState> = {}) {
  return emptyState({
    governanceTimelock: 72 * 60 * 60,
    signerRotationProposal: {
      newSigner,
      proposer: ACCOUNT_A,
      approvals: [ACCOUNT_A],
      digest,
      executeAfter: FIXED_NOW + 72 * 60 * 60,
      expiresAt: FIXED_NOW + 7 * 24 * 60 * 60,
      thresholdSnapshot: 2,
      committeeEpoch: 1,
    },
    ...extra,
  })
}

describe('signer rotation review', () => {
  it('reviews the exact key, its window and the snapshot threshold', () => {
    const review = reviewOf(signerRotationState(NEW_SIGNER), 'signer_rotation')

    assert.equal(review.fields.find(f => f.label === 'New signer key')?.value, NEW_SIGNER)
    assert.equal(review.threshold, 2)
    assert.equal(describeProposalWindow(review, FIXED_NOW).state, 'blocked-early')
    assert.equal(review.executeAfter, FIXED_NOW + 72 * 60 * 60)
    assert.equal(review.expiresAt, FIXED_NOW + 7 * 24 * 60 * 60)
  })

  it('refuses an approval for a rotation whose key was substituted after display', () => {
    const reviewed = reviewOf(signerRotationState(NEW_SIGNER), 'signer_rotation')
    const substitutedDigest = reviewOf(signerRotationState('0a'.repeat(32)), 'signer_rotation').digest
    const fresh = reviewOf(signerRotationState('0a'.repeat(32), substitutedDigest), 'signer_rotation')

    const verdict = verifyProposalReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'changed')
    const diff = verdict.differences.find(d => d.label === 'New signer key')
    assert.ok(diff, 'the key difference is reported')
    assert.equal(diff.reviewed, NEW_SIGNER)
    assert.equal(diff.fresh, '0a'.repeat(32))
  })

  it('refuses a stale digest from the previous rotation proposal', () => {
    const staleDigest = reviewOf(signerRotationState(NEW_SIGNER), 'signer_rotation').digest
    const fresh = reviewOf(signerRotationState('0a'.repeat(32), staleDigest), 'signer_rotation')

    const verdict = verifyProposalReview({
      reviewed: reviewOf(signerRotationState(NEW_SIGNER), 'signer_rotation'),
      fresh,
      nowSeconds: FIXED_NOW,
    })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'onchain-mismatch')
  })

  it('counts approvals against the threshold snapshot, not the live threshold', () => {
    const state = signerRotationState(NEW_SIGNER)
    state.threshold = 3 // committee changed after the proposal opened

    const review = reviewOf(state, 'signer_rotation')
    assert.equal(review.threshold, 2)
  })
})

// ─── Recovery: burn / sweep (digest kind 9) ─────────────────────────────────

function recoveryState(
  kind: 'burn' | 'sweep',
  target: string,
  amount: string,
  digest: string | null = null,
  approvals: string[] = [ACCOUNT_A],
  executeAfter: number | null = STATE_WINDOW_START,
  expiresAt: number | null = STATE_WINDOW_END,
) {
  return emptyState({
    recoveryProposal: {
      kind,
      target,
      amount,
      proposer: ACCOUNT_A,
      approvals,
      digest,
      executeAfter,
      expiresAt,
      thresholdSnapshot: 2,
      committeeEpoch: 1,
    },
  })
}

describe('recovery review', () => {
  it('reviews a burn with its source and raw amount', () => {
    const review = reviewOf(recoveryState('burn', ACCOUNT_A, '1000'), 'recovery')

    assert.equal(review.fields.find(f => f.label === 'Recovery action')?.value, 'burn')
    assert.equal(review.fields.find(f => f.label === 'Burn from')?.value, ACCOUNT_A)
    assert.equal(review.fields.find(f => f.label === 'Amount (raw)')?.value, '1000')
  })

  it('labels the target as the destination for a sweep', () => {
    const review = reviewOf(recoveryState('sweep', ACCOUNT_B, '500'), 'recovery')

    assert.equal(review.fields.find(f => f.label === 'Sweep to')?.value, ACCOUNT_B)
    assert.equal(review.fields.find(f => f.label === 'Burn from'), undefined)
  })

  it('binds the approval to the reviewed amount', () => {
    const reviewed = reviewOf(recoveryState('burn', ACCOUNT_A, '1000'), 'recovery')
    // Fresh read: the amount changed, and the contract digest describes the new
    // proposal (a consistent pair, so the difference is against the review).
    const changedDigest = reviewOf(recoveryState('burn', ACCOUNT_A, '1001'), 'recovery').digest
    const fresh = reviewOf(recoveryState('burn', ACCOUNT_A, '1001', changedDigest), 'recovery')

    const verdict = verifyProposalReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'changed')
    assert.ok(verdict.differences.some(d => d.label === 'Amount (raw)'))
  })

  it('binds the approval to burn vs sweep with the same target and amount', () => {
    const reviewed = reviewOf(recoveryState('burn', ACCOUNT_A, '1000'), 'recovery')
    const fresh = reviewOf(recoveryState('sweep', ACCOUNT_A, '1000', reviewed.digest), 'recovery')

    const verdict = verifyProposalReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'onchain-mismatch')
  })

  it('shows the timelocked window the contract enforces', () => {
    const review = reviewOf(recoveryState('burn', ACCOUNT_A, '1000'), 'recovery')
    const window = describeProposalWindow(review, FIXED_NOW)

    assert.equal(review.executeAfter, STATE_WINDOW_START)
    assert.equal(review.expiresAt, STATE_WINDOW_END)
    assert.equal(window.state, 'blocked-early')
    assert.match(window.label, /Timelocked/)
    assert.doesNotMatch(window.label, /No timelock or expiry/)
  })

  it('binds the approval to the recovery window', () => {
    const reviewed = reviewOf(recoveryState('burn', ACCOUNT_A, '1000'), 'recovery')
    // A different window is a different proposal: the contract digest follows
    // the substituted bounds, so the guard reports the mismatch.
    const fresh = reviewOf(
      recoveryState('burn', ACCOUNT_A, '1000', reviewed.digest, [ACCOUNT_A], STATE_WINDOW_START + 1, STATE_WINDOW_END),
      'recovery',
    )

    const verdict = verifyProposalReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'onchain-mismatch')
    assert.notEqual(reviewed.digest, fresh.digest)
  })

  it('still describes a legacy proposal without timing fields as windowless', () => {
    const review = reviewOf(recoveryState('burn', ACCOUNT_A, '1000', null, [ACCOUNT_A], null, null), 'recovery')
    const window = describeProposalWindow(review, FIXED_NOW)

    assert.equal(review.executeAfter, null)
    assert.equal(review.expiresAt, null)
    assert.equal(window.state, 'no-window')
    assert.match(window.label, /execute it explicitly/)
  })

  it('gates recovery execution on the threshold and the window', () => {
    const review = reviewOf(
      recoveryState('burn', ACCOUNT_A, '1000', null, [ACCOUNT_A, ACCOUNT_B]),
      'recovery',
    )

    const early = describeExecutionReadiness(review, 2, STATE_WINDOW_START - 1)
    assert.equal(early.ok, false)
    assert.match(early.message, /timelock/)

    const expired = describeExecutionReadiness(review, 2, STATE_WINDOW_END + 1)
    assert.equal(expired.ok, false)
    assert.match(expired.message, /propose it again/)

    const unapproved = describeExecutionReadiness(review, 1, STATE_WINDOW_START + 1)
    assert.equal(unapproved.ok, false)
    assert.match(unapproved.message, /1 more approval/)

    const open = describeExecutionReadiness(review, 2, STATE_WINDOW_START + 1)
    assert.equal(open.ok, true)
    assert.match(open.message, /inside the execution window/)
  })
})

// ─── Compliance registry change (digest kind 10) ─────────────────────────────

function complianceState(
  newRegistry: string,
  digest: string | null = null,
  approvals: string[] = [ACCOUNT_A],
  executeAfter: number | null = STATE_WINDOW_START,
  expiresAt: number | null = STATE_WINDOW_END,
) {
  return emptyState({
    complianceProposal: {
      newRegistry,
      proposer: ACCOUNT_A,
      approvals,
      digest,
      executeAfter,
      expiresAt,
      thresholdSnapshot: 2,
      committeeEpoch: 1,
    },
  })
}

describe('compliance registry review', () => {
  it('reviews the exact registry address and its execution window', () => {
    const review = reviewOf(complianceState(ACCOUNT_B), 'compliance_registry')

    assert.equal(review.fields.find(f => f.label === 'New registry')?.value, ACCOUNT_B)
    assert.equal(review.digest, '6e2a8b2aa401f3f003127e0f9bd7a985cddc571395b67932a587c013340bbcbf')
    assert.equal(review.executeAfter, STATE_WINDOW_START)
    assert.equal(review.expiresAt, STATE_WINDOW_END)
    assert.equal(review.threshold, 2)

    // Approval no longer applies the change; execution is a separate step
    // inside the timelocked window.
    const window = describeProposalWindow(review, FIXED_NOW)
    assert.equal(window.state, 'blocked-early')
    assert.match(window.label, /Timelocked/)
    assert.doesNotMatch(window.label, /threshold is reached/)
  })

  it('offers execution only inside the window with the threshold reached', () => {
    const review = reviewOf(complianceState(ACCOUNT_B, null, [ACCOUNT_A, ACCOUNT_B]), 'compliance_registry')

    const before = describeExecutionReadiness(review, 2, STATE_WINDOW_START - 1)
    assert.equal(before.ok, false)
    assert.match(before.message, /timelock/)

    const after = describeExecutionReadiness(review, 2, STATE_WINDOW_END + 1)
    assert.equal(after.ok, false)
    assert.match(after.message, /propose it again/)

    const insufficient = describeExecutionReadiness(review, 1, STATE_WINDOW_START + 1)
    assert.equal(insufficient.ok, false)
    assert.match(insufficient.message, /1 more approval/)

    const open = describeExecutionReadiness(review, 2, STATE_WINDOW_START + 1)
    assert.equal(open.ok, true)
    assert.match(open.message, /inside the execution window/)
  })

  it('refuses an approval for a registry substituted after it was displayed', () => {
    const reviewed = reviewOf(complianceState(ACCOUNT_B), 'compliance_registry')
    const substitutedDigest = reviewOf(complianceState(ACCOUNT_A), 'compliance_registry').digest
    const fresh = reviewOf(complianceState(ACCOUNT_A, substitutedDigest), 'compliance_registry')

    const verdict = verifyProposalReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'changed')
    const diff = verdict.differences.find(d => d.label === 'New registry')
    assert.ok(diff, 'the registry difference is reported')
    assert.equal(diff.reviewed, ACCOUNT_B)
    assert.equal(diff.fresh, ACCOUNT_A)
  })

  it('refuses a stale digest left over from the previous registry proposal', () => {
    // The displayed proposal is unchanged, but the digest read from the contract
    // describes a different registry: either the read pair straddled a
    // replacement or the approval would land on content nobody reviewed.
    const staleDigest = reviewOf(complianceState(ACCOUNT_A), 'compliance_registry').digest
    const fresh = reviewOf(complianceState(ACCOUNT_B, staleDigest), 'compliance_registry')

    const verdict = verifyProposalReview({
      reviewed: reviewOf(complianceState(ACCOUNT_B), 'compliance_registry'),
      fresh,
      nowSeconds: FIXED_NOW,
    })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'onchain-mismatch')
  })

  it('refuses when the contract does not return the registry proposal digest', () => {
    const fresh = reviewOf(complianceState(ACCOUNT_B, null), 'compliance_registry')

    const verdict = verifyProposalReview({
      reviewed: reviewOf(complianceState(ACCOUNT_B), 'compliance_registry'),
      fresh,
      nowSeconds: FIXED_NOW,
    })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'digest-unavailable')
  })

  it('counts approvals against the snapshot, not the live threshold', () => {
    const state = complianceState(ACCOUNT_B)
    state.threshold = 3 // committee changed after the proposal opened

    assert.equal(reviewOf(state, 'compliance_registry').threshold, 2)
    assert.equal(proposalApprovalCount(state, 'compliance_registry'), 1)
    assert.equal(proposalApprovalCount(emptyState(), 'compliance_registry'), 0)
  })
})

// ─── Required execution window (D-10 ABI) ───────────────────────────────────
describe('required execution window', () => {
  it('refuses a registry approval when the contract reports no window', () => {
    // Old contract: kind 10 digest still matches, so only the window check
    // stops an approval that the old contract would auto-execute.
    const review = reviewOf(complianceState(ACCOUNT_B, null, [ACCOUNT_A], null, null), 'compliance_registry')

    const verdict = verifyProposalReview({
      reviewed: review,
      fresh: review,
      nowSeconds: FIXED_NOW,
      requireWindow: true,
    })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'window-unavailable')
    assert.match(verdict.message, /deploy the console and the contract together/)
  })

  it('refuses a recovery approval when the contract reports no window', () => {
    const review = reviewOf(
      recoveryState('burn', ACCOUNT_A, '1000', null, [ACCOUNT_A], null, null),
      'recovery',
    )

    const verdict = verifyProposalReview({
      reviewed: review,
      fresh: review,
      nowSeconds: FIXED_NOW,
      requireWindow: true,
    })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'window-unavailable')
  })

  it('accepts a registry approval once both window bounds are reported', () => {
    const digest = reviewOf(complianceState(ACCOUNT_B), 'compliance_registry').digest
    const review = reviewOf(complianceState(ACCOUNT_B, digest), 'compliance_registry')

    const verdict = verifyProposalReview({
      reviewed: review,
      fresh: review,
      nowSeconds: FIXED_NOW,
      requireWindow: true,
    })

    assert.equal(verdict.ok, true)
  })
})

// ─── Execution readiness ────────────────────────────────────────────────────
describe('execution readiness', () => {
  function upgradeReview(executeAfter: number | null, expiresAt: number | null): ProposalReview {
    const state = emptyState({
      upgradeProposal: {
        wasmHash: WASM_HASH,
        proposer: ACCOUNT_A,
        approvals: [ACCOUNT_A, ACCOUNT_B],
        digest: null,
        executeAfter,
        expiresAt,
        thresholdSnapshot: 2,
        committeeEpoch: 1,
      },
    })
    return reviewOf(state, 'upgrade')
  }

  it('blocks execution before the timelock elapses', () => {
    const readiness = describeExecutionReadiness(upgradeReview(FIXED_NOW + 3_600, FIXED_NOW + 86_400), 2, FIXED_NOW)

    assert.equal(readiness.ok, false)
    assert.match(readiness.message, /timelock/)
  })

  it('blocks execution without the threshold of approvals', () => {
    const readiness = describeExecutionReadiness(upgradeReview(FIXED_NOW - 1, FIXED_NOW + 86_400), 1, FIXED_NOW)

    assert.equal(readiness.ok, false)
    assert.match(readiness.message, /1 more approval/)
  })

  it('blocks execution after expiry', () => {
    const readiness = describeExecutionReadiness(upgradeReview(FIXED_NOW - 1, FIXED_NOW - 1), 2, FIXED_NOW)

    assert.equal(readiness.ok, false)
    assert.match(readiness.message, /propose it again/)
  })

  it('allows execution inside the window with the threshold reached', () => {
    const readiness = describeExecutionReadiness(upgradeReview(FIXED_NOW - 1, FIXED_NOW + 86_400), 2, FIXED_NOW)

    assert.equal(readiness.ok, true)
    assert.match(readiness.message, /2 of 2/)
  })

  it('allows execution of a windowless proposal once the threshold is reached', () => {
    const review = reviewOf(
      recoveryState('sweep', ACCOUNT_B, '500', null, [ACCOUNT_A, ACCOUNT_B], null, null),
      'recovery',
    )
    const readiness = describeExecutionReadiness(review, 2, FIXED_NOW)

    assert.equal(readiness.ok, true)
    assert.match(readiness.message, /Executable now/)
  })

  it('reads the approval count of the proposal the console will execute', () => {
    const state = recoveryState('sweep', ACCOUNT_B, '500', null, [ACCOUNT_A, ACCOUNT_B])

    assert.equal(proposalApprovalCount(state, 'recovery'), 2)
    assert.equal(proposalApprovalCount(emptyState(), 'recovery'), 0)
  })
})
