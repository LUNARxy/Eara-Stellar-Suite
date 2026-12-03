//! Timelocked, expiring upgrade proposals.
//!
//! An upgrade names the WASM hash it authorizes and is separate from the
//! emergency pause path. Execution revalidates the committee generation, the
//! threshold snapshot, the digest the caller reviewed, the approval count and
//! the `[execute_after, expires_at]` window immediately before replacing code.

use soroban_sdk::{Address, BytesN, Env, Vec};

use crate::admin::{
    extend_instance_ttl, read_governance_epoch, read_governance_timelock, read_threshold,
    read_version, require_admin, require_committee_current,
};
use crate::event;
use crate::governance;
use crate::storage_types::{CompliantIdError, DataKey, UpgradeProposal, PROPOSAL_VALIDITY};

fn now(e: &Env) -> u64 {
    e.ledger().timestamp()
}

pub fn propose_upgrade(
    e: &Env,
    proposer: &Address,
    new_wasm_hash: &BytesN<32>,
) -> Result<(), CompliantIdError> {
    proposer.require_auth();
    require_admin(e, proposer)?;
    extend_instance_ttl(e);

    if e.storage()
        .instance()
        .get::<DataKey, UpgradeProposal>(&DataKey::UpgradeProposal)
        .is_some()
    {
        return Err(CompliantIdError::ProposalActive);
    }

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = UpgradeProposal {
        wasm_hash: new_wasm_hash.clone(),
        proposer: proposer.clone(),
        approvals,
        execute_after: now(e) + read_governance_timelock(e),
        expires_at: now(e) + PROPOSAL_VALIDITY,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::UpgradeProposal, &proposal);

    event::upgrade_proposed(e, proposer, new_wasm_hash);
    Ok(())
}

pub fn approve_upgrade(
    e: &Env,
    approver: &Address,
    proposal_hash: &BytesN<32>,
) -> Result<(), CompliantIdError> {
    approver.require_auth();
    require_admin(e, approver)?;
    extend_instance_ttl(e);

    let mut proposal: UpgradeProposal = e
        .storage()
        .instance()
        .get(&DataKey::UpgradeProposal)
        .ok_or(CompliantIdError::NoActiveProposal)?;

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot)?;
    governance::require_proposal_hash(
        proposal_hash,
        &governance::upgrade_proposal_hash(e, &proposal.wasm_hash),
    )?;

    if proposal.approvals.contains(approver) {
        return Err(CompliantIdError::AlreadyApproved);
    }

    proposal.approvals.push_back(approver.clone());
    e.storage()
        .instance()
        .set(&DataKey::UpgradeProposal, &proposal);

    event::upgrade_approved(e, approver, proposal.approvals.len());
    Ok(())
}

pub fn execute_upgrade(
    e: &Env,
    caller: &Address,
    proposal_hash: &BytesN<32>,
) -> Result<(), CompliantIdError> {
    caller.require_auth();
    require_admin(e, caller)?;
    extend_instance_ttl(e);

    let proposal: UpgradeProposal = e
        .storage()
        .instance()
        .get(&DataKey::UpgradeProposal)
        .ok_or(CompliantIdError::NoActiveProposal)?;

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot)?;
    governance::require_proposal_hash(
        proposal_hash,
        &governance::upgrade_proposal_hash(e, &proposal.wasm_hash),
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

    // Record the code identity before the code changes, so later governance
    // events can name it.
    e.storage()
        .instance()
        .set(&DataKey::LastExecutedWasmHash, &proposal.wasm_hash);

    e.storage()
        .instance()
        .set(&DataKey::Version, &(read_version(e) + 1));

    event::upgrade_executed(e, &proposal.wasm_hash, &proposal.approvals);

    e.storage().instance().remove(&DataKey::UpgradeProposal);
    e.deployer()
        .update_current_contract_wasm(proposal.wasm_hash);
    Ok(())
}

pub fn cancel_upgrade(e: &Env, caller: &Address) -> Result<(), CompliantIdError> {
    caller.require_auth();
    require_admin(e, caller)?;
    extend_instance_ttl(e);

    let proposal: UpgradeProposal = e
        .storage()
        .instance()
        .get(&DataKey::UpgradeProposal)
        .ok_or(CompliantIdError::NoActiveProposal)?;

    if proposal.proposer != *caller {
        return Err(CompliantIdError::NotAdmin);
    }

    e.storage().instance().remove(&DataKey::UpgradeProposal);
    event::upgrade_cancelled(e, caller);
    Ok(())
}

pub fn get_upgrade_proposal(e: &Env) -> Option<UpgradeProposal> {
    e.storage().instance().get(&DataKey::UpgradeProposal)
}
