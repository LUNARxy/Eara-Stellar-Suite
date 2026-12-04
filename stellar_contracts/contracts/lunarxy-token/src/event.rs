use soroban_sdk::{contractevent, Address, BytesN, Env, Vec};

// --- Token Events ---

#[contractevent(data_format = "single-value")]
pub struct Burn {
    #[topic]
    pub from: Address,
    pub amount: i128,
}

#[contractevent(data_format = "single-value")]
pub struct Transfer {
    #[topic]
    pub from: Address,
    #[topic]
    pub to: Address,
    pub amount: i128,
}

#[contractevent]
pub struct Approve {
    #[topic]
    pub from: Address,
    #[topic]
    pub spender: Address,
    pub amount: i128,
    pub expiration_ledger: u32,
}

// --- Pause Events ---

#[contractevent(data_format = "single-value")]
pub struct Paused {
    pub admin: Address,
}

#[contractevent(data_format = "single-value")]
pub struct Unpaused {
    pub approvals: Vec<Address>,
}

// --- Upgrade Events ---

#[contractevent(data_format = "single-value")]
pub struct UpgradeProposed {
    #[topic]
    pub proposer: Address,
    pub wasm_hash: BytesN<32>,
}

#[contractevent(data_format = "single-value")]
pub struct UpgradeApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent]
pub struct UpgradeExecuted {
    pub wasm_hash: BytesN<32>,
    pub approvals: Vec<Address>,
}

#[contractevent(data_format = "single-value")]
pub struct UpgradeCancelled {
    pub cancelled_by: Address,
}

// --- Signer Rotation Events ---

#[contractevent(data_format = "single-value")]
pub struct SignerRotationProposed {
    #[topic]
    pub proposer: Address,
    pub new_signer: BytesN<32>,
}

#[contractevent(data_format = "single-value")]
pub struct SignerRotationApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent]
pub struct SignerKeyRotated {
    pub old_signer: Option<BytesN<32>>,
    #[topic]
    pub new_signer: BytesN<32>,
    pub proposal_id: BytesN<32>,
    pub approvals: Vec<Address>,
    pub effective_at: u64,
    /// WASM hash of the last upgrade that executed on this contract, i.e. the
    /// code identity under which the rotation was authorized. `None` before
    /// the first upgrade.
    pub wasm_hash: Option<BytesN<32>>,
}

#[contractevent(data_format = "single-value")]
pub struct SignerRotationCancelled {
    pub cancelled_by: Address,
}

// --- Admin Proposal Events ---

#[contractevent]
pub struct AdminProposalCreated {
    #[topic]
    pub proposer: Address,
    #[topic]
    pub target: Address,
    pub action: soroban_sdk::String,
}

#[contractevent(data_format = "single-value")]
pub struct AdminProposalApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent(data_format = "single-value")]
pub struct AdminAdded {
    #[topic]
    pub new_admin: Address,
    pub approvals: Vec<Address>,
}

#[contractevent(data_format = "single-value")]
pub struct AdminRemoved {
    #[topic]
    pub removed: Address,
    pub approvals: Vec<Address>,
}

#[contractevent(data_format = "single-value")]
pub struct AdminProposalCancelled {
    pub cancelled_by: Address,
}

// --- Threshold Events ---

#[contractevent(data_format = "single-value")]
pub struct ThresholdProposalCreated {
    #[topic]
    pub proposer: Address,
    pub new_threshold: u32,
}

#[contractevent(data_format = "single-value")]
pub struct ThresholdProposalApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent]
pub struct ThresholdChanged {
    pub old_threshold: u32,
    pub new_threshold: u32,
}

#[contractevent(data_format = "single-value")]
pub struct ThresholdProposalCancelled {
    pub cancelled_by: Address,
}

// --- Unpause Proposal Events ---

#[contractevent(data_format = "single-value")]
pub struct UnpauseProposed {
    #[topic]
    pub proposer: Address,
}

#[contractevent(data_format = "single-value")]
pub struct UnpauseApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent(data_format = "single-value")]
pub struct UnpauseProposalCancelled {
    pub cancelled_by: Address,
}

// --- User Mint Event ---

#[contractevent]
pub struct UserMint {
    #[topic]
    pub caller: Address,
    pub amount: i128,
    pub total_payment: i128,
    pub quote_id: BytesN<16>,
    pub nonce: u64,
}

