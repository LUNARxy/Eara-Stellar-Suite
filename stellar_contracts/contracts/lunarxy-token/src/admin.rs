use soroban_sdk::{Address, BytesN, Env, Vec};

use crate::event;
use crate::governance;
use crate::storage_types::{
    AdminAction, AdminProposal, DataKey, ThresholdProposal, UnpauseProposal,
    DEFAULT_GOVERNANCE_TIMELOCK, INSTANCE_BUMP_AMOUNT, INSTANCE_LIFETIME_THRESHOLD, MAX_ADMINS,
    MIN_ADMINS,
};

// ============================================================
// Admin list helpers
// ============================================================

pub fn read_admins(e: &Env) -> Vec<Address> {
    e.storage().instance().get(&DataKey::Admins).unwrap()
}

pub fn write_admins(e: &Env, admins: &Vec<Address>) {
    e.storage().instance().set(&DataKey::Admins, admins);
    extend_instance_ttl(e);
}

pub fn read_threshold(e: &Env) -> u32 {
    e.storage().instance().get(&DataKey::Threshold).unwrap()
}

pub fn write_threshold(e: &Env, threshold: u32) {
    e.storage().instance().set(&DataKey::Threshold, &threshold);
    extend_instance_ttl(e);
}

/// Reject an administrator set outside the supported bounds. Checked by the
/// constructor, when a change is proposed and again when it executes, so the
/// committee can never fall below a quorum that matters or grow past the size
/// the governance console can review (decision 45).
pub fn check_admin_set_bounds(len: u32) {
    if len < MIN_ADMINS {
        panic!("minimum 3 admins required");
    }
    if len > MAX_ADMINS {
        panic!("maximum 10 admins allowed");
    }
}

pub fn is_admin(e: &Env, addr: &Address) -> bool {
    let admins = read_admins(e);
    admins.contains(addr)
}

pub fn require_admin(e: &Env, addr: &Address) {
    if !is_admin(e, addr) {
        panic!("not an admin");
    }
}

pub fn extend_instance_ttl(e: &Env) {
    e.storage()
        .instance()
        .extend_ttl(INSTANCE_LIFETIME_THRESHOLD, INSTANCE_BUMP_AMOUNT);
}

fn has_approved(approvals: &Vec<Address>, addr: &Address) -> bool {
    approvals.contains(addr)
}

// ============================================================
// Governance epoch
//
// All proposals live in instance storage, so every governance write touches
// the same ledger entry and Soroban serializes conflicting transactions. On
// top of that, the epoch makes a committee change invalidate every proposal
// opened under the previous committee: proposals snapshot the epoch (and the
// threshold) when they are created, and both approval and execution refuse a
// proposal whose snapshot no longer matches.
// ============================================================

pub fn read_governance_epoch(e: &Env) -> u32 {
    e.storage()
        .instance()
        .get(&DataKey::GovernanceEpoch)
        .unwrap_or(1)
}

fn bump_governance_epoch(e: &Env) {
    let epoch = read_governance_epoch(e);
    e.storage()
        .instance()
        .set(&DataKey::GovernanceEpoch, &(epoch + 1));
}

pub fn read_governance_timelock(e: &Env) -> u64 {
    e.storage()
        .instance()
        .get(&DataKey::GovernanceTimelock)
        .unwrap_or(DEFAULT_GOVERNANCE_TIMELOCK)
}

pub fn read_last_executed_wasm_hash(e: &Env) -> Option<BytesN<32>> {
    e.storage().instance().get(&DataKey::LastExecutedWasmHash)
}

/// Refuse a proposal that belongs to a committee generation that no longer
/// exists. Called before an approval is recorded and again before execution.
pub fn require_committee_current(e: &Env, proposal_epoch: u32, threshold_snapshot: u32) {
    if read_governance_epoch(e) != proposal_epoch {
        panic!("governance committee changed");
    }
    if read_threshold(e) != threshold_snapshot {
        panic!("governance threshold changed");
    }
}

