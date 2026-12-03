//! Administrator set, pause state and governance proposals.
//!
//! The registry is governed by 3..=5 administrators with an M-of-N threshold.
//! Every privileged change is a proposal: it is opened by one administrator,
//! approved by others, and executed explicitly. Add/remove/rotation/upgrade
//! proposals carry an `execute_after` timelock; pause/unpause do not, because a
//! deny-only emergency action must not be delayed.
//!
//! A proposal snapshots the committee epoch and threshold in force when it was
//! opened. Execution re-checks both, and every admin/rotation execution bumps
//! the epoch, so an approval from a committee that no longer exists can never
//! land.

use soroban_sdk::{Address, BytesN, Env, Vec};

use crate::event;
use crate::governance;
use crate::storage_types::{
    AdminAction, AdminProposal, CompliantIdError, DataKey, PauseAction, PauseProposal,
    RotationProposal, DEFAULT_GOVERNANCE_TIMELOCK, INSTANCE_BUMP_AMOUNT,
    INSTANCE_LIFETIME_THRESHOLD, MAX_ADMINS, MIN_ADMINS, PROPOSAL_VALIDITY,
};

// ============================================================
// Storage helpers
// ============================================================

pub fn extend_instance_ttl(e: &Env) {
    e.storage()
        .instance()
        .extend_ttl(INSTANCE_LIFETIME_THRESHOLD, INSTANCE_BUMP_AMOUNT);
}

pub fn read_admins(e: &Env) -> Vec<Address> {
    e.storage()
        .instance()
        .get(&DataKey::Admins)
        .unwrap_or(Vec::new(e))
}

pub fn write_admins(e: &Env, admins: &Vec<Address>) {
    e.storage().instance().set(&DataKey::Admins, admins);
    extend_instance_ttl(e);
}

pub fn read_threshold(e: &Env) -> u32 {
    e.storage().instance().get(&DataKey::Threshold).unwrap_or(1)
}

pub fn write_threshold(e: &Env, threshold: u32) {
    e.storage().instance().set(&DataKey::Threshold, &threshold);
    extend_instance_ttl(e);
}

pub fn read_paused(e: &Env) -> bool {
    e.storage()
        .instance()
        .get(&DataKey::Paused)
        .unwrap_or(false)
}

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

pub fn read_version(e: &Env) -> u32 {
    e.storage().instance().get(&DataKey::Version).unwrap_or(1)
}

pub fn is_admin(e: &Env, addr: &Address) -> bool {
    read_admins(e).contains(addr)
}

pub fn require_admin(e: &Env, addr: &Address) -> Result<(), CompliantIdError> {
    if !is_admin(e, addr) {
        return Err(CompliantIdError::NotAdmin);
    }
    Ok(())
}

/// Reject an administrator set outside the supported bounds. Checked by the
/// constructor, when a change is proposed and again when it executes.
pub fn check_admin_set_bounds(len: u32) -> Result<(), CompliantIdError> {
    if !(MIN_ADMINS..=MAX_ADMINS).contains(&len) {
        return Err(CompliantIdError::InvalidAdminSet);
    }
    Ok(())
}

/// Refuse a proposal whose committee generation or threshold snapshot no longer
/// matches. Called before an approval is recorded and again before execution.
pub fn require_committee_current(
    e: &Env,
    proposal_epoch: u32,
    threshold_snapshot: u32,
) -> Result<(), CompliantIdError> {
    if read_governance_epoch(e) != proposal_epoch {
        return Err(CompliantIdError::GovernanceChanged);
    }
    if read_threshold(e) != threshold_snapshot {
        return Err(CompliantIdError::GovernanceChanged);
    }
    Ok(())
}

fn has_approved(approvals: &Vec<Address>, addr: &Address) -> bool {
    approvals.contains(addr)
}

fn now(e: &Env) -> u64 {
    e.ledger().timestamp()
}

fn check_active(is_active: bool) -> Result<(), CompliantIdError> {
    if is_active {
        return Err(CompliantIdError::ProposalActive);
    }
    Ok(())
}

