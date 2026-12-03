// ─── Wallet ───────────────────────────────────────────────────────────────────

import type { IssuerChangeProposal } from './compliantIdProposal'

export interface StellarWalletConnection {
  address: string
  network: string
}

// ─── Proposal Types (mirror of Soroban contract storage_types.rs) ─────────────

/**
 * Fields a proposal may carry beyond its content. They are null only when the
 * deployed contract version does not provide them: the console then says so
 * instead of inventing a window, and the digest guard fails closed.
 */
export interface ProposalTiming {
  /** Unix seconds before which execution is not allowed. */
  executeAfter: number | null
  /** Unix seconds after which the proposal can no longer execute. */
  expiresAt: number | null
  /** `get_*_proposal_hash` as lower-case hex; the digest the approval must carry. */
  digest: string | null
  /**
   * Threshold in force when the proposal was opened. The contract judges the
   * proposal against this snapshot, not against the current threshold, so the
   * console displays and counts against it too. Absent on contract versions
   * that do not snapshot it.
   */
  thresholdSnapshot?: number
  /** Committee generation the proposal belongs to; a change invalidates it. */
  committeeEpoch?: number
}

export interface UpgradeProposal extends ProposalTiming {
  wasmHash: string            // hex-encoded BytesN<32>
  proposer: string            // Stellar address
  approvals: string[]         // list of addresses that have approved
}

export type AdminAction = 'add' | 'remove'

export interface AdminProposal extends ProposalTiming {
  action: AdminAction
  target: string              // address to add or remove
  proposer: string
  approvals: string[]
}

export interface ThresholdProposal extends ProposalTiming {
  newThreshold: number
  proposer: string
  approvals: string[]
}

export interface UnpauseProposal extends ProposalTiming {
  proposer: string
  approvals: string[]
}

export type FreezeAction = 'freeze' | 'unfreeze'

export interface FreezeProposal extends ProposalTiming {
  action: FreezeAction
  target: string              // address to freeze or unfreeze
  proposer: string
  approvals: string[]
}

export interface SeizureProposal extends ProposalTiming {
  target: string              // frozen account to confiscate from
  destination: string         // address to send seized tokens to
  amount: string              // raw i128 amount as string (display conversion done in UI)
  proposer: string
  approvals: string[]
}

export interface PaymentTokenProposal extends ProposalTiming {
  action: 'add' | 'remove'
  token: string
  proposer: string
  approvals: string[]
}

/**
 * M-of-N signer key rotation. The key authorizes every signed mint, so
 * replacing it is proposed, approved and then explicitly executed inside
 * `[executeAfter, expiresAt]`.
 */
export interface SignerRotationProposal extends ProposalTiming {
  newSigner: string           // hex-encoded BytesN<32> Ed25519 public key
  proposer: string
  approvals: string[]
}

export type RecoveryAction = 'burn' | 'sweep'

/**
 * M-of-N recovery action. The only value-moving path available while the token
 * is paused. Reaching the threshold only records the last approval: the action
 * becomes executable after the governance timelock, is refused once it expires,
 * and always needs an explicit `execute_recovery`. Both window fields are part
 * of the kind-9 digest, so an approval covers exactly when it can run.
 */
export interface RecoveryProposal extends ProposalTiming {
  kind: RecoveryAction
  /** Burn source for `burn`, destination for `sweep`. */
  target: string
  /** Raw i128 amount as string (display conversion done in the UI). */
  amount: string
  proposer: string
  approvals: string[]
}

/**
 * M-of-N compliance registry change. The registry address is what makes
 * `transfer`, `transfer_from` and every mint fail closed, so replacing it needs
 * the threshold plus the governance timelock and an explicit
 * `execute_compliance_registry` inside `[executeAfter, expiresAt]`. Reaching the
 * threshold no longer changes the registry. The window is revalidated at
 * execution, not bound in the kind-10 digest.
 */
export interface ComplianceRegistryProposal extends ProposalTiming {
  /** Address of the Compliant-ID registry that would replace the current one. */
  newRegistry: string
  proposer: string
  approvals: string[]
}

/**
 * Result of `get_compliance_registry()`, which returns `Option<Address>`.
 *
 * - `configured`: movement is validated against this registry.
 * - `none`: the contract has no registry and therefore denies every transfer,
 *   `transfer_from` and mint. This is "movement disabled", not "unrestricted".
 * - `unavailable`: the read itself failed (a contract that predates the getter,
 *   or an RPC/simulation problem). The enforcement state is unknown.
 */
export type ComplianceRegistryState =
  | { status: 'configured'; address: string }
  | { status: 'none' }
  | { status: 'unavailable' }

// ─── Contract State ───────────────────────────────────────────────────────────

export interface LunarxyContractState {
  admins: string[]
  threshold: number
  paused: boolean
  version: number
  upgradeProposal: UpgradeProposal | null
  adminProposal: AdminProposal | null
  thresholdProposal: ThresholdProposal | null
  unpauseProposal: UnpauseProposal | null
  freezeProposal: FreezeProposal | null
  seizureProposal: SeizureProposal | null
  paymentTokenProposal: PaymentTokenProposal | null
  signerRotationProposal: SignerRotationProposal | null
  recoveryProposal: RecoveryProposal | null
  complianceProposal: ComplianceRegistryProposal | null
  /** `get_signer_key`: the Ed25519 key that authorizes signed mints, if set. */
  signerKey: string | null
  /** `get_governance_timelock`: delay before an upgrade or rotation executes. */
  governanceTimelock: number | null
  /** `get_compliance_registry()`: the registry in force, or why it could not be read. */
  complianceRegistry: ComplianceRegistryState
}

// ─── TX result ────────────────────────────────────────────────────────────────

export interface StellarTxResult {
  txHash: string
  success: boolean
  errorMessage?: string
}

// ─── Compliant-ID Contract Types ──────────────────────────────────────────────

export type ComplianceStatus = 'Unverified' | 'Verified' | 'Suspended' | 'Revoked'

export interface UserComplianceRecord {
  status: ComplianceStatus
  level: number                 // verification tier (min 1)
  expiresAt: number             // ledger timestamp
  countryCode: string           // ISO country code (e.g. "US", "ES")
  issuer: string                // Stellar address of the trusted issuer that wrote this record
}

export interface CompliantIdContractState {
  /** Full administrator set (`get_admins`), not the legacy single-admin getter. */
  admins: string[]
  /** M-of-N threshold (`get_threshold`); 0 means the ABI could not be read. */
  threshold: number
  /** `get_governance_timelock`; null when the ABI could not be read. */
  governanceTimelock: number | null
  /**
   * True when the registry answers `get_issuer_proposal_hash`. False means an
   * older deployment without the issuer-proposal entry points, so the console
   * must refuse to change the trusted set.
   */
  issuerGovernanceSupported: boolean
  /** Open add/remove trusted-issuer proposal, with its on-chain digest. */
  issuerProposal: IssuerChangeProposal | null
  trustedIssuers: string[]
  restrictedCountries: string[]
}