// ============================================================
// Admin Proposals (Add / Remove admin)
// ============================================================

pub fn propose_add_admin_with_target(e: &Env, proposer: &Address, new_admin: &Address) {
    proposer.require_auth();
    require_admin(e, proposer);
    extend_instance_ttl(e);

    if is_admin(e, new_admin) {
        panic!("address is already an admin");
    }

    // The resulting set is validated before the proposal exists, so an
    // impossible change never reaches the approval flow.
    check_admin_set_bounds(read_admins(e).len() + 1);

    if e.storage()
        .instance()
        .get::<DataKey, AdminProposal>(&DataKey::AdminProposal)
        .is_some()
    {
        panic!("an admin proposal is already active");
    }

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = AdminProposal {
        action: AdminAction::Add,
        target: new_admin.clone(),
        proposer: proposer.clone(),
        approvals,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::AdminProposal, &proposal);

    event::admin_proposal_created(e, proposer, new_admin, "add");

    maybe_execute_admin_proposal(e);
}

pub fn propose_remove_admin_with_target(e: &Env, proposer: &Address, admin_to_remove: &Address) {
    proposer.require_auth();
    require_admin(e, proposer);
    extend_instance_ttl(e);

    if !is_admin(e, admin_to_remove) {
        panic!("address is not an admin");
    }

    let admins = read_admins(e);
    let threshold = read_threshold(e);
    if admins.len() <= threshold {
        panic!("cannot remove admin: would go below threshold");
    }
    check_admin_set_bounds(admins.len() - 1);

    if e.storage()
        .instance()
        .get::<DataKey, AdminProposal>(&DataKey::AdminProposal)
        .is_some()
    {
        panic!("an admin proposal is already active");
    }

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = AdminProposal {
        action: AdminAction::Remove,
        target: admin_to_remove.clone(),
        proposer: proposer.clone(),
        approvals,
        threshold_snapshot: threshold,
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::AdminProposal, &proposal);

    event::admin_proposal_created(e, proposer, admin_to_remove, "remove");

    maybe_execute_admin_proposal(e);
}

pub fn approve_admin_proposal(e: &Env, approver: &Address, proposal_hash: &BytesN<32>) {
    approver.require_auth();
    require_admin(e, approver);
    extend_instance_ttl(e);

    let mut proposal: AdminProposal = e
        .storage()
        .instance()
        .get(&DataKey::AdminProposal)
        .expect("no active admin proposal");

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);
    governance::require_proposal_hash(
        proposal_hash,
        &governance::admin_proposal_hash(e, &proposal),
    );

    if has_approved(&proposal.approvals, approver) {
        panic!("already approved this proposal");
    }

    proposal.approvals.push_back(approver.clone());
    e.storage()
        .instance()
        .set(&DataKey::AdminProposal, &proposal);

    event::admin_proposal_approved(e, approver, proposal.approvals.len());

    maybe_execute_admin_proposal(e);
}

pub fn cancel_admin_proposal(e: &Env, caller: &Address) {
    caller.require_auth();
    require_admin(e, caller);
    extend_instance_ttl(e);

    let proposal: AdminProposal = e
        .storage()
        .instance()
        .get(&DataKey::AdminProposal)
        .expect("no active admin proposal");

    if proposal.proposer != *caller {
        panic!("only the proposer can cancel");
    }

    e.storage().instance().remove(&DataKey::AdminProposal);
    event::admin_proposal_cancelled(e, caller);
}

pub fn get_admin_proposal(e: &Env) -> Option<AdminProposal> {
    e.storage()
        .instance()
        .get::<DataKey, AdminProposal>(&DataKey::AdminProposal)
}