// ============================================================
// Admin proposals (add / remove)
// ============================================================

pub fn propose_add_admin(
    e: &Env,
    proposer: &Address,
    new_admin: &Address,
) -> Result<(), CompliantIdError> {
    proposer.require_auth();
    require_admin(e, proposer)?;
    extend_instance_ttl(e);

    if is_admin(e, new_admin) {
        return Err(CompliantIdError::AlreadyAdmin);
    }

    let admins = read_admins(e);
    check_admin_set_bounds(admins.len() + 1)?;

    check_active(
        e.storage()
            .instance()
            .get::<DataKey, AdminProposal>(&DataKey::AdminProposal)
            .is_some(),
    )?;

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = AdminProposal {
        action: AdminAction::Add,
        target: new_admin.clone(),
        proposer: proposer.clone(),
        approvals,
        execute_after: now(e) + read_governance_timelock(e),
        expires_at: now(e) + PROPOSAL_VALIDITY,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::AdminProposal, &proposal);

    event::admin_proposal_created(e, proposer, new_admin, "add");
    Ok(())
}

pub fn propose_remove_admin(
    e: &Env,
    proposer: &Address,
    admin_to_remove: &Address,
) -> Result<(), CompliantIdError> {
    proposer.require_auth();
    require_admin(e, proposer)?;
    extend_instance_ttl(e);

    if !is_admin(e, admin_to_remove) {
        return Err(CompliantIdError::AdminNotFound);
    }

    let admins = read_admins(e);
    let new_len = admins.len() - 1;
    check_admin_set_bounds(new_len)?;
    if new_len < read_threshold(e) {
        return Err(CompliantIdError::InvalidAdminSet);
    }

    check_active(
        e.storage()
            .instance()
            .get::<DataKey, AdminProposal>(&DataKey::AdminProposal)
            .is_some(),
    )?;

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = AdminProposal {
        action: AdminAction::Remove,
        target: admin_to_remove.clone(),
        proposer: proposer.clone(),
        approvals,
        execute_after: now(e) + read_governance_timelock(e),
        expires_at: now(e) + PROPOSAL_VALIDITY,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::AdminProposal, &proposal);

    event::admin_proposal_created(e, proposer, admin_to_remove, "remove");
    Ok(())
}

pub fn approve_admin_proposal(
    e: &Env,
    approver: &Address,
    proposal_hash: &BytesN<32>,
) -> Result<(), CompliantIdError> {
    approver.require_auth();
    require_admin(e, approver)?;
    extend_instance_ttl(e);

    let mut proposal: AdminProposal = e
        .storage()
        .instance()
        .get(&DataKey::AdminProposal)
        .ok_or(CompliantIdError::NoActiveProposal)?;

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot)?;
    governance::require_proposal_hash(
        proposal_hash,
        &governance::admin_proposal_hash(e, &proposal.action, &proposal.target),
    )?;

    if has_approved(&proposal.approvals, approver) {
        return Err(CompliantIdError::AlreadyApproved);
    }

    proposal.approvals.push_back(approver.clone());
    e.storage()
        .instance()
        .set(&DataKey::AdminProposal, &proposal);

    event::admin_proposal_approved(e, approver, proposal.approvals.len());
    Ok(())
}

