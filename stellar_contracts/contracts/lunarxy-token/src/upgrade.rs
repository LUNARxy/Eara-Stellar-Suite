use soroban_sdk::{Address, BytesN, Env, Vec};

use crate::admin::{
    extend_instance_ttl, read_governance_epoch, read_governance_timelock, read_threshold,
    require_admin, require_committee_current,
};
use crate::event;
use crate::governance;
use crate::storage_types::{DataKey, UpgradeProposal, PROPOSAL_VALIDITY};

fn has_approved(approvals: &Vec<Address>, addr: &Address) -> bool {
    approvals.contains(addr)
}

pub fn propose_upgrade(e: &Env, proposer: &Address, new_wasm_hash: &BytesN<32>) {
    proposer.require_auth();
    require_admin(e, proposer);
    extend_instance_ttl(e);

    let now = e.ledger().timestamp();
    if let Some(existing) = e
        .storage()
        .instance()
        .get::<DataKey, UpgradeProposal>(&DataKey::UpgradeProposal)
    {
        // An expired proposal no longer authorizes anything; let a new one
        // replace it instead of blocking governance until the proposer
        // cancels.
        if now <= existing.expires_at {
            panic!("an upgrade proposal is already active");
        }
    }
    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = UpgradeProposal {
        wasm_hash: new_wasm_hash.clone(),
        proposer: proposer.clone(),
        approvals: approvals.clone(),
        execute_after: now + read_governance_timelock(e),
        expires_at: now + PROPOSAL_VALIDITY,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::UpgradeProposal, &proposal);

    event::upgrade_proposed(e, proposer, new_wasm_hash);

    // Approvals only record consent. Execution is a separate, explicit step
    // that must happen inside [execute_after, expires_at].
}

pub fn approve_upgrade(e: &Env, approver: &Address, proposal_hash: &BytesN<32>) {
    approver.require_auth();
    require_admin(e, approver);
    extend_instance_ttl(e);

    let mut proposal: UpgradeProposal = e
        .storage()
        .instance()
        .get(&DataKey::UpgradeProposal)
        .expect("no active upgrade proposal");

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);
    governance::require_proposal_hash(
        proposal_hash,
        &governance::upgrade_proposal_hash(e, &proposal),
    );

    if has_approved(&proposal.approvals, approver) {
        panic!("already approved this proposal");
    }

    proposal.approvals.push_back(approver.clone());
    e.storage()
        .instance()
        .set(&DataKey::UpgradeProposal, &proposal);

    event::upgrade_approved(e, approver, proposal.approvals.len());
}

pub fn cancel_upgrade(e: &Env, caller: &Address) {
    caller.require_auth();
    require_admin(e, caller);
    extend_instance_ttl(e);

    let proposal: UpgradeProposal = e
        .storage()
        .instance()
        .get(&DataKey::UpgradeProposal)
        .expect("no active upgrade proposal");

    if proposal.proposer != *caller {
        panic!("only the proposer can cancel");
    }

    e.storage().instance().remove(&DataKey::UpgradeProposal);
    event::upgrade_cancelled(e, caller);
}

pub fn get_upgrade_proposal(e: &Env) -> Option<UpgradeProposal> {
    e.storage()
        .instance()
        .get::<DataKey, UpgradeProposal>(&DataKey::UpgradeProposal)
}

/// Execute an approved upgrade inside its window.
///
/// The caller re-states the digest they reviewed; the contract recomputes it
/// from the stored proposal and refuses a mismatch. Approval count, committee
/// generation, threshold snapshot, target (WASM hash) and the time window are
/// all revalidated here, immediately before the code is replaced.
pub fn execute_upgrade(e: &Env, caller: &Address, proposal_hash: &BytesN<32>) {
    caller.require_auth();
    require_admin(e, caller);
    extend_instance_ttl(e);

    let proposal: UpgradeProposal = e
        .storage()
        .instance()
        .get(&DataKey::UpgradeProposal)
        .expect("no active upgrade proposal");

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);
    governance::require_proposal_hash(
        proposal_hash,
        &governance::upgrade_proposal_hash(e, &proposal),
    );

    if proposal.approvals.len() < proposal.threshold_snapshot {
        panic!("insufficient approvals to execute");
    }

    let now = e.ledger().timestamp();
    if now < proposal.execute_after {
        panic!("upgrade timelock not elapsed");
    }
    if now > proposal.expires_at {
        panic!("upgrade proposal expired");
    }

    // Record the code identity that performed the upgrade before the code
    // changes, so later governance events can name it.
    e.storage()
        .instance()
        .set(&DataKey::LastExecutedWasmHash, &proposal.wasm_hash);

    // Increment version.
    let version: u32 = e.storage().instance().get(&DataKey::Version).unwrap_or(1);
    e.storage()
        .instance()
        .set(&DataKey::Version, &(version + 1));

    event::upgrade_executed(e, &proposal.wasm_hash, &proposal.approvals);

    // Remove the proposal before executing the upgrade.
    e.storage().instance().remove(&DataKey::UpgradeProposal);

    // Execute the upgrade - this replaces the contract code.
    e.deployer()
        .update_current_contract_wasm(proposal.wasm_hash);
}