fn maybe_execute_admin_proposal(e: &Env) {
    let proposal: AdminProposal = match e.storage().instance().get(&DataKey::AdminProposal) {
        Some(p) => p,
        None => return,
    };

    if proposal.approvals.len() < proposal.threshold_snapshot {
        return;
    }
    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);

    let mut admins = read_admins(e);

    match proposal.action {
        AdminAction::Add => {
            // Re-check the target against current state before applying.
            if is_admin(e, &proposal.target) {
                panic!("address is already an admin");
            }
            admins.push_back(proposal.target.clone());
            // Execution revalidates the resulting size: the set may have grown
            // since the proposal was opened.
            check_admin_set_bounds(admins.len());
            write_admins(e, &admins);
            event::admin_added(e, &proposal.target, &proposal.approvals);
        }
        AdminAction::Remove => {
            if !is_admin(e, &proposal.target) {
                panic!("address is not an admin");
            }
            if admins.len() <= read_threshold(e) {
                panic!("cannot remove admin: would go below threshold");
            }
            let mut new_admins = Vec::new(e);
            for i in 0..admins.len() {
                let a = admins.get(i).unwrap();
                if a != proposal.target {
                    new_admins.push_back(a);
                }
            }
            check_admin_set_bounds(new_admins.len());
            write_admins(e, &new_admins);
            event::admin_removed(e, &proposal.target, &proposal.approvals);
        }
    }

    // The committee changed: every other open proposal is now invalid.
    bump_governance_epoch(e);

    e.storage().instance().remove(&DataKey::AdminProposal);
}

// ============================================================
// Threshold Proposals
// ============================================================

pub fn propose_change_threshold(e: &Env, proposer: &Address, new_threshold: u32) {
    proposer.require_auth();
    require_admin(e, proposer);
    extend_instance_ttl(e);

    let admins = read_admins(e);
    if new_threshold < 1 || new_threshold > admins.len() {
        panic!("invalid threshold: must be between 1 and admin count");
    }

    if e.storage()
        .instance()
        .get::<DataKey, ThresholdProposal>(&DataKey::ThresholdProposal)
        .is_some()
    {
        panic!("a threshold proposal is already active");
    }

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = ThresholdProposal {
        new_threshold,
        proposer: proposer.clone(),
        approvals,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::ThresholdProposal, &proposal);

    event::threshold_proposal_created(e, proposer, new_threshold);

    maybe_execute_threshold_proposal(e);
}

pub fn approve_threshold_proposal(e: &Env, approver: &Address, proposal_hash: &BytesN<32>) {
    approver.require_auth();
    require_admin(e, approver);
    extend_instance_ttl(e);

    let mut proposal: ThresholdProposal = e
        .storage()
        .instance()
        .get(&DataKey::ThresholdProposal)
        .expect("no active threshold proposal");

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);
    governance::require_proposal_hash(
        proposal_hash,
        &governance::threshold_proposal_hash(e, &proposal),
    );

    if has_approved(&proposal.approvals, approver) {
        panic!("already approved this proposal");
    }

    proposal.approvals.push_back(approver.clone());
    e.storage()
        .instance()
        .set(&DataKey::ThresholdProposal, &proposal);

    event::threshold_proposal_approved(e, approver, proposal.approvals.len());

    maybe_execute_threshold_proposal(e);
}

pub fn cancel_threshold_proposal(e: &Env, caller: &Address) {
    caller.require_auth();
    require_admin(e, caller);
    extend_instance_ttl(e);

    let proposal: ThresholdProposal = e
        .storage()
        .instance()
        .get(&DataKey::ThresholdProposal)
        .expect("no active threshold proposal");

    if proposal.proposer != *caller {
        panic!("only the proposer can cancel");
    }

    e.storage().instance().remove(&DataKey::ThresholdProposal);
    event::threshold_proposal_cancelled(e, caller);
}

pub fn get_threshold_proposal(e: &Env) -> Option<ThresholdProposal> {
    e.storage()
        .instance()
        .get::<DataKey, ThresholdProposal>(&DataKey::ThresholdProposal)
}