#[contractevent]
pub struct UserMintWithToken {
    #[topic]
    pub caller: Address,
    pub amount: i128,
    pub total_payment: i128,
    pub payment_token: Address,
    pub treasury: Address,
    pub quote_id: BytesN<16>,
    pub nonce: u64,
}

// --- Payment Token Allowlist Events ---

#[contractevent]
pub struct PaymentTokenProposalCreated {
    #[topic]
    pub proposer: Address,
    #[topic]
    pub token: Address,
    pub action: soroban_sdk::String,
}

#[contractevent(data_format = "single-value")]
pub struct PaymentTokenProposalApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent(data_format = "single-value")]
pub struct PaymentTokenProposalCancelled {
    pub cancelled_by: Address,
}

#[contractevent(data_format = "single-value")]
pub struct PaymentTokenAllowed {
    #[topic]
    pub token: Address,
    pub approvals: Vec<Address>,
}

#[contractevent(data_format = "single-value")]
pub struct PaymentTokenRemoved {
    #[topic]
    pub token: Address,
    pub approvals: Vec<Address>,
}

// --- Compliance Registry Events ---

#[contractevent]
pub struct ComplianceProposalCreated {
    #[topic]
    pub proposer: Address,
    #[topic]
    pub new_registry: Address,
    /// When the change becomes executable.
    pub execute_after: u64,
    /// When the proposal stops being executable.
    pub expires_at: u64,
}

#[contractevent(data_format = "single-value")]
pub struct ComplianceProposalApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent(data_format = "single-value")]
pub struct ComplianceProposalCancelled {
    pub cancelled_by: Address,
}

/// Emitted when an expired `ComplianceRegistryProposal` is replaced by a new
/// one. The expired proposal authorized nothing, but it is kept in the audit
/// trail: its proposer and reviewed digest would otherwise vanish with the
/// overwrite.
#[contractevent]
pub struct ComplianceProposalSuperseded {
    pub previous_proposer: Address,
    pub previous_proposal_hash: BytesN<32>,
}

/// Emitted when an M-of-N proposal changes the registry the token consults.
/// The old address is `None` for the first configuration, so an auditor can
/// tell a first wiring from a replacement.
#[contractevent]
pub struct ComplianceRegistryChanged {
    pub old_registry: Option<Address>,
    #[topic]
    pub new_registry: Address,
    pub approvals: Vec<Address>,
}

// --- Freeze Events ---

#[contractevent]
pub struct FreezeProposalCreated {
    #[topic]
    pub proposer: Address,
    #[topic]
    pub target: Address,
    pub action: soroban_sdk::String,
}

#[contractevent(data_format = "single-value")]
pub struct FreezeProposalApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent(data_format = "single-value")]
pub struct AccountFrozen {
    #[topic]
    pub target: Address,
    pub approvals: Vec<Address>,
}

#[contractevent(data_format = "single-value")]
pub struct AccountUnfrozen {
    #[topic]
    pub target: Address,
    pub approvals: Vec<Address>,
}

#[contractevent(data_format = "single-value")]
pub struct FreezeProposalCancelled {
    pub cancelled_by: Address,
}

// --- Recovery Events ---

#[contractevent]
pub struct RecoveryProposalCreated {
    #[topic]
    pub proposer: Address,
    #[topic]
    pub target: Address,
    pub kind: soroban_sdk::String,
    pub amount: i128,
    /// When the action becomes executable.
    pub execute_after: u64,
    /// When the proposal stops being executable.
    pub expires_at: u64,
}

#[contractevent(data_format = "single-value")]
pub struct RecoveryProposalApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent]
pub struct RecoveryExecuted {
    #[topic]
    pub target: Address,
    pub kind: soroban_sdk::String,
    pub amount: i128,
    pub approvals: Vec<Address>,
}

#[contractevent(data_format = "single-value")]
pub struct RecoveryProposalCancelled {
    pub cancelled_by: Address,
}

/// Emitted when an expired `RecoveryProposal` is replaced by a new one. The
/// expired proposal authorized nothing, but its proposer and reviewed digest
/// stay in the audit trail instead of disappearing with the overwrite.
#[contractevent]
pub struct RecoveryProposalSuperseded {
    pub previous_proposer: Address,
    pub previous_proposal_hash: BytesN<32>,
}

// --- Seizure Events ---
#[contractevent]
pub struct SeizureProposalCreated {
    #[topic]
    pub proposer: Address,
    #[topic]
    pub target: Address,
    pub destination: Address,
    pub amount: i128,
}