pub fn execute_admin_proposal(
    e: &Env,
    caller: &Address,
    proposal_hash: &BytesN<32>,
) -> Result<(), CompliantIdError> {
    caller.require_auth();
    require_admin(e, caller)?;
    extend_instance_ttl(e);

    let proposal: AdminProposal = e
        .storage()
        .instance()
        .get(&DataKey::AdminProposal)
        .ok_or(CompliantIdError::NoActiveProposal)?;

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot)?;
    governance::require_proposal_hash(
        proposal_hash,
        &governance::admin_proposal_hash(e, &proposal.action, &proposal.target),
    )?;

    if proposal.approvals.len() < proposal.threshold_snapshot {
        return Err(CompliantIdError::InsufficientApprovals);
    }
    if now(e) < proposal.execute_after {
        return Err(CompliantIdError::TimelockNotElapsed);
    }
    if now(e) > proposal.expires_at {
        return Err(CompliantIdError::ProposalExpired);
    }

    let mut admins = read_admins(e);
    match proposal.action {
        AdminAction::Add => {
            if is_admin(e, &proposal.target) {
                return Err(CompliantIdError::AlreadyAdmin);
            }
            admins.push_back(proposal.target.clone());
            check_admin_set_bounds(admins.len())?;
            write_admins(e, &admins);
            event::admin_added(e, &proposal.target, &proposal.approvals);
        }
        AdminAction::Remove => {
            if !is_admin(e, &proposal.target) {
                return Err(CompliantIdError::AdminNotFound);
            }
            let mut new_admins = Vec::new(e);
            for i in 0..admins.len() {
                let admin = admins.get(i).unwrap();
                if admin != proposal.target {
                    new_admins.push_back(admin);
                }
            }
            check_admin_set_bounds(new_admins.len())?;
            if new_admins.len() < read_threshold(e) {
                return Err(CompliantIdError::InvalidAdminSet);
            }
            write_admins(e, &new_admins);
            event::admin_removed(e, &proposal.target, &proposal.approvals);
        }
    }

    // The committee changed: any other open proposal is now invalid.
    bump_governance_epoch(e);
    e.storage().instance().remove(&DataKey::AdminProposal);
    Ok(())
}

pub fn cancel_admin_proposal(e: &Env, caller: &Address) -> Result<(), CompliantIdError> {
    caller.require_auth();
    require_admin(e, caller)?;
    extend_instance_ttl(e);

    let proposal: AdminProposal = e
        .storage()
        .instance()
        .get(&DataKey::AdminProposal)
        .ok_or(CompliantIdError::NoActiveProposal)?;

    if proposal.proposer != *caller {
        return Err(CompliantIdError::NotAdmin);
    }

    e.storage().instance().remove(&DataKey::AdminProposal);
    event::admin_proposal_cancelled(e, caller);
    Ok(())
}

pub fn get_admin_proposal(e: &Env) -> Option<AdminProposal> {
    e.storage().instance().get(&DataKey::AdminProposal)
}

// ============================================================
// Rotation proposals (replace one administrator)
// ============================================================

pub fn propose_rotation(
    e: &Env,
    proposer: &Address,
    old_admin: &Address,
    new_admin: &Address,
) -> Result<(), CompliantIdError> {
    proposer.require_auth();
    require_admin(e, proposer)?;
    extend_instance_ttl(e);

    if !is_admin(e, old_admin) {
        return Err(CompliantIdError::AdminNotFound);
    }
    if is_admin(e, new_admin) {
        return Err(CompliantIdError::AlreadyAdmin);
    }
    if old_admin == new_admin {
        return Err(CompliantIdError::AlreadyAdmin);
    }

    check_active(
        e.storage()
            .instance()
            .get::<DataKey, RotationProposal>(&DataKey::RotationProposal)
            .is_some(),
    )?;

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = RotationProposal {
        old_admin: old_admin.clone(),
        new_admin: new_admin.clone(),
        proposer: proposer.clone(),
        approvals,
        execute_after: now(e) + read_governance_timelock(e),
        expires_at: now(e) + PROPOSAL_VALIDITY,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::RotationProposal, &proposal);

    event::rotation_proposed(e, proposer, old_admin, new_admin);
    Ok(())
}

