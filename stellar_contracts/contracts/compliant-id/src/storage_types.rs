use soroban_sdk::{contracterror, contracttype, Address, BytesN, Symbol, Vec};

// --- TTL Constants ---

/// Threshold for instance storage TTL extension (approx 30 days).
pub const INSTANCE_LIFETIME_THRESHOLD: u32 = 518_400;
/// Bump amount for instance storage TTL (approx 60 days).
pub const INSTANCE_BUMP_AMOUNT: u32 = 1_036_800;

/// Threshold for compliance record (persistent) storage TTL extension.
pub const COMPLIANCE_LIFETIME_THRESHOLD: u32 = 518_400;
/// Bump amount for compliance record (persistent) storage TTL.
pub const COMPLIANCE_BUMP_AMOUNT: u32 = 1_036_800;

// --- Governance policy ---

/// Minimum and maximum size of the administrator set. The bounds are enforced
/// by the constructor, when an administrator change is proposed and again when
/// it executes, so the committee can never drift outside the reviewed range.
pub const MIN_ADMINS: u32 = 3;
pub const MAX_ADMINS: u32 = 5;

/// Default delay between an administrator/upgrade/rotation proposal reaching
/// its threshold and becoming executable (72 hours). Stored per contract so a
/// deployment can shorten it in development without redeploying code.
pub const DEFAULT_GOVERNANCE_TIMELOCK: u64 = 72 * 60 * 60;

/// How long a proposal remains executable after it is created (7 days). An
/// expired proposal must be re-proposed.
pub const PROPOSAL_VALIDITY: u64 = 7 * 24 * 60 * 60;

// --- Errors ---

#[contracterror]
#[derive(Copy, Clone, Debug, Eq, PartialEq)]
#[repr(u32)]
pub enum CompliantIdError {
    NotAdmin = 1,
    NotTrustedIssuer = 2,
    UserNotFound = 3,
    InvalidLevel = 4,
    InvalidExpiration = 5,
    RestrictedCountry = 6,
    AlreadyTrustedIssuer = 7,
    IssuerNotFound = 8,
    CountryAlreadyRestricted = 9,
    CountryNotRestricted = 10,
    /// A write or compliance read was attempted while the registry is paused.
    Paused = 11,
    /// A pause was proposed while the registry is already paused.
    AlreadyPaused = 12,
    /// An unpause was proposed while the registry is running.
    NotPaused = 13,
    AlreadyAdmin = 14,
    AdminNotFound = 15,
    InvalidThreshold = 16,
    /// The resulting administrator set would violate the 3..=5 bound or leave
    /// fewer administrators than the current threshold.
    InvalidAdminSet = 17,
    /// A proposal of the same family is already open.
    ProposalActive = 18,
    NoActiveProposal = 19,
    AlreadyApproved = 20,
    InsufficientApprovals = 21,
    TimelockNotElapsed = 22,
    ProposalExpired = 23,
    /// The administrator set, threshold or governance epoch changed after the
    /// proposal was opened.
    GovernanceChanged = 24,
    /// The digest the approver reviewed does not match the stored proposal.
    ProposalHashMismatch = 25,
    /// Only the proposer may cancel a proposal that is still valid.
    NotProposer = 26,
}

// --- Compliance Types ---

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub enum ComplianceStatus {
    Unverified,
    Verified,
    Suspended,
    Revoked,
}

/// A compliance certificate.
///
/// `issuer` is the authority that signed the attestation; a read requires it to
/// still be a trusted issuer. `epoch` is the subject epoch at write time; a
/// read requires it to equal the subject's current epoch, so revoking or
/// re-admitting a subject invalidates every earlier certificate in O(1)
/// without scanning other records.
#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct UserComplianceRecord {
    pub status: ComplianceStatus,
    pub level: u32,
    pub expires_at: u64,
    pub country_code: Symbol,
    pub issuer: Address,
    pub epoch: u32,
}

// --- Proposal Types ---

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub enum AdminAction {
    Add,
    Remove,
}

#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub enum PauseAction {
    Pause,
    Unpause,
}

/// Add or remove one trusted issuer. Both variants share one proposal slot.
#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub enum IssuerAction {
    Add,
    Remove,
}

/// Add or remove one administrator. Timelocked; explicit execution.
#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct AdminProposal {
    pub action: AdminAction,
    pub target: Address,
    pub proposer: Address,
    pub approvals: Vec<Address>,
    pub execute_after: u64,
    pub expires_at: u64,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
}

/// Replace one administrator address with another (key rotation / recovery for
/// a lost administrator). Timelocked; explicit execution.
#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct RotationProposal {
    pub old_admin: Address,
    pub new_admin: Address,
    pub proposer: Address,
    pub approvals: Vec<Address>,
    pub execute_after: u64,
    pub expires_at: u64,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
}

/// Pause or unpause the registry. Threshold-gated but deliberately not
/// timelocked, so an emergency deny cannot be delayed.
#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct PauseProposal {
    pub action: PauseAction,
    pub proposer: Address,
    pub approvals: Vec<Address>,
    pub expires_at: u64,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
}

/// Add or remove one trusted issuer. Timelocked; explicit execution.
///
/// This is the only path that may change the trusted set: the former
/// single-administrator `add_trusted_issuer` / `remove_trusted_issuer` entry
/// points no longer exist.
#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct IssuerProposal {
    pub action: IssuerAction,
    pub issuer: Address,
    pub proposer: Address,
    pub approvals: Vec<Address>,
    pub execute_after: u64,
    pub expires_at: u64,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
}

/// Replace the contract WASM. Timelocked and expiring.
#[derive(Clone, Debug, Eq, PartialEq)]
#[contracttype]
pub struct UpgradeProposal {
    pub wasm_hash: BytesN<32>,
    pub proposer: Address,
    pub approvals: Vec<Address>,
    pub execute_after: u64,
    pub expires_at: u64,
    pub threshold_snapshot: u32,
    pub committee_epoch: u32,
}

// --- Storage Keys ---
//
// Variants are append-only: the enum is XDR-encoded, so inserting a variant in
// the middle would renumber every later key and orphan existing state.

#[derive(Clone)]
#[contracttype]
pub enum DataKey {
    /// Legacy single-admin key. Kept so the enum numbering of the keys that
    /// follow is stable; current code reads `Admins` instead.
    Admin,
    TrustedIssuers,
    Compliance(Address),
    RestrictedCountries,
    Admins,
    Threshold,
    Paused,
    GovernanceEpoch,
    GovernanceTimelock,
    AdminProposal,
    RotationProposal,
    PauseProposal,
    UpgradeProposal,
    Version,
    /// Per-subject certificate epoch. Bumped on revoke and re-admit.
    SubjectEpoch(Address),
    /// WASM hash recorded by the most recent successful upgrade.
    LastExecutedWasmHash,
    /// Open add/remove trusted-issuer proposal.
    IssuerProposal,
}
