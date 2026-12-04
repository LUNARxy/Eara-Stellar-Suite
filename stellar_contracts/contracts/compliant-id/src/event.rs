use soroban_sdk::{contractevent, Address, BytesN, Env, String, Symbol, Vec};

use crate::storage_types::ComplianceStatus;

// --- Compliance Events ---

#[contractevent]
pub struct ComplianceUpdated {
    #[topic]
    pub user: Address,
    #[topic]
    pub issuer: Address,
    pub status: ComplianceStatus,
    pub level: u32,
    /// Subject epoch stamped into the certificate.
    pub epoch: u32,
}

// --- Trusted Issuer Events ---

#[contractevent(data_format = "single-value")]
pub struct TrustedIssuerAdded {
    #[topic]
    pub issuer: Address,
}

#[contractevent(data_format = "single-value")]
pub struct TrustedIssuerRemoved {
    #[topic]
    pub issuer: Address,
}

// --- Trusted Issuer Governance Events ---

#[contractevent]
pub struct IssuerProposalCreated {
    #[topic]
    pub proposer: Address,
    #[topic]
    pub issuer: Address,
    pub action: String,
    /// When the change becomes executable.
    pub execute_after: u64,
    /// When the proposal stops being executable.
    pub expires_at: u64,
    /// Administrator threshold in force when the proposal was opened.
    pub threshold_snapshot: u32,
    /// Committee generation in force when the proposal was opened.
    pub committee_epoch: u32,
}

#[contractevent]
pub struct IssuerProposalSuperseded {
    pub previous_proposer: Address,
    pub previous_proposal_hash: BytesN<32>,
}

#[contractevent(data_format = "single-value")]
pub struct IssuerProposalApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent]
pub struct IssuerChangeExecuted {
    pub issuer: Address,
    pub action: String,
    pub approvals: Vec<Address>,
}

#[contractevent(data_format = "single-value")]
pub struct IssuerProposalCancelled {
    pub cancelled_by: Address,
}

// --- Country Restriction Events ---

#[contractevent(data_format = "single-value")]
pub struct CountryRestricted {
    #[topic]
    pub country_code: Symbol,
}

#[contractevent(data_format = "single-value")]
pub struct CountryUnrestricted {
    #[topic]
    pub country_code: Symbol,
}

// --- Administrator Governance Events ---

#[contractevent]
pub struct AdminProposalCreated {
    #[topic]
    pub proposer: Address,
    #[topic]
    pub target: Address,
    pub action: String,
}

#[contractevent(data_format = "single-value")]
pub struct AdminProposalApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent]
pub struct AdminAdded {
    pub new_admin: Address,
    pub approvals: Vec<Address>,
}

#[contractevent]
pub struct AdminRemoved {
    pub removed_admin: Address,
    pub approvals: Vec<Address>,
}

#[contractevent(data_format = "single-value")]
pub struct AdminProposalCancelled {
    pub cancelled_by: Address,
}

// --- Rotation Events ---

#[contractevent]
pub struct RotationProposed {
    #[topic]
    pub proposer: Address,
    #[topic]
    pub old_admin: Address,
    pub new_admin: Address,
}

#[contractevent(data_format = "single-value")]
pub struct RotationApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent]
pub struct AdminRotated {
    pub old_admin: Address,
    pub new_admin: Address,
    pub approvals: Vec<Address>,
}

#[contractevent(data_format = "single-value")]
pub struct RotationCancelled {
    pub cancelled_by: Address,
}

// --- Pause Events ---

#[contractevent(data_format = "single-value")]
pub struct PauseProposed {
    #[topic]
    pub proposer: Address,
}

#[contractevent(data_format = "single-value")]
pub struct UnpauseProposed {
    #[topic]
    pub proposer: Address,
}

#[contractevent(data_format = "single-value")]
pub struct PauseProposalApproved {
    #[topic]
    pub approver: Address,
    pub approval_count: u32,
}

#[contractevent(data_format = "single-value")]
pub struct PauseProposalCancelled {
    pub cancelled_by: Address,
}

#[contractevent]
pub struct Paused {
    pub approvals: Vec<Address>,
}

#[contractevent]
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

// --- Helper publish functions ---

pub fn compliance_updated(
    e: &Env,
    user: &Address,
    issuer: &Address,
    status: ComplianceStatus,
    level: u32,
    epoch: u32,
) {
    ComplianceUpdated {
        user: user.clone(),
        issuer: issuer.clone(),
        status,
        level,
        epoch,
    }
    .publish(e);
}