pub fn approve_rotation_proposal(
    e: &Env,
    approver: &Address,
    proposal_hash: &BytesN<32>,
) -> Result<(), CompliantIdError> {
    approver.require_auth();
    require_admin(e, approver)?;
    extend_instance_ttl(e);

    let mut proposal: RotationProposal = e
        .storage()
        .instance()
        .get(&DataKey::RotationProposal)
        .ok_or(CompliantIdError::NoActiveProposal)?;

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot)?;
    governance::require_proposal_hash(
        proposal_hash,
        &governance::rotation_proposal_hash(e, &proposal.old_admin, &proposal.new_admin),
    )?;

    if has_approved(&proposal.approvals, approver) {
        return Err(CompliantIdError::AlreadyApproved);
    }

    proposal.approvals.push_back(approver.clone());
    e.storage()
        .instance()
        .set(&DataKey::RotationProposal, &proposal);

    event::rotation_approved(e, approver, proposal.approvals.len());
    Ok(())
}

pub fn execute_rotation_proposal(
    e: &Env,
    caller: &Address,
    proposal_hash: &BytesN<32>,
) -> Result<(), CompliantIdError> {
    caller.require_auth();
    require_admin(e, caller)?;
    extend_instance_ttl(e);

    let proposal: RotationProposal = e
        .storage()
        .instance()
        .get(&DataKey::RotationProposal)
        .ok_or(CompliantIdError::NoActiveProposal)?;

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot)?;
    governance::require_proposal_hash(
        proposal_hash,
        &governance::rotation_proposal_hash(e, &proposal.old_admin, &proposal.new_admin),
    )?;

    if proposal.approvals.len() < proposal.threshold_snapshot {
        return Err(CompliantIdError::InsufficientApprovals);
    }
    if now(e) < proposal.execute_after {
        return Err(CompliantIdError::TimelockNotElapsed);
    }
    if now(e) > proposal.expires_at {
        return Err(CompliantIdError::ProposalExpired);
    }

    if !is_admin(e, &proposal.old_admin) {
        return Err(CompliantIdError::AdminNotFound);
    }
    if is_admin(e, &proposal.new_admin) {
        return Err(CompliantIdError::AlreadyAdmin);
    }

    let admins = read_admins(e);
    let mut new_admins = Vec::new(e);
    for i in 0..admins.len() {
        let admin = admins.get(i).unwrap();
        if admin == proposal.old_admin {
            new_admins.push_back(proposal.new_admin.clone());
        } else {
            new_admins.push_back(admin);
        }
    }
    check_admin_set_bounds(new_admins.len())?;
    write_admins(e, &new_admins);

    event::admin_rotated(
        e,
        &proposal.old_admin,
        &proposal.new_admin,
        &proposal.approvals,
    );

    bump_governance_epoch(e);
    e.storage().instance().remove(&DataKey::RotationProposal);
    Ok(())
}

pub fn cancel_rotation_proposal(e: &Env, caller: &Address) -> Result<(), CompliantIdError> {
    caller.require_auth();
    require_admin(e, caller)?;
    extend_instance_ttl(e);

    let proposal: RotationProposal = e
        .storage()
        .instance()
        .get(&DataKey::RotationProposal)
        .ok_or(CompliantIdError::NoActiveProposal)?;

    if proposal.proposer != *caller {
        return Err(CompliantIdError::NotAdmin);
    }

    e.storage().instance().remove(&DataKey::RotationProposal);
    event::rotation_cancelled(e, caller);
    Ok(())
}

pub fn get_rotation_proposal(e: &Env) -> Option<RotationProposal> {
    e.storage().instance().get(&DataKey::RotationProposal)
}

// ============================================================
// Pause proposals
// ============================================================

fn reserve_pause_proposal(
    e: &Env,
    proposer: &Address,
    action: PauseAction,
) -> Result<(), CompliantIdError> {
    check_active(
        e.storage()
            .instance()
            .get::<DataKey, PauseProposal>(&DataKey::PauseProposal)
            .is_some(),
    )?;

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = PauseProposal {
        action: action.clone(),
        proposer: proposer.clone(),
        approvals,
        expires_at: now(e) + PROPOSAL_VALIDITY,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::PauseProposal, &proposal);

    match action {
        PauseAction::Pause => event::pause_proposed(e, proposer),
        PauseAction::Unpause => event::unpause_proposed(e, proposer),
    }
    Ok(())
}

