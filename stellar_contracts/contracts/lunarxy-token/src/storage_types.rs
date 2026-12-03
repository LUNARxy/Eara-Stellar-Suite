use soroban_sdk::{contracttype, Address, BytesN};

// --- TTL Constants ---

/// Threshold for instance storage TTL extension (approx 30 days).
pub const INSTANCE_LIFETIME_THRESHOLD: u32 = 518_400;
/// Bump amount for instance storage TTL (approx 60 days).
pub const INSTANCE_BUMP_AMOUNT: u32 = 1_036_800;

/// Threshold for balance (persistent) storage TTL extension.
pub const BALANCE_LIFETIME_THRESHOLD: u32 = 518_400;
/// Bump amount for balance (persistent) storage TTL.
pub const BALANCE_BUMP_AMOUNT: u32 = 1_036_800;

/// Threshold for the signed-mint nonce (persistent) storage TTL extension.
pub const NONCE_LIFETIME_THRESHOLD: u32 = 259_200;
/// Ledgers covered by the longest quote the backend may issue
/// (`MAX_QUOTE_TTL_SECONDS` = 3_600 in `api/v1/services/quotes.py`) at the
/// 5-second Stellar close time.
pub const QUOTE_VALIDITY_LEDGERS: u32 = 720;
/// Operational window after a quote expires: reconciliation, evidence
/// collection and manual review all happen against the same nonce. 30 days.
pub const OPERATIONAL_WINDOW_LEDGERS: u32 = 30 * 17_280;
/// Every nonce write extends the entry to at least this many ledgers, so it
/// cannot be archived while a quote it authorized is still actionable
/// (decision 42).
pub const NONCE_BUMP_AMOUNT: u32 = OPERATIONAL_WINDOW_LEDGERS + QUOTE_VALIDITY_LEDGERS;

// --- Supply and governance policy ---

/// Hard ceiling on total supply. Every issuance path enforces it, so no
/// compromised signer or administrator can inflate the token past this bound.
/// The token uses zero decimals, so this is whole tokens.
pub const MAX_SUPPLY: i128 = 1_000_000_000_000;

/// Minimum and maximum size of the administrator set. The bounds are checked
/// when a change is proposed and again when it executes, and they are the same
/// bounds the constructor enforces (decision 45).
pub const MIN_ADMINS: u32 = 3;
pub const MAX_ADMINS: u32 = 10;

/// Default delay between the proposal and the executable window for upgrades
/// and signer rotations (72 hours). Stored per contract so a later governance
/// change can shorten it in development without redeploying code.
pub const DEFAULT_GOVERNANCE_TIMELOCK: u64 = 72 * 60 * 60;

/// How long an approved proposal remains executable after it is proposed
/// (7 days). An expired proposal cannot be executed and must be re-proposed.
pub const PROPOSAL_VALIDITY: u64 = 7 * 24 * 60 * 60;

// --- Storage Keys ---

#[derive(Clone)]
#[contracttype]
pub enum DataKey {
    // Token metadata
    Decimal,
    Name,
    Symbol,
    TotalSupply,

    // Balances and allowances
    Balance(Address),
    Allowance(AllowanceDataKey),

    // Multi-sig administration
    Admins,
    Threshold,

    // Proposals (only one of each type active at a time)
    UpgradeProposal,
    AdminProposal,
    ThresholdProposal,
    UnpauseProposal,

    // Contract state
    Paused,
    Version,

    // User mint
    SignerKey,
    Nonce(Address),
    NetworkId,

    // Payment token allowlist
    PaymentTokens,
    PaymentTokenProposal,

    // Freeze / Seizure
    Frozen(Address),
    FreezeProposal,
    SeizureProposal,

    // Governance policy and execution bookkeeping
    /// Committee generation. Bumped whenever the administrator set or the
    /// threshold changes, so open proposals and approvals from an earlier
    /// committee can never execute.
    GovernanceEpoch,
    /// Delay before an upgrade or signer rotation becomes executable.
    GovernanceTimelock,
    /// WASM hash recorded by the most recent successful upgrade, carried in
    /// governance events as the code identity that performed the change.
    LastExecutedWasmHash,
    /// Signer rotation proposal. New variants MUST be appended: the enum is
    /// XDR-encoded, so inserting one in the middle would renumber every
    /// existing storage key and orphan balances, nonces and configuration.
    SignerRotationProposal,
    /// M-of-N recovery proposal (burn or sweep). Appended for the same reason.
    RecoveryProposal,
    /// Set while a recovery action is executing, so a nested execution is
    /// refused instead of moving the same residue twice.
    RecoveryLock,
    /// Address of the Compliant-ID registry consulted on every transfer and
    /// mint (security-hardening 14.4). Appended: see the note above.
    ComplianceRegistry,
    /// M-of-N proposal that replaces the registry address (14.5).
    ComplianceRegistryProposal,
}

