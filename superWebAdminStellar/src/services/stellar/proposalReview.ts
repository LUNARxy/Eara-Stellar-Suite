/**
 * Review snapshots and the fail-closed guard that runs before an approval is
 * signed.
 *
 * The console never signs from the state it rendered earlier. On every approval
 * it re-reads the proposal from the contract, rebuilds the review, and compares
 * that fresh review with the one the administrator actually saw. The signed
 * digest always comes from the fresh read, and the contract rejects it if the
 * stored proposal does not hash to the same value.
 */
import {
  computeProposalDigest,
  PROPOSAL_KIND_LABEL,
  type ProposalDigestInput,
  type ProposalKind,
} from './proposalDigest'
import type { LunarxyContractState } from './StellarTypes'

export interface ProposalReviewField {
  label: string
  value: string
}

export interface ProposalReview {
  kind: ProposalKind
  /** Locally recomputed digest: exactly what is displayed and signed. */
  digest: string
  /** Digest returned by `get_*_proposal_hash`, when the read succeeded. */
  onChainDigest: string | null
  /** Exact values the administrator reviews, in display order. */
  fields: ProposalReviewField[]
  /** Unix seconds; null when the contract version has no timelock. */
  executeAfter: number | null
  /** Unix seconds; null when the contract version has no expiry. */
  expiresAt: number | null
  /** Threshold this proposal is judged against (the snapshot taken when it opened). */
  threshold: number
}

export interface ProposalFieldDiff {
  label: string
  reviewed: string
  fresh: string
}

export type GuardCode =
  | 'missing'
  | 'changed'
  | 'expired'
  | 'window-unavailable'
  | 'digest-unavailable'
  | 'onchain-mismatch'

export interface GuardVerdict {
  ok: boolean
  code?: GuardCode
  message?: string
  differences: ProposalFieldDiff[]
}

export type ExecutionWindowState = 'no-window' | 'blocked-early' | 'open' | 'expired'

const APPROVAL_COUNT_LABEL = 'Approvals'

function approvalsLabel(approvals: string[], threshold: number): string {
  return `${approvals.length} of ${threshold} (${approvals.join(', ') || 'none'})`
}

interface ProposalDescription {
  input: ProposalDigestInput
  fields: ProposalReviewField[]
}

/**
 * Content and display fields for one proposal kind, taken from the same read so
 * the digest and the values the administrator sees can never describe different
 * proposals.
 */