#[contractevent(data_format = "single-value")]
pub struct SeizureProposalApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent]
pub struct SeizureExecuted {
    #[topic]
    pub target: Address,
    #[topic]
    pub destination: Address,
    pub amount: i128,
    pub approvals: Vec<Address>,
}

#[contractevent(data_format = "single-value")]
pub struct SeizureProposalCancelled {
    pub cancelled_by: Address,
}

// --- Helper publish functions ---

pub fn burn(e: &Env, from: &Address, amount: i128) {
    Burn {
        from: from.clone(),
        amount,
    }
    .publish(e);
}

pub fn transfer(e: &Env, from: &Address, to: &Address, amount: i128) {
    Transfer {
        from: from.clone(),
        to: to.clone(),
        amount,
    }
    .publish(e);
}

pub fn approve(e: &Env, from: &Address, spender: &Address, amount: i128, expiration_ledger: u32) {
    Approve {
        from: from.clone(),
        spender: spender.clone(),
        amount,
        expiration_ledger,
    }
    .publish(e);
}

pub fn paused(e: &Env, admin: &Address) {
    Paused {
        admin: admin.clone(),
    }
    .publish(e);
}

pub fn unpaused(e: &Env, approvals: &Vec<Address>) {
    Unpaused {
        approvals: approvals.clone(),
    }
    .publish(e);
}

pub fn upgrade_proposed(e: &Env, proposer: &Address, wasm_hash: &BytesN<32>) {
    UpgradeProposed {
        proposer: proposer.clone(),
        wasm_hash: wasm_hash.clone(),
    }
    .publish(e);
}

pub fn upgrade_approved(e: &Env, approver: &Address, approval_count: u32) {
    UpgradeApproved {
        approver: approver.clone(),
        approval_count,
    }
    .publish(e);
}

pub fn upgrade_executed(e: &Env, wasm_hash: &BytesN<32>, approvals: &Vec<Address>) {
    UpgradeExecuted {
        wasm_hash: wasm_hash.clone(),
        approvals: approvals.clone(),
    }
    .publish(e);
}

pub fn upgrade_cancelled(e: &Env, cancelled_by: &Address) {
    UpgradeCancelled {
        cancelled_by: cancelled_by.clone(),
    }
    .publish(e);
}

pub fn signer_rotation_proposed(e: &Env, proposer: &Address, new_signer: &BytesN<32>) {
    SignerRotationProposed {
        proposer: proposer.clone(),
        new_signer: new_signer.clone(),
    }
    .publish(e);
}

pub fn signer_rotation_approved(e: &Env, approver: &Address, approval_count: u32) {
    SignerRotationApproved {
        approver: approver.clone(),
        approval_count,
    }
    .publish(e);
}

#[allow(clippy::too_many_arguments)]
pub fn signer_key_rotated(
    e: &Env,
    old_signer: &Option<BytesN<32>>,
    new_signer: &BytesN<32>,
    proposal_id: &BytesN<32>,
    approvals: &Vec<Address>,
    effective_at: u64,
    wasm_hash: &Option<BytesN<32>>,
) {
    SignerKeyRotated {
        old_signer: old_signer.clone(),
        new_signer: new_signer.clone(),
        proposal_id: proposal_id.clone(),
        approvals: approvals.clone(),
        effective_at,
        wasm_hash: wasm_hash.clone(),
    }
    .publish(e);
}

pub fn signer_rotation_cancelled(e: &Env, cancelled_by: &Address) {
    SignerRotationCancelled {
        cancelled_by: cancelled_by.clone(),
    }
    .publish(e);
}

pub fn admin_proposal_created(e: &Env, proposer: &Address, target: &Address, action: &str) {
    AdminProposalCreated {
        proposer: proposer.clone(),
        target: target.clone(),
        action: soroban_sdk::String::from_str(e, action),
    }
    .publish(e);
}

pub fn admin_proposal_approved(e: &Env, approver: &Address, approval_count: u32) {
    AdminProposalApproved {
        approver: approver.clone(),
        approval_count,
    }
    .publish(e);
}

pub fn admin_added(e: &Env, new_admin: &Address, approvals: &Vec<Address>) {
    AdminAdded {
        new_admin: new_admin.clone(),
        approvals: approvals.clone(),
    }
    .publish(e);
}

pub fn admin_removed(e: &Env, removed: &Address, approvals: &Vec<Address>) {
    AdminRemoved {
        removed: removed.clone(),
        approvals: approvals.clone(),
    }
    .publish(e);
}

pub fn admin_proposal_cancelled(e: &Env, cancelled_by: &Address) {
    AdminProposalCancelled {
        cancelled_by: cancelled_by.clone(),
    }
    .publish(e);
}