fn maybe_execute_threshold_proposal(e: &Env) {
    let proposal: ThresholdProposal = match e.storage().instance().get(&DataKey::ThresholdProposal)
    {
        Some(p) => p,
        None => return,
    };

    if proposal.approvals.len() < proposal.threshold_snapshot {
        return;
    }
    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);

    // Re-check the target against current state before applying.
    let admins = read_admins(e);
    if proposal.new_threshold < 1 || proposal.new_threshold > admins.len() {
        panic!("invalid threshold: must be between 1 and admin count");
    }

    let old_threshold = read_threshold(e);
    write_threshold(e, proposal.new_threshold);
    event::threshold_changed(e, old_threshold, proposal.new_threshold);

    bump_governance_epoch(e);

    e.storage().instance().remove(&DataKey::ThresholdProposal);
}

// ============================================================
// Unpause Proposals
// ============================================================

pub fn propose_unpause(e: &Env, proposer: &Address) {
    proposer.require_auth();
    require_admin(e, proposer);
    extend_instance_ttl(e);

    if e.storage()
        .instance()
        .get::<DataKey, UnpauseProposal>(&DataKey::UnpauseProposal)
        .is_some()
    {
        panic!("an unpause proposal is already active");
    }

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = UnpauseProposal {
        proposer: proposer.clone(),
        approvals,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::UnpauseProposal, &proposal);

    event::unpause_proposed(e, proposer);

    maybe_execute_unpause_proposal(e);
}

pub fn approve_unpause_proposal(e: &Env, approver: &Address, proposal_hash: &BytesN<32>) {
    approver.require_auth();
    require_admin(e, approver);
    extend_instance_ttl(e);

    let mut proposal: UnpauseProposal = e
        .storage()
        .instance()
        .get(&DataKey::UnpauseProposal)
        .expect("no active unpause proposal");

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);
    governance::require_proposal_hash(proposal_hash, &governance::unpause_proposal_hash(e));

    if has_approved(&proposal.approvals, approver) {
        panic!("already approved this proposal");
    }

    proposal.approvals.push_back(approver.clone());
    e.storage()
        .instance()
        .set(&DataKey::UnpauseProposal, &proposal);

    event::unpause_approved(e, approver, proposal.approvals.len());

    maybe_execute_unpause_proposal(e);
}

pub fn cancel_unpause_proposal(e: &Env, caller: &Address) {
    caller.require_auth();
    require_admin(e, caller);
    extend_instance_ttl(e);

    let proposal: UnpauseProposal = e
        .storage()
        .instance()
        .get(&DataKey::UnpauseProposal)
        .expect("no active unpause proposal");

    if proposal.proposer != *caller {
        panic!("only the proposer can cancel");
    }

    e.storage().instance().remove(&DataKey::UnpauseProposal);
    event::unpause_proposal_cancelled(e, caller);
}

pub fn get_unpause_proposal(e: &Env) -> Option<UnpauseProposal> {
    e.storage()
        .instance()
        .get::<DataKey, UnpauseProposal>(&DataKey::UnpauseProposal)
}

fn maybe_execute_unpause_proposal(e: &Env) {
    let proposal: UnpauseProposal = match e.storage().instance().get(&DataKey::UnpauseProposal) {
        Some(p) => p,
        None => return,
    };

    if proposal.approvals.len() < proposal.threshold_snapshot {
        return;
    }
    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);

    // Re-check the precondition against current state.
    let paused: bool = e
        .storage()
        .instance()
        .get(&DataKey::Paused)
        .unwrap_or(false);
    if !paused {
        panic!("contract is not paused");
    }

    e.storage().instance().set(&DataKey::Paused, &false);
    event::unpaused(e, &proposal.approvals);

    e.storage().instance().remove(&DataKey::UnpauseProposal);
}