function describeProposal(
  state: LunarxyContractState,
  kind: ProposalKind,
): ProposalDescription | null {
  const threshold = state.threshold
  // The contract counts approvals against the threshold snapshot taken when the
  // proposal was opened. Fall back to the live threshold only for a contract
  // version that does not snapshot it.
  const approvals = (approvals: string[], snapshot?: number) =>
    approvalsLabel(approvals, snapshot ?? threshold)

  switch (kind) {
    case 'upgrade': {
      const p = state.upgradeProposal
      if (!p) return null
      return {
        input: { kind: 'upgrade', wasmHash: p.wasmHash },
        fields: [
          { label: 'WASM hash', value: p.wasmHash },
          { label: 'Proposer', value: p.proposer },
          { label: APPROVAL_COUNT_LABEL, value: approvals(p.approvals, p.thresholdSnapshot) },
        ],
      }
    }
    case 'admin': {
      const p = state.adminProposal
      if (!p) return null
      return {
        input: { kind: 'admin', action: p.action, target: p.target },
        fields: [
          { label: 'Action', value: p.action },
          { label: 'Target', value: p.target },
          { label: 'Proposer', value: p.proposer },
          { label: APPROVAL_COUNT_LABEL, value: approvals(p.approvals, p.thresholdSnapshot) },
        ],
      }
    }
    case 'threshold': {
      const p = state.thresholdProposal
      if (!p) return null
      return {
        input: { kind: 'threshold', newThreshold: p.newThreshold },
        fields: [
          { label: 'New threshold', value: String(p.newThreshold) },
          { label: 'Proposer', value: p.proposer },
          { label: APPROVAL_COUNT_LABEL, value: approvals(p.approvals, p.thresholdSnapshot) },
        ],
      }
    }
    case 'unpause': {
      const p = state.unpauseProposal
      if (!p) return null
      return {
        input: { kind: 'unpause' },
        fields: [
          { label: 'Proposer', value: p.proposer },
          { label: APPROVAL_COUNT_LABEL, value: approvals(p.approvals, p.thresholdSnapshot) },
        ],
      }
    }
    case 'freeze': {
      const p = state.freezeProposal
      if (!p) return null
      return {
        input: { kind: 'freeze', action: p.action, target: p.target },
        fields: [
          { label: 'Action', value: p.action },
          { label: 'Target', value: p.target },
          { label: 'Proposer', value: p.proposer },
          { label: APPROVAL_COUNT_LABEL, value: approvals(p.approvals, p.thresholdSnapshot) },
        ],
      }
    }
    case 'seizure': {
      const p = state.seizureProposal
      if (!p) return null
      return {
        input: {
          kind: 'seizure',
          target: p.target,
          destination: p.destination,
          amount: p.amount,
        },
        fields: [
          { label: 'Target', value: p.target },
          { label: 'Destination', value: p.destination },
          { label: 'Amount (raw)', value: p.amount },
          { label: 'Proposer', value: p.proposer },
          { label: APPROVAL_COUNT_LABEL, value: approvals(p.approvals, p.thresholdSnapshot) },
        ],
      }
    }
    case 'payment_token': {
      const p = state.paymentTokenProposal
      if (!p) return null
      return {
        input: { kind: 'payment_token', action: p.action, token: p.token },
        fields: [
          { label: 'Action', value: p.action },
          { label: 'Token', value: p.token },
          { label: 'Proposer', value: p.proposer },
          { label: APPROVAL_COUNT_LABEL, value: approvals(p.approvals, p.thresholdSnapshot) },
        ],
      }
    }
    case 'signer_rotation': {
      const p = state.signerRotationProposal
      if (!p) return null
      return {
        input: { kind: 'signer_rotation', newSigner: p.newSigner },
        fields: [
          { label: 'New signer key', value: p.newSigner },
          { label: 'Proposer', value: p.proposer },
          { label: APPROVAL_COUNT_LABEL, value: approvals(p.approvals, p.thresholdSnapshot) },
        ],
      }
    }
    case 'recovery': {
      const p = state.recoveryProposal
      if (!p) return null
      return {
        input: {
          kind: 'recovery',
          recoveryKind: p.kind,
          target: p.target,
          amount: p.amount,
          // The contract always binds the window. A contract version that does
          // not report it cannot match this digest, so the guard fails closed
          // with `digest-unavailable` or `onchain-mismatch`.
          executeAfter: p.executeAfter ?? 0,
          expiresAt: p.expiresAt ?? 0,
        },
        fields: [
          { label: 'Recovery action', value: p.kind },
          { label: p.kind === 'sweep' ? 'Sweep to' : 'Burn from', value: p.target },
          { label: 'Amount (raw)', value: p.amount },
          { label: 'Proposer', value: p.proposer },
          { label: APPROVAL_COUNT_LABEL, value: approvals(p.approvals, p.thresholdSnapshot) },
        ],
      }
    }
    case 'compliance_registry': {
      const p = state.complianceProposal
      if (!p) return null
      return {
        input: { kind: 'compliance_registry', newRegistry: p.newRegistry },
        fields: [
          { label: 'New registry', value: p.newRegistry },
          { label: 'Proposer', value: p.proposer },
          { label: APPROVAL_COUNT_LABEL, value: approvals(p.approvals, p.thresholdSnapshot) },
        ],
      }
    }
  }
}

/** The active proposal for one kind, from a state snapshot. */
function selectProposal(
  state: LunarxyContractState,
  kind: ProposalKind,
): { approvals: string[]; executeAfter?: number | null; expiresAt?: number | null; digest?: string | null; thresholdSnapshot?: number } | null {
  switch (kind) {
    case 'upgrade': return state.upgradeProposal
    case 'admin': return state.adminProposal
    case 'threshold': return state.thresholdProposal
    case 'unpause': return state.unpauseProposal
    case 'freeze': return state.freezeProposal
    case 'seizure': return state.seizureProposal
    case 'payment_token': return state.paymentTokenProposal
    case 'signer_rotation': return state.signerRotationProposal
    case 'recovery': return state.recoveryProposal
    case 'compliance_registry': return state.complianceProposal
  }
}

/** Number of approvals on the active proposal of one kind (0 when there is none). */
export function proposalApprovalCount(
  state: LunarxyContractState,
  kind: ProposalKind,
): number {
  return selectProposal(state, kind)?.approvals.length ?? 0
}

function timingFor(
  state: LunarxyContractState,
  kind: ProposalKind,
): {
  executeAfter: number | null
  expiresAt: number | null
  onChainDigest: string | null
  threshold: number
} {
  const proposal = selectProposal(state, kind)

  return {
    executeAfter: proposal?.executeAfter ?? null,
    expiresAt: proposal?.expiresAt ?? null,
    onChainDigest: proposal?.digest ?? null,
    threshold: proposal?.thresholdSnapshot ?? state.threshold,
  }
}

/**
 * Build the review for one proposal kind from a contract-state snapshot.
 * Returns null when that kind has no active proposal.
 */
