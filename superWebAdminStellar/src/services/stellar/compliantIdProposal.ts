/**
 * Review, status and execution gate for Compliant-ID trusted-issuer changes.
 *
 * The console never approves a proposal it has not just read from the contract.
 * `buildIssuerChangeReview` turns a `get_issuer_proposal` read (plus the digest
 * from `get_issuer_proposal_hash`) into the exact values the administrator
 * reviews, and `verifyIssuerChangeReview` fails closed when that fresh read no
 * longer matches what was displayed, when the proposal expired, or when the
 * contract did not return a digest to bind the approval to.
 *
 * This file is the Compliant-ID counterpart of `proposalReview.ts`. It reuses
 * the generic guard and the window helpers from there, but uses its own
 * `CID-GOV` digest (`compliantIdDigest.ts`); the LunarXY `LXY-GOV` digest is a
 * different family and must not be reused here.
 */
import { computeIssuerChangeDigest, type IssuerChangeAction } from './compliantIdDigest'
import {
  describeProposalWindow,
  verifyProposalReview,
  type ExecutionWindowState,
  type GuardVerdict,
  type ProposalReviewField,
} from './proposalReview'

/** A `get_issuer_proposal()` read, decoded into display-friendly fields. */
export interface IssuerChangeProposal {
  action: IssuerChangeAction
  issuer: string
  proposer: string
  approvals: string[]
  /** Unix seconds, as stored by the contract. */
  executeAfter: number | null
  /** Unix seconds, as stored by the contract. */
  expiresAt: number | null
  /** `get_issuer_proposal_hash` as lower-case hex, or null when the read failed. */
  digest: string | null
  /** Threshold in force when the proposal was opened. */
  thresholdSnapshot?: number
  /** Committee generation the proposal belongs to. */
  committeeEpoch?: number
}

/** What the administrator reviews before approving or executing. */
export interface IssuerChangeReview {
  action: IssuerChangeAction
  issuer: string
  proposer: string
  approvals: string[]
  /** Locally recomputed `CID-GOV` digest: exactly what is displayed and signed. */
  digest: string
  /** Digest returned by the contract, pre-read, or null when it failed. */
  onChainDigest: string | null
  /** Exact values shown, in display order. */
  fields: ProposalReviewField[]
  executeAfter: number | null
  expiresAt: number | null
  /** The snapshot the contract judges this proposal against. */
  threshold: number
}

export type IssuerProposalState =
  | 'awaiting-approvals'
  | 'timelocked'
  | 'executable'
  | 'expired'

export interface IssuerProposalStatus {
  state: IssuerProposalState
  label: string
}

export const ISSUER_ACTION_LABEL: Record<IssuerChangeAction, string> = {
  add: 'Add trusted issuer',
  remove: 'Remove trusted issuer',
}

/** Action tag, independent of whether the SDK decoded the enum as a string. */
export function parseIssuerAction(raw: unknown): IssuerChangeAction | null {
  let tag = ''
  if (typeof raw === 'string') {
    tag = raw
  } else if (Array.isArray(raw) && typeof raw[0] === 'string') {
    tag = raw[0]
  } else if (raw && typeof raw === 'object' && 'tag' in raw) {
    tag = String((raw as { tag?: unknown }).tag ?? '')
  }
  const normalized = tag.toLowerCase()
  if (normalized === 'add') return 'add'
  if (normalized === 'remove') return 'remove'
  return null
}

/**
 * Build the review for an active issuer proposal.
 *
 * Returns null when there is no proposal — or when it cannot be read well
 * enough to review (an unparseable action must never be displayed as "add").
 */
export function buildIssuerChangeReview(
  proposal: IssuerChangeProposal | null,
  liveThreshold: number,
): IssuerChangeReview | null {
  if (!proposal) return null

  const threshold = proposal.thresholdSnapshot ?? liveThreshold

  return {
    action: proposal.action,
    issuer: proposal.issuer,
    proposer: proposal.proposer,
    approvals: proposal.approvals,
    digest: computeIssuerChangeDigest({ action: proposal.action, issuer: proposal.issuer }),
    onChainDigest: proposal.digest,
    fields: [
      { label: 'Action', value: ISSUER_ACTION_LABEL[proposal.action] },
      { label: 'Issuer', value: proposal.issuer },
      { label: 'Proposer', value: proposal.proposer },
      {
        label: 'Approvals',
        value: `${proposal.approvals.length} of ${threshold} (${
          proposal.approvals.join(', ') || 'none'
        })`,
      },
    ],
    executeAfter: proposal.executeAfter,
    expiresAt: proposal.expiresAt,
    threshold,
  }
}

/**
 * State of the proposal as a single label, covering both gates the operator
 * needs to understand: approvals and the execution window.
 */
export function describeIssuerProposalStatus(
  review: IssuerChangeReview,
  nowSeconds: number,
): IssuerProposalStatus {
  const window: { state: ExecutionWindowState; label: string } = describeProposalWindow(
    review,
    nowSeconds,
  )
  const approvals = review.approvals.length

  if (window.state === 'expired') {
    return { state: 'expired', label: `${window.label}. It cannot be executed; propose it again.` }
  }

  if (approvals < review.threshold) {
    const missing = review.threshold - approvals
    return {
      state: 'awaiting-approvals',
      label: `Awaiting approvals: ${approvals} of ${review.threshold} — ${missing} more needed.`,
    }
  }

  if (window.state === 'blocked-early') {
    return {
      state: 'timelocked',
      label: `Approved (${approvals} of ${review.threshold}). ${window.label}.`,
    }
  }

  return {
    state: 'executable',
    label: `Approved (${approvals} of ${review.threshold}) and inside the execution window. Executable now.`,
  }
}

/**
 * Whether the proposal may be executed right now: threshold reached, timelock
 * elapsed, not expired. Advisory only — the contract revalidates every gate.
 */
export function canExecuteIssuerChange(
  review: IssuerChangeReview,
  nowSeconds: number,
): boolean {
  return describeIssuerProposalStatus(review, nowSeconds).state === 'executable'
}

/**
 * Fail-closed guard for an approval or execution signature.
 *
 * `reviewed` is the review that was on screen; `fresh` is built from a read
 * performed immediately before signing. Any difference, an expired proposal, a
 * missing contract digest or a digest mismatch blocks the signature.
 */
export function verifyIssuerChangeReview(args: {
  reviewed: IssuerChangeReview | null
  fresh: IssuerChangeReview | null
  nowSeconds: number
}): GuardVerdict {
  return verifyProposalReview(args)
}

/** Multi-line summary used by the confirmation prompt. */
export function describeIssuerChangeReview(review: IssuerChangeReview): string {
  return [
    ISSUER_ACTION_LABEL[review.action],
    ...review.fields.map(f => `${f.label}: ${f.value}`),
    `Proposal hash: ${review.digest}`,
  ].join('\n')
}