pub fn threshold_proposal_created(e: &Env, proposer: &Address, new_threshold: u32) {
    ThresholdProposalCreated {
        proposer: proposer.clone(),
        new_threshold,
    }
    .publish(e);
}

pub fn threshold_proposal_approved(e: &Env, approver: &Address, approval_count: u32) {
    ThresholdProposalApproved {
        approver: approver.clone(),
        approval_count,
    }
    .publish(e);
}

pub fn threshold_changed(e: &Env, old_threshold: u32, new_threshold: u32) {
    ThresholdChanged {
        old_threshold,
        new_threshold,
    }
    .publish(e);
}

pub fn threshold_proposal_cancelled(e: &Env, cancelled_by: &Address) {
    ThresholdProposalCancelled {
        cancelled_by: cancelled_by.clone(),
    }
    .publish(e);
}

pub fn unpause_proposed(e: &Env, proposer: &Address) {
    UnpauseProposed {
        proposer: proposer.clone(),
    }
    .publish(e);
}

pub fn unpause_approved(e: &Env, approver: &Address, approval_count: u32) {
    UnpauseApproved {
        approver: approver.clone(),
        approval_count,
    }
    .publish(e);
}

pub fn unpause_proposal_cancelled(e: &Env, cancelled_by: &Address) {
    UnpauseProposalCancelled {
        cancelled_by: cancelled_by.clone(),
    }
    .publish(e);
}

pub fn user_mint(
    e: &Env,
    caller: &Address,
    amount: i128,
    total_payment: i128,
    quote_id: &BytesN<16>,
    nonce: u64,
) {
    UserMint {
        caller: caller.clone(),
        amount,
        total_payment,
        quote_id: quote_id.clone(),
        nonce,
    }
    .publish(e);
}

#[allow(clippy::too_many_arguments)]
pub fn user_mint_with_token(
    e: &Env,
    caller: &Address,
    amount: i128,
    total_payment: i128,
    payment_token: &Address,
    treasury: &Address,
    quote_id: &BytesN<16>,
    nonce: u64,
) {
    UserMintWithToken {
        caller: caller.clone(),
        amount,
        total_payment,
        payment_token: payment_token.clone(),
        treasury: treasury.clone(),
        quote_id: quote_id.clone(),
        nonce,
    }
    .publish(e);
}

// --- Payment token allowlist event helpers ---

pub fn payment_token_proposal_created(e: &Env, proposer: &Address, token: &Address, action: &str) {
    PaymentTokenProposalCreated {
        proposer: proposer.clone(),
        token: token.clone(),
        action: soroban_sdk::String::from_str(e, action),
    }
    .publish(e);
}

pub fn payment_token_proposal_approved(e: &Env, approver: &Address, approval_count: u32) {
    PaymentTokenProposalApproved {
        approver: approver.clone(),
        approval_count,
    }
    .publish(e);
}

pub fn payment_token_proposal_cancelled(e: &Env, cancelled_by: &Address) {
    PaymentTokenProposalCancelled {
        cancelled_by: cancelled_by.clone(),
    }
    .publish(e);
}

pub fn payment_token_allowed(e: &Env, token: &Address, approvals: &Vec<Address>) {
    PaymentTokenAllowed {
        token: token.clone(),
        approvals: approvals.clone(),
    }
    .publish(e);
}

pub fn payment_token_removed(e: &Env, token: &Address, approvals: &Vec<Address>) {
    PaymentTokenRemoved {
        token: token.clone(),
        approvals: approvals.clone(),
    }
    .publish(e);
}

// --- Compliance registry event helpers ---

pub fn compliance_registry_proposal_created(
    e: &Env,
    proposer: &Address,
    new_registry: &Address,
    execute_after: u64,
    expires_at: u64,
) {
    ComplianceProposalCreated {
        proposer: proposer.clone(),
        new_registry: new_registry.clone(),
        execute_after,
        expires_at,
    }
    .publish(e);
}

pub fn compliance_registry_proposal_approved(e: &Env, approver: &Address, approval_count: u32) {
    ComplianceProposalApproved {
        approver: approver.clone(),
        approval_count,
    }
    .publish(e);
}

pub fn compliance_registry_proposal_cancelled(e: &Env, cancelled_by: &Address) {
    ComplianceProposalCancelled {
        cancelled_by: cancelled_by.clone(),
    }
    .publish(e);
}