pub fn propose_pause(e: &Env, proposer: &Address) -> Result<(), CompliantIdError> {
    proposer.require_auth();
    require_admin(e, proposer)?;
    extend_instance_ttl(e);

    if read_paused(e) {
        return Err(CompliantIdError::AlreadyPaused);
    }
    reserve_pause_proposal(e, proposer, PauseAction::Pause)
}

pub fn propose_unpause(e: &Env, proposer: &Address) -> Result<(), CompliantIdError> {
    proposer.require_auth();
    require_admin(e, proposer)?;
    extend_instance_ttl(e);

    if !read_paused(e) {
        return Err(CompliantIdError::NotPaused);
    }
    reserve_pause_proposal(e, proposer, PauseAction::Unpause)
}

pub fn approve_pause_proposal(
    e: &Env,
    approver: &Address,
    proposal_hash: &BytesN<32>,
) -> Result<(), CompliantIdError> {
    approver.require_auth();
    require_admin(e, approver)?;
    extend_instance_ttl(e);

    let mut proposal: PauseProposal = e
        .storage()
        .instance()
        .get(&DataKey::PauseProposal)
        .ok_or(CompliantIdError::NoActiveProposal)?;

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot)?;
    governance::require_proposal_hash(
        proposal_hash,
        &governance::pause_proposal_hash(e, &proposal.action),
    )?;

    if has_approved(&proposal.approvals, approver) {
        return Err(CompliantIdError::AlreadyApproved);
    }

    proposal.approvals.push_back(approver.clone());
    e.storage()
        .instance()
        .set(&DataKey::PauseProposal, &proposal);

    event::pause_proposal_approved(e, approver, proposal.approvals.len());
    Ok(())
}

pub fn execute_pause_proposal(
    e: &Env,
    caller: &Address,
    proposal_hash: &BytesN<32>,
) -> Result<(), CompliantIdError> {
    caller.require_auth();
    require_admin(e, caller)?;
    extend_instance_ttl(e);

    let proposal: PauseProposal = e
        .storage()
        .instance()
        .get(&DataKey::PauseProposal)
        .ok_or(CompliantIdError::NoActiveProposal)?;

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot)?;
    governance::require_proposal_hash(
        proposal_hash,
        &governance::pause_proposal_hash(e, &proposal.action),
    )?;

    if proposal.approvals.len() < proposal.threshold_snapshot {
        return Err(CompliantIdError::InsufficientApprovals);
    }
    if now(e) > proposal.expires_at {
        return Err(CompliantIdError::ProposalExpired);
    }

    match proposal.action {
        PauseAction::Pause => {
            if read_paused(e) {
                return Err(CompliantIdError::AlreadyPaused);
            }
            e.storage().instance().set(&DataKey::Paused, &true);
            event::paused(e, &proposal.approvals);
        }
        PauseAction::Unpause => {
            if !read_paused(e) {
                return Err(CompliantIdError::NotPaused);
            }
            e.storage().instance().set(&DataKey::Paused, &false);
            event::unpaused(e, &proposal.approvals);
        }
    }

    e.storage().instance().remove(&DataKey::PauseProposal);
    Ok(())
}

pub fn cancel_pause_proposal(e: &Env, caller: &Address) -> Result<(), CompliantIdError> {
    caller.require_auth();
    require_admin(e, caller)?;
    extend_instance_ttl(e);

    let proposal: PauseProposal = e
        .storage()
        .instance()
        .get(&DataKey::PauseProposal)
        .ok_or(CompliantIdError::NoActiveProposal)?;

    if proposal.proposer != *caller {
        return Err(CompliantIdError::NotAdmin);
    }

    e.storage().instance().remove(&DataKey::PauseProposal);
    event::pause_proposal_cancelled(e, caller);
    Ok(())
}

pub fn get_pause_proposal(e: &Env) -> Option<PauseProposal> {
    e.storage().instance().get(&DataKey::PauseProposal)
}
