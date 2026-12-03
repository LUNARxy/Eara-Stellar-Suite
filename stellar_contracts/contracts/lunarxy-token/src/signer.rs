//! Signer-key rotation as a timelocked M-of-N proposal.
//!
//! The signer key authorizes every `user_mint` / `user_mint_with_token`
//! signature, so replacing it is as powerful as minting: a single
//! administrator must not be able to do it. A rotation is proposed by one
//! administrator, approved until the threshold, and then executed explicitly
//! inside `[execute_after, expires_at]`, where the old and new keys, the
//! proposal digest, the approvals and the effective time are emitted in a
//! `signer_key_rotated` event.

use soroban_sdk::{Address, BytesN, Env, Vec};

use crate::admin::{
    extend_instance_ttl, read_governance_epoch, read_governance_timelock,
    read_last_executed_wasm_hash, read_threshold, require_admin, require_committee_current,
};
use crate::event;
use crate::governance;
use crate::storage_types::{DataKey, SignerRotationProposal, PROPOSAL_VALIDITY};

fn has_approved(approvals: &Vec<Address>, addr: &Address) -> bool {
    approvals.contains(addr)
}

pub fn read_signer_key(e: &Env) -> Option<BytesN<32>> {
    e.storage().instance().get(&DataKey::SignerKey)
}

pub fn require_signer_key(e: &Env) -> BytesN<32> {
    read_signer_key(e).unwrap_or_else(|| panic!("signer key not configured"))
}

/// Structural validation available on-chain. A signer key is an Ed25519
/// public key; the all-zero value is not a valid point and is the one
/// malformed key the host can reject without a signature. Full curve
/// validation is the backend's responsibility before it calls this.
fn validate_signer_key(key: &BytesN<32>) {
    if key.to_array() == [0u8; 32] {
        panic!("invalid signer key");
    }
}

pub fn propose_signer_rotation(e: &Env, proposer: &Address, new_signer: &BytesN<32>) {
    proposer.require_auth();
    require_admin(e, proposer);
    extend_instance_ttl(e);
    validate_signer_key(new_signer);

    let now = e.ledger().timestamp();
    if let Some(existing) = e
        .storage()
        .instance()
        .get::<DataKey, SignerRotationProposal>(&DataKey::SignerRotationProposal)
    {
        if now <= existing.expires_at {
            panic!("a signer rotation proposal is already active");
        }
    }
    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = SignerRotationProposal {
        new_signer: new_signer.clone(),
        proposer: proposer.clone(),
        approvals,
        execute_after: now + read_governance_timelock(e),
        expires_at: now + PROPOSAL_VALIDITY,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::SignerRotationProposal, &proposal);

    event::signer_rotation_proposed(e, proposer, new_signer);
}

pub fn approve_signer_rotation(e: &Env, approver: &Address, proposal_hash: &BytesN<32>) {
    approver.require_auth();
    require_admin(e, approver);
    extend_instance_ttl(e);

    let mut proposal: SignerRotationProposal = e
        .storage()
        .instance()
        .get(&DataKey::SignerRotationProposal)
        .expect("no active signer rotation proposal");

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);
    governance::require_proposal_hash(
        proposal_hash,
        &governance::signer_rotation_proposal_hash(e, &proposal),
    );

    if has_approved(&proposal.approvals, approver) {
        panic!("already approved this proposal");
    }

    proposal.approvals.push_back(approver.clone());
    e.storage()
        .instance()
        .set(&DataKey::SignerRotationProposal, &proposal);

    event::signer_rotation_approved(e, approver, proposal.approvals.len());
}

pub fn cancel_signer_rotation(e: &Env, caller: &Address) {
    caller.require_auth();
    require_admin(e, caller);
    extend_instance_ttl(e);

    let proposal: SignerRotationProposal = e
        .storage()
        .instance()
        .get(&DataKey::SignerRotationProposal)
        .expect("no active signer rotation proposal");

    if proposal.proposer != *caller {
        panic!("only the proposer can cancel");
    }

    e.storage()
        .instance()
        .remove(&DataKey::SignerRotationProposal);
    event::signer_rotation_cancelled(e, caller);
}

pub fn get_signer_rotation_proposal(e: &Env) -> Option<SignerRotationProposal> {
    e.storage()
        .instance()
        .get::<DataKey, SignerRotationProposal>(&DataKey::SignerRotationProposal)
}

/// Execute an approved rotation inside its window.
///
/// Revalidates, in order: committee generation, threshold snapshot, current
/// proposal digest (the caller restates what they reviewed), approval count,
/// the key itself, and the timelock/expiry window.
pub fn execute_signer_rotation(e: &Env, caller: &Address, proposal_hash: &BytesN<32>) {
    caller.require_auth();
    require_admin(e, caller);
    extend_instance_ttl(e);

    let proposal: SignerRotationProposal = e
        .storage()
        .instance()
        .get(&DataKey::SignerRotationProposal)
        .expect("no active signer rotation proposal");

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);
    governance::require_proposal_hash(
        proposal_hash,
        &governance::signer_rotation_proposal_hash(e, &proposal),
    );

    if proposal.approvals.len() < proposal.threshold_snapshot {
        panic!("insufficient approvals to execute");
    }

    let now = e.ledger().timestamp();
    if now < proposal.execute_after {
        panic!("signer rotation timelock not elapsed");
    }
    if now > proposal.expires_at {
        panic!("signer rotation proposal expired");
    }

    validate_signer_key(&proposal.new_signer);

    let old_signer = read_signer_key(e);
    let wasm_hash = read_last_executed_wasm_hash(e);

    e.storage()
        .instance()
        .set(&DataKey::SignerKey, &proposal.new_signer);
    // Configuration write: keep the instance (which holds the signer, the
    // administrator set and the governance policy) alive past this change.
    extend_instance_ttl(e);

    event::signer_key_rotated(
        e,
        &old_signer,
        &proposal.new_signer,
        proposal_hash,
        &proposal.approvals,
        proposal.execute_after,
        &wasm_hash,
    );

    e.storage()
        .instance()
        .remove(&DataKey::SignerRotationProposal);
}