export function buildProposalReview(
  state: LunarxyContractState,
  kind: ProposalKind,
): ProposalReview | null {
  const description = describeProposal(state, kind)
  if (!description) return null

  return {
    kind,
    digest: computeProposalDigest(description.input),
    ...timingFor(state, kind),
    fields: description.fields,
  }
}

/** Build every review present in a state snapshot, keyed by kind. */
export function buildProposalReviews(
  state: LunarxyContractState,
): Partial<Record<ProposalKind, ProposalReview>> {
  const kinds: ProposalKind[] = [
    'upgrade',
    'admin',
    'threshold',
    'unpause',
    'freeze',
    'seizure',
    'payment_token',
    'signer_rotation',
    'recovery',
    'compliance_registry',
  ]
  const reviews: Partial<Record<ProposalKind, ProposalReview>> = {}
  for (const kind of kinds) {
    const review = buildProposalReview(state, kind)
    if (review) reviews[kind] = review
  }
  return reviews
}

function diffFields(
  reviewed: ProposalReviewField[],
  fresh: ProposalReviewField[],
): ProposalFieldDiff[] {
  const labels = new Set([...reviewed.map(f => f.label), ...fresh.map(f => f.label)])
  const differences: ProposalFieldDiff[] = []
  for (const label of labels) {
    const before = reviewed.find(f => f.label === label)?.value ?? '(absent)'
    const after = fresh.find(f => f.label === label)?.value ?? '(absent)'
    if (before !== after) differences.push({ label, reviewed: before, fresh: after })
  }
  return differences
}

/**
 * The parts of a review the guard needs. Both the LunarXY review and the
 * Compliant-ID issuer review satisfy it, so the same fail-closed comparison is
 * used for both digest families instead of a second, subtly different copy.
 */
export interface ReviewableProposal {
  /** Locally recomputed digest: exactly what is displayed and signed. */
  digest: string
  /** Digest returned by the matching `get_*_proposal_hash`, when the read succeeded. */
  onChainDigest: string | null
  /** Exact values the administrator reviews, in display order. */
  fields: ProposalReviewField[]
  /** Unix seconds; null when the contract version has no timelock. */
  executeAfter: number | null
  /** Unix seconds; null when the contract version has no expiry. */
  expiresAt: number | null
}

export interface VerifyProposalReviewArgs {
  /** The review the administrator was shown when they clicked. */
  reviewed: ReviewableProposal | null
  /** The review built from a read performed right now. */
  fresh: ReviewableProposal | null
  /** Unix seconds. */
  nowSeconds: number
  /**
   * Refuse a proposal that reports neither window bound. Recovery and registry
   * changes now always carry one; an older contract that does not is a
   * different ABI, and its approval must not be signed.
   */
  requireWindow?: boolean
}

/** True for the kinds whose contract always stores an execution window. */
export function requiresExecutionWindow(kind: ProposalKind): boolean {
  return kind === 'recovery' || kind === 'compliance_registry'
}

/** True when a review is missing either window bound. */
export function isExecutionWindowMissing(review: ProposalWindowFields): boolean {
  return review.executeAfter === null || review.expiresAt === null
}

/**
 * Decide whether an approval may be signed.
 *
 * Fails closed on every uncertainty: a proposal that disappeared, an expired
 * proposal, a digest the contract would not reproduce, and any difference
 * against what was displayed all block signing.
 */
export function verifyProposalReview({
  reviewed,
  fresh,
  nowSeconds,
  requireWindow,
}: VerifyProposalReviewArgs): GuardVerdict {
  if (!fresh) {
    return {
      ok: false,
      code: 'missing',
      message:
        'The proposal is no longer active on-chain (it may have been cancelled or executed). Nothing was signed.',
      differences: [],
    }
  }

  if (requireWindow && isExecutionWindowMissing(fresh)) {
    return {
      ok: false,
      code: 'window-unavailable',
      message:
        'The contract did not report the proposal execution window, so this console cannot tell when ' +
        'the change is allowed to run. This is a different contract version: deploy the console and ' +
        'the contract together. Nothing was signed.',
      differences: [],
    }
  }

  if (fresh.expiresAt !== null && nowSeconds >= fresh.expiresAt) {
    return {
      ok: false,
      code: 'expired',
      message: `The proposal expired at ${new Date(fresh.expiresAt * 1000).toISOString()}. Nothing was signed.`,
      differences: [],
    }
  }

  if (fresh.onChainDigest === null) {
    return {
      ok: false,
      code: 'digest-unavailable',
      message:
        'The contract did not return the proposal digest, so the approval cannot be bound to it. ' +
        'Reload and try again; if it persists, the console and the deployed contract are different ' +
        'versions and need a joint redeploy. Nothing was signed.',
      differences: [],
    }
  }

  if (fresh.onChainDigest !== fresh.digest) {
    return {
      ok: false,
      code: 'onchain-mismatch',
      message:
        'The digest read from the contract does not match the digest computed from the displayed values. ' +
        'This is a fail-closed stop: nothing was signed. Reload the proposal and report this if it persists.',
      differences: [],
    }
  }

  if (!reviewed) {
    return {
      ok: false,
      code: 'changed',
      message: 'This proposal was never reviewed in the current view. Reload and review it before approving.',
      differences: [],
    }
  }

  const differences = diffFields(reviewed.fields, fresh.fields)
  if (reviewed.digest !== fresh.digest || differences.length > 0) {
    return {
      ok: false,
      code: 'changed',
      message:
        'The proposal changed after it was displayed. Review the new values before approving; nothing was signed.',
      differences,
    }
  }

  return { ok: true, differences: [] }
}