pub fn trusted_issuer_added(e: &Env, issuer: &Address) {
    TrustedIssuerAdded {
        issuer: issuer.clone(),
    }
    .publish(e);
}

pub fn trusted_issuer_removed(e: &Env, issuer: &Address) {
    TrustedIssuerRemoved {
        issuer: issuer.clone(),
    }
    .publish(e);
}

#[allow(clippy::too_many_arguments)]
pub fn issuer_proposal_created(
    e: &Env,
    proposer: &Address,
    issuer: &Address,
    action: &str,
    execute_after: u64,
    expires_at: u64,
    threshold_snapshot: u32,
    committee_epoch: u32,
) {
    IssuerProposalCreated {
        proposer: proposer.clone(),
        issuer: issuer.clone(),
        action: action_label(e, action),
        execute_after,
        expires_at,
        threshold_snapshot,
        committee_epoch,
    }
    .publish(e);
}

pub fn issuer_proposal_superseded(
    e: &Env,
    previous_proposer: &Address,
    previous_proposal_hash: &BytesN<32>,
) {
    IssuerProposalSuperseded {
        previous_proposer: previous_proposer.clone(),
        previous_proposal_hash: previous_proposal_hash.clone(),
    }
    .publish(e);
}

pub fn issuer_proposal_approved(e: &Env, approver: &Address, approval_count: u32) {
    IssuerProposalApproved {
        approver: approver.clone(),
        approval_count,
    }
    .publish(e);
}

pub fn issuer_change_executed(e: &Env, issuer: &Address, action: &str, approvals: &Vec<Address>) {
    IssuerChangeExecuted {
        issuer: issuer.clone(),
        action: action_label(e, action),
        approvals: approvals.clone(),
    }
    .publish(e);
}

pub fn issuer_proposal_cancelled(e: &Env, cancelled_by: &Address) {
    IssuerProposalCancelled {
        cancelled_by: cancelled_by.clone(),
    }
    .publish(e);
}

pub fn country_restricted(e: &Env, country_code: &Symbol) {
    CountryRestricted {
        country_code: country_code.clone(),
    }
    .publish(e);
}

pub fn country_unrestricted(e: &Env, country_code: &Symbol) {
    CountryUnrestricted {
        country_code: country_code.clone(),
    }
    .publish(e);
}

fn action_label(e: &Env, action: &str) -> String {
    String::from_str(e, action)
}

pub fn admin_proposal_created(e: &Env, proposer: &Address, target: &Address, action: &str) {
    AdminProposalCreated {
        proposer: proposer.clone(),
        target: target.clone(),
        action: action_label(e, action),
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

pub fn admin_removed(e: &Env, removed_admin: &Address, approvals: &Vec<Address>) {
    AdminRemoved {
        removed_admin: removed_admin.clone(),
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

pub fn rotation_proposed(e: &Env, proposer: &Address, old_admin: &Address, new_admin: &Address) {
    RotationProposed {
        proposer: proposer.clone(),
        old_admin: old_admin.clone(),
        new_admin: new_admin.clone(),
    }
    .publish(e);
}

pub fn rotation_approved(e: &Env, approver: &Address, approval_count: u32) {
    RotationApproved {
        approver: approver.clone(),
        approval_count,
    }
    .publish(e);
}

pub fn admin_rotated(e: &Env, old_admin: &Address, new_admin: &Address, approvals: &Vec<Address>) {
    AdminRotated {
        old_admin: old_admin.clone(),
        new_admin: new_admin.clone(),
        approvals: approvals.clone(),
    }
    .publish(e);
}

pub fn rotation_cancelled(e: &Env, cancelled_by: &Address) {
    RotationCancelled {
        cancelled_by: cancelled_by.clone(),
    }
    .publish(e);
}

pub fn pause_proposed(e: &Env, proposer: &Address) {
    PauseProposed {
        proposer: proposer.clone(),
    }
    .publish(e);
}

pub fn unpause_proposed(e: &Env, proposer: &Address) {
    UnpauseProposed {
        proposer: proposer.clone(),
    }
    .publish(e);
}

pub fn pause_proposal_approved(e: &Env, approver: &Address, approval_count: u32) {
    PauseProposalApproved {
        approver: approver.clone(),
        approval_count,
    }
    .publish(e);
}

pub fn pause_proposal_cancelled(e: &Env, cancelled_by: &Address) {
    PauseProposalCancelled {
        cancelled_by: cancelled_by.clone(),
    }
    .publish(e);
}

pub fn paused(e: &Env, approvals: &Vec<Address>) {
    Paused {
        approvals: approvals.clone(),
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
