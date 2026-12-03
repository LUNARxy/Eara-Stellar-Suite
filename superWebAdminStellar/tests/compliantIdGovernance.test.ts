/**
 * Compliant-ID trusted-issuer governance truth tests.
 *
 * Covers the `CID-GOV` digest (kind 5) and the fail-closed review guard the
 * console runs before it lets an administrator sign `approve_issuer_change` or
 * `execute_issuer_change`. They run under the Node test runner against the
 * compiled sources (`yarn test`), because this app has no browser harness.
 *
 * The golden vectors are derived independently of this implementation (Python
 * `hashlib.sha256` over the documented layout with hand-built XDR: 4-byte u32
 * and the SCVal Address encoding whose bytes are already pinned by the kind-10
 * vector in `governanceGuard.test.ts`). They match
 * `compliant-id/src/governance.rs::issuer_hash`.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  buildIssuerChangeDigestPreimage,
  computeIssuerChangeDigest,
} from '../src/services/stellar/compliantIdDigest'
import { computeProposalDigest } from '../src/services/stellar/proposalDigest'
import {
  buildIssuerChangeReview,
  canExecuteIssuerChange,
  describeIssuerChangeReview,
  describeIssuerProposalStatus,
  parseIssuerAction,
  verifyIssuerChangeReview,
  type IssuerChangeProposal,
  type IssuerChangeReview,
} from '../src/services/stellar/compliantIdProposal'

// Fixed addresses so the vectors below are stable. ACCOUNT_A decodes to 32 zero
// bytes; ACCOUNT_B is the account used by the LunarXY kind-10 golden vector.
const ACCOUNT_A = 'GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF'
const ACCOUNT_B = 'GCEZWKCA5VLDNRLN3RPRJMRZOX3Z6G5CHCGSNFHEYVXM3XOJMDS674JZ'

const FIXED_NOW = 1_800_000_000
const TIMELOCK = 72 * 60 * 60
const VALIDITY = 7 * 24 * 60 * 60

// ─── Digest ──────────────────────────────────────────────────────────────────

describe('Compliant-ID issuer digest (CID-GOV kind 5)', () => {
  it('matches the golden vectors for add and remove', () => {
    const vectors: Array<[('add' | 'remove'), string, string]> = [
      ['add', ACCOUNT_A, 'a8c2a0f7660836657d3d1c2846a907c732d7433248c19255f7be2131ee352afb'],
      ['add', ACCOUNT_B, '58badf6017cc4947fd7816d845dbab978a9b2d48f20cc15f3559536f4d187df0'],
      ['remove', ACCOUNT_A, '6f143131ebed892db30bd34a2316b05a95b53e13181eef6e63d3fa8e23507579'],
      ['remove', ACCOUNT_B, 'bce18f057d67016f0b17fdf2733fabb5803e062154b6d5b41319636b9529ebfe'],
    ]

    for (const [action, issuer, expected] of vectors) {
      assert.equal(computeIssuerChangeDigest({ action, issuer }), expected, `${action} ${issuer}`)
    }
  })

  it('prefixes the preimage with CID-GOV, layout version 1 and kind 5', () => {
    const preimage = buildIssuerChangeDigestPreimage({ action: 'add', issuer: ACCOUNT_A })

    assert.equal(preimage.subarray(0, 7).toString('ascii'), 'CID-GOV')
    assert.equal(preimage[7], 1, 'layout version')
    assert.equal(preimage[8], 5, 'issuer kind id')
    // 8 (SCVal u32: 4 type + 4 value) + 44 (SCVal Address: 4 type + 8 pad + 32
    // key) bytes of body. The contract hashes a `Val`, i.e. the full SCVal,
    // not the bare primitive — the same convention as the LunarXY digests.
    assert.equal(preimage.length, 9 + 8 + 44)
  })

  it('encodes the action as a u32 and the issuer as an SCVal Address', () => {
    const preimage = buildIssuerChangeDigestPreimage({ action: 'remove', issuer: ACCOUNT_A })

    assert.equal(preimage.subarray(9, 17).toString('hex'), '0000000300000002')
    assert.equal(
      preimage.subarray(17).toString('hex'),
      '000000120000000000000000' + '00'.repeat(32),
    )
  })

  it('binds add vs remove and one issuer vs another', () => {
    assert.notEqual(
      computeIssuerChangeDigest({ action: 'add', issuer: ACCOUNT_A }),
      computeIssuerChangeDigest({ action: 'remove', issuer: ACCOUNT_A }),
    )
    assert.notEqual(
      computeIssuerChangeDigest({ action: 'add', issuer: ACCOUNT_A }),
      computeIssuerChangeDigest({ action: 'add', issuer: ACCOUNT_B }),
    )
  })

  it('is a different family from the LunarXY LXY-GOV digest', () => {
    // Same action byte and the same address, different domain separator.
    assert.notEqual(
      computeIssuerChangeDigest({ action: 'add', issuer: ACCOUNT_A }),
      computeProposalDigest({ kind: 'admin', action: 'add', target: ACCOUNT_A }),
    )
  })

  it('rejects a malformed issuer address instead of hashing garbage', () => {
    assert.throws(() => computeIssuerChangeDigest({ action: 'add', issuer: 'not-an-address' }))
  })
})

// ─── Review and guard ────────────────────────────────────────────────────────

function proposal(overrides: Partial<IssuerChangeProposal> = {}): IssuerChangeProposal {
  return {
    action: 'add',
    issuer: ACCOUNT_B,
    proposer: ACCOUNT_A,
    approvals: [ACCOUNT_A],
    executeAfter: FIXED_NOW + TIMELOCK,
    expiresAt: FIXED_NOW + VALIDITY,
    digest: null,
    thresholdSnapshot: 2,
    committeeEpoch: 1,
    ...overrides,
  }
}

function digestOf(p: IssuerChangeProposal): string {
  return computeIssuerChangeDigest({ action: p.action, issuer: p.issuer })
}

function reviewOf(p: IssuerChangeProposal, liveThreshold = 2): IssuerChangeReview {
  const review = buildIssuerChangeReview(p, liveThreshold)
  assert.ok(review, 'expected a review')
  return review
}

describe('issuer proposal review', () => {
  it('shows the action, issuer, approvals and window', () => {
    const review = reviewOf(proposal())

    assert.equal(review.action, 'add')
    assert.equal(review.fields.find(f => f.label === 'Action')?.value, 'Add trusted issuer')
    assert.equal(review.fields.find(f => f.label === 'Issuer')?.value, ACCOUNT_B)
    assert.equal(review.fields.find(f => f.label === 'Approvals')?.value?.startsWith('1 of 2'), true)
    assert.equal(review.executeAfter, FIXED_NOW + TIMELOCK)
    assert.equal(review.expiresAt, FIXED_NOW + VALIDITY)
    assert.equal(review.threshold, 2)
  })

  it('counts approvals against the snapshot, not the live threshold', () => {
    const review = reviewOf(proposal(), 3)
    assert.equal(review.threshold, 2)
  })

  it('returns null when there is no proposal', () => {
    assert.equal(buildIssuerChangeReview(null, 2), null)
  })

  it('names the proposal hash in the confirmation summary', () => {
    const review = reviewOf(proposal())
    const summary = describeIssuerChangeReview(review)

    assert.match(summary, /Add trusted issuer/)
    assert.match(summary, new RegExp(`Proposal hash: ${review.digest}`))
  })
})

describe('approval guard (fail closed)', () => {
  it('accepts an unchanged proposal whose on-chain digest agrees', () => {
    const digest = digestOf(proposal())
    const reviewed = reviewOf(proposal({ digest }))
    const fresh = reviewOf(proposal({ digest }))

    const verdict = verifyIssuerChangeReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, true)
    assert.equal(verdict.differences.length, 0)
  })

  it('refuses when the issuer was substituted after display', () => {
    const reviewed = reviewOf(proposal({ issuer: ACCOUNT_B, digest: digestOf(proposal()) }))
    const changed = proposal({ issuer: ACCOUNT_A })
    const fresh = reviewOf({ ...changed, digest: digestOf(changed) })

    const verdict = verifyIssuerChangeReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'changed')
    const diff = verdict.differences.find(d => d.label === 'Issuer')
    assert.ok(diff, 'the issuer difference is reported')
    assert.equal(diff.reviewed, ACCOUNT_B)
    assert.equal(diff.fresh, ACCOUNT_A)
  })

  it('refuses when add vs remove changed after display', () => {
    const reviewed = reviewOf(proposal({ action: 'add', digest: digestOf(proposal()) }))
    const changed = proposal({ action: 'remove' })
    const fresh = reviewOf({ ...changed, digest: digestOf(changed) })

    const verdict = verifyIssuerChangeReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'changed')
    assert.ok(verdict.differences.some(d => d.label === 'Action'))
  })

  it('refuses when the on-chain digest describes different content', () => {
    const otherDigest = computeIssuerChangeDigest({ action: 'remove', issuer: ACCOUNT_B })
    const reviewed = reviewOf(proposal({ digest: digestOf(proposal()) }))
    const fresh = reviewOf(proposal({ digest: otherDigest }))

    const verdict = verifyIssuerChangeReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'onchain-mismatch')
  })

  it('refuses when the contract does not return the digest', () => {
    const reviewed = reviewOf(proposal({ digest: digestOf(proposal()) }))
    const fresh = reviewOf(proposal({ digest: null }))

    const verdict = verifyIssuerChangeReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'digest-unavailable')
  })

  it('refuses when the proposal is gone', () => {
    const reviewed = reviewOf(proposal({ digest: digestOf(proposal()) }))
    const fresh = buildIssuerChangeReview(null, 2)

    const verdict = verifyIssuerChangeReview({ reviewed, fresh, nowSeconds: FIXED_NOW })

    assert.equal(verdict.ok, false)
    assert.equal(verdict.code, 'missing')
  })

  it('refuses an expired proposal and accepts the last second before expiry', () => {
    const digest = digestOf(proposal())

    const expired = proposal({ digest, expiresAt: FIXED_NOW - 1 })
    const blocked = verifyIssuerChangeReview({
      reviewed: reviewOf(expired),
      fresh: reviewOf(expired),
      nowSeconds: FIXED_NOW,
    })
    assert.equal(blocked.ok, false)
    assert.equal(blocked.code, 'expired')

    const alive = proposal({ digest, expiresAt: FIXED_NOW + 1 })
    const allowed = verifyIssuerChangeReview({
      reviewed: reviewOf(alive),
      fresh: reviewOf(alive),
      nowSeconds: FIXED_NOW,
    })
    assert.equal(allowed.ok, true)
  })
})

// ─── Status and execution gate ───────────────────────────────────────────────

describe('issuer proposal status', () => {
  it('reports missing approvals before the threshold', () => {
    const review = reviewOf(proposal({ approvals: [ACCOUNT_A] }))
    const status = describeIssuerProposalStatus(review, FIXED_NOW)

    assert.equal(status.state, 'awaiting-approvals')
    assert.match(status.label, /1 of 2/)
    assert.match(status.label, /1 more needed/)
  })

  it('reports the timelock once approved but before execute_after', () => {
    const review = reviewOf(proposal({ approvals: [ACCOUNT_A, ACCOUNT_B] }))
    const status = describeIssuerProposalStatus(review, FIXED_NOW)

    assert.equal(status.state, 'timelocked')
    assert.match(status.label, /72h|3d/)
    assert.equal(canExecuteIssuerChange(review, FIXED_NOW), false)
  })

  it('reports executable once approved and inside the window', () => {
    const review = reviewOf(proposal({ approvals: [ACCOUNT_A, ACCOUNT_B] }))
    const status = describeIssuerProposalStatus(review, FIXED_NOW + TIMELOCK)

    assert.equal(status.state, 'executable')
    assert.equal(canExecuteIssuerChange(review, FIXED_NOW + TIMELOCK), true)
  })

  it('reports expired and refuses execution after expires_at', () => {
    const review = reviewOf(proposal({ approvals: [ACCOUNT_A, ACCOUNT_B] }))
    const status = describeIssuerProposalStatus(review, FIXED_NOW + VALIDITY + 1)

    assert.equal(status.state, 'expired')
    assert.equal(canExecuteIssuerChange(review, FIXED_NOW + VALIDITY + 1), false)
  })
})

// ─── Decoding ────────────────────────────────────────────────────────────────

describe('issuer action decoding', () => {
  it('accepts the three shapes scValToNative may return', () => {
    assert.equal(parseIssuerAction('Add'), 'add')
    assert.equal(parseIssuerAction('remove'), 'remove')
    assert.equal(parseIssuerAction({ tag: 'Remove' }), 'remove')
    assert.equal(parseIssuerAction(['Add']), 'add')
  })

  it('returns null for anything it does not recognise instead of guessing', () => {
    assert.equal(parseIssuerAction('Freeze'), null)
    assert.equal(parseIssuerAction(undefined), null)
    assert.equal(parseIssuerAction({}), null)
  })
})