/** Window fields shared by every proposal review, whatever its digest family. */
export interface ProposalWindowFields {
  /** Unix seconds; null when the contract version has no timelock. */
  executeAfter: number | null
  /** Unix seconds; null when the contract version has no expiry. */
  expiresAt: number | null
}

/** Human-readable window state for a proposal. */
export function describeProposalWindow(
  review: ProposalWindowFields,
  nowSeconds: number,
): { state: ExecutionWindowState; label: string } {
  if (review.expiresAt !== null && nowSeconds >= review.expiresAt) {
    return { state: 'expired', label: `Expired at ${formatTimestamp(review.expiresAt)}` }
  }

  if (review.executeAfter !== null && nowSeconds < review.executeAfter) {
    const remaining = formatDuration(review.executeAfter - nowSeconds)
    return {
      state: 'blocked-early',
      label: `Timelocked — executable in ${remaining} (${formatTimestamp(review.executeAfter)})`,
    }
  }

  if (review.executeAfter !== null || review.expiresAt !== null) {
    const parts: string[] = []
    if (review.executeAfter !== null) parts.push(`timelock satisfied at ${formatTimestamp(review.executeAfter)}`)
    if (review.expiresAt !== null) {
      parts.push(`expires in ${formatDuration(review.expiresAt - nowSeconds)}`)
    }
    return { state: 'open', label: parts.join(' · ') }
  }

  return {
    state: 'no-window',
    label:
      'No timelock or expiry on this proposal — reaching the threshold does not execute it. ' +
      'An administrator must execute it explicitly.',
  }
}

export interface ExecutionReadiness {
  ok: boolean
  message: string
}

/** The fields execution readiness needs: the window plus the judged threshold. */
export interface ExecutionReviewContext extends ProposalWindowFields {
  threshold: number
}

/**
 * Whether an approved proposal may be executed right now.
 *
 * Execution is a separate step in this contract version: reaching the threshold
 * no longer carries it out. The window (`[execute_after, expires_at]`) gates the
 * kinds that have one, and the approval count gates every kind. The result is
 * advisory copy for the button; the contract revalidates all of it.
 */
export function describeExecutionReadiness(
  review: ExecutionReviewContext,
  approvals: number,
  nowSeconds: number,
): ExecutionReadiness {
  const window = describeProposalWindow(review, nowSeconds)

  if (window.state === 'expired') {
    return { ok: false, message: `${window.label}. It cannot be executed; propose it again.` }
  }

  if (window.state === 'blocked-early') {
    return { ok: false, message: `${window.label}. Wait for the timelock before executing.` }
  }

  if (approvals < review.threshold) {
    return {
      ok: false,
      message: `Needs ${review.threshold - approvals} more approval(s): ${approvals} of ${review.threshold}.`,
    }
  }

  return {
    ok: true,
    message:
      window.state === 'no-window'
        ? `Approved (${approvals} of ${review.threshold}). Executable now.`
        : `Approved (${approvals} of ${review.threshold}) and inside the execution window.`,
  }
}

export function formatTimestamp(unixSeconds: number): string {
  return new Date(unixSeconds * 1000).toISOString().replace('.000Z', 'Z')
}

export function formatDuration(totalSeconds: number): string {
  const seconds = Math.max(0, Math.floor(totalSeconds))
  const days = Math.floor(seconds / 86_400)
  const hours = Math.floor((seconds % 86_400) / 3_600)
  const minutes = Math.floor((seconds % 3_600) / 60)
  if (days > 0) return `${days}d ${hours}h`
  if (hours > 0) return `${hours}h ${minutes}m`
  if (minutes > 0) return `${minutes}m`
  return `${seconds}s`
}

/** Multi-line summary used by the confirmation prompt. */
export function describeReview(review: ProposalReview): string {
  return [
    `${PROPOSAL_KIND_LABEL[review.kind]}`,
    ...review.fields.map(f => `${f.label}: ${f.value}`),
    `Proposal hash: ${review.digest}`,
  ].join('\n')
}