// --- Allowance Types ---

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct AllowanceDataKey {
    pub from: Address,
    pub spender: Address,
}

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct AllowanceValue {
    pub amount: i128,
    pub expiration_ledger: u32,
}

// --- Proposal Types ---
//
// Every proposal snapshots the committee generation and the threshold in force
// when it was opened. `require_committee_current` re-checks both at approval
// and at execution, so a change to the administrator set or the threshold
// invalidates every open proposal without scanning them.

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct UpgradeProposal {
    pub wasm_hash: soroban_sdk::BytesN<32>,
    pub proposer: Address,
    pub approvals: soroban_sdk::Vec<Address>,
    /// When the proposal becomes executable.
    pub execute_after: u64,
    /// When the proposal stops being executable.
    pub expires_at: u64,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
}

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub enum AdminAction {
    Add,
    Remove,
}

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct AdminProposal {
    pub action: AdminAction,
    pub target: Address,
    pub proposer: Address,
    pub approvals: soroban_sdk::Vec<Address>,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
}

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct ThresholdProposal {
    pub new_threshold: u32,
    pub proposer: Address,
    pub approvals: soroban_sdk::Vec<Address>,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
}

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct UnpauseProposal {
    pub proposer: Address,
    pub approvals: soroban_sdk::Vec<Address>,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
}

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct SignerRotationProposal {
    pub new_signer: BytesN<32>,
    pub proposer: Address,
    pub approvals: soroban_sdk::Vec<Address>,
    pub execute_after: u64,
    pub expires_at: u64,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
}

// --- Recovery Types ---
//
// Recovery is the only value-moving path that stays available while the token
// is paused, and the only way to burn during a pause (decision 30). It is
// deliberately slower than the emergency pause: it needs M-of-N approval, a
// timelocked review window and an explicit execution call.

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub enum RecoveryKind {
    /// Burn `amount` from `target`'s balance.
    Burn,
    /// Move `amount` of this token held by the contract itself to `target`,
    /// for residue accidentally transferred to the token address.
    Sweep,
}

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct RecoveryProposal {
    pub kind: RecoveryKind,
    /// Burn source for `Burn`, destination for `Sweep`.
    pub target: Address,
    pub amount: i128,
    pub proposer: Address,
    pub approvals: soroban_sdk::Vec<Address>,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
    /// When the proposal becomes executable (proposal time + the governance
    /// timelock). Appended, so an older stored proposal cannot decode: cancel
    /// any open proposal before upgrading a live contract.
    pub execute_after: u64,
    /// When the proposal stops being executable (proposal time +
    /// [`PROPOSAL_VALIDITY`]). An expired proposal authorizes nothing and a new
    /// one may replace it.
    pub expires_at: u64,
}

// --- Freeze / Seizure Types ---

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub enum FreezeAction {
    Freeze,
    Unfreeze,
}

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct FreezeProposal {
    pub action: FreezeAction,
    pub target: Address,
    pub proposer: Address,
    pub approvals: soroban_sdk::Vec<Address>,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
}

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct SeizureProposal {
    pub target: Address,
    pub destination: Address,
    pub amount: i128,
    pub proposer: Address,
    pub approvals: soroban_sdk::Vec<Address>,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
}

// --- Compliance Registry Types ---

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct ComplianceRegistryProposal {
    pub new_registry: Address,
    pub proposer: Address,
    pub approvals: soroban_sdk::Vec<Address>,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
    /// When the change becomes executable (proposal time + the governance
    /// timelock). Appended: cancel any open proposal before upgrading a live
    /// contract, exactly as for the other proposal structs.
    pub execute_after: u64,
    /// When the change stops being executable (proposal time +
    /// [`PROPOSAL_VALIDITY`]).
    pub expires_at: u64,
}

// --- Payment Token Allowlist Types ---

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub enum PaymentTokenAction {
    Add,
    Remove,
}

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct PaymentTokenProposal {
    pub action: PaymentTokenAction,
    pub token: Address,
    pub proposer: Address,
    pub approvals: soroban_sdk::Vec<Address>,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
}