pub fn compliance_registry_proposal_superseded(
    e: &Env,
    previous_proposer: &Address,
    previous_proposal_hash: &BytesN<32>,
) {
    ComplianceProposalSuperseded {
        previous_proposer: previous_proposer.clone(),
        previous_proposal_hash: previous_proposal_hash.clone(),
    }
    .publish(e);
}

pub fn compliance_registry_changed(
    e: &Env,
    old_registry: &Option<Address>,
    new_registry: &Address,
    approvals: &Vec<Address>,
) {
    ComplianceRegistryChanged {
        old_registry: old_registry.clone(),
        new_registry: new_registry.clone(),
        approvals: approvals.clone(),
    }
    .publish(e);
}

// --- Freeze event helpers ---
pub fn freeze_proposal_created(e: &Env, proposer: &Address, target: &Address, action: &str) {
    FreezeProposalCreated {
        proposer: proposer.clone(),
        target: target.clone(),
        action: soroban_sdk::String::from_str(e, action),
    }
    .publish(e);
}

pub fn freeze_proposal_approved(e: &Env, approver: &Address, approval_count: u32) {
    FreezeProposalApproved {
        approver: approver.clone(),
        approval_count,
    }
    .publish(e);
}

pub fn account_frozen(e: &Env, target: &Address, approvals: &Vec<Address>) {
    AccountFrozen {
        target: target.clone(),
        approvals: approvals.clone(),
    }
    .publish(e);
}

pub fn account_unfrozen(e: &Env, target: &Address, approvals: &Vec<Address>) {
    AccountUnfrozen {
        target: target.clone(),
        approvals: approvals.clone(),
    }
    .publish(e);
}

pub fn freeze_proposal_cancelled(e: &Env, cancelled_by: &Address) {
    FreezeProposalCancelled {
        cancelled_by: cancelled_by.clone(),
    }
    .publish(e);
}

// --- Recovery event helpers ---

pub fn recovery_proposal_created(
    e: &Env,
    proposer: &Address,
    target: &Address,
    kind: &str,
    amount: i128,
    execute_after: u64,
    expires_at: u64,
) {
    RecoveryProposalCreated {
        proposer: proposer.clone(),
        target: target.clone(),
        kind: soroban_sdk::String::from_str(e, kind),
        amount,
        execute_after,
        expires_at,
    }
    .publish(e);
}

pub fn recovery_proposal_approved(e: &Env, approver: &Address, approval_count: u32) {
    RecoveryProposalApproved {
        approver: approver.clone(),
        approval_count,
    }
    .publish(e);
}

pub fn recovery_executed(
    e: &Env,
    target: &Address,
    kind: &str,
    amount: i128,
    approvals: &Vec<Address>,
) {
    RecoveryExecuted {
        target: target.clone(),
        kind: soroban_sdk::String::from_str(e, kind),
        amount,
        approvals: approvals.clone(),
    }
    .publish(e);
}

pub fn recovery_proposal_cancelled(e: &Env, cancelled_by: &Address) {
    RecoveryProposalCancelled {
        cancelled_by: cancelled_by.clone(),
    }
    .publish(e);
}

pub fn recovery_proposal_superseded(
    e: &Env,
    previous_proposer: &Address,
    previous_proposal_hash: &BytesN<32>,
) {
    RecoveryProposalSuperseded {
        previous_proposer: previous_proposer.clone(),
        previous_proposal_hash: previous_proposal_hash.clone(),
    }
    .publish(e);
}

// --- Seizure event helpers ---
pub fn seizure_proposal_created(
    e: &Env,
    proposer: &Address,
    target: &Address,
    destination: &Address,
    amount: i128,
) {
    SeizureProposalCreated {
        proposer: proposer.clone(),
        target: target.clone(),
        destination: destination.clone(),
        amount,
    }
    .publish(e);
}

pub fn seizure_proposal_approved(e: &Env, approver: &Address, approval_count: u32) {
    SeizureProposalApproved {
        approver: approver.clone(),
        approval_count,
    }
    .publish(e);
}

pub fn seizure_executed(
    e: &Env,
    target: &Address,
    destination: &Address,
    amount: i128,
    approvals: &Vec<Address>,
) {
    SeizureExecuted {
        target: target.clone(),
        destination: destination.clone(),
        amount,
        approvals: approvals.clone(),
    }
    .publish(e);
}

pub fn seizure_proposal_cancelled(e: &Env, cancelled_by: &Address) {
    SeizureProposalCancelled {
        cancelled_by: cancelled_by.clone(),
    }
    .publish(e);
}
