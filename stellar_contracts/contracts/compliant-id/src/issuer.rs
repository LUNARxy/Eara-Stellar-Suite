//! Trusted-issuer governance.
//!
//! A trusted issuer is the authority that may write compliance certificates, so
//! adding or removing one is a committee decision, not a single-administrator
//! setting (decision 19, D-12). Both actions share one proposal slot:
//!
//! ```text
//! propose_issuer_change(proposer, action, issuer)
//! approve_issuer_change(approver, proposal_hash)
//! execute_issuer_change(caller, proposal_hash)   after the timelock
//! cancel_issuer_change(caller)                   proposer while valid, any admin once expired
//! ```
//!
//! The proposal snapshots the committee epoch and threshold. Execution
//! re-validates both, the timelock, the validity window, the reviewed digest
//! and the current state of the trusted set before applying the change, so a
//! stale or superseded proposal fails closed. An expired proposal authorizes
//! nothing: it can be replaced by a fresh proposal or cancelled by any
//! administrator, so an abandoned slot can never freeze issuer governance.

use soroban_sdk::{Address, BytesN, Env, Vec};

use crate::admin::{
    extend_instance_ttl, read_governance_epoch, read_governance_timelock, read_threshold,
    require_admin, require_committee_current,
};
use crate::event;
use crate::governance;
use crate::storage_types::{
    CompliantIdError, DataKey, IssuerAction, IssuerProposal, PROPOSAL_VALIDITY,
};

// ============================================================
// Trusted-issuer storage
// ============================================================

pub fn read_trusted_issuers(e: &Env) -> Vec<Address> {
    e.storage()
        .instance()
        .get(&DataKey::TrustedIssuers)
        .unwrap_or(Vec::new(e))
}

pub fn write_trusted_issuers(e: &Env, issuers: &Vec<Address>) {
    e.storage()
        .instance()
        .set(&DataKey::TrustedIssuers, issuers);
}

pub fn is_trusted_issuer(e: &Env, addr: &Address) -> bool {
    read_trusted_issuers(e).contains(addr)
}

/// Refuse a certificate write whose issuer is no longer authorized.
pub fn require_trusted_issuer(e: &Env, addr: &Address) -> Result<(), CompliantIdError> {
    if is_trusted_issuer(e, addr) {
        return Ok(());
    }
    Err(CompliantIdError::NotTrustedIssuer)
}

// ============================================================
// Proposal helpers
// ============================================================

fn has_approved(approvals: &Vec<Address>, addr: &Address) -> bool {
    approvals.contains(addr)
}

fn now(e: &Env) -> u64 {
    e.ledger().timestamp()
}

fn action_label(action: &IssuerAction) -> &'static str {
    match action {
        IssuerAction::Add => "add",
        IssuerAction::Remove => "remove",
    }
}

fn active_proposal(e: &Env) -> Result<IssuerProposal, CompliantIdError> {
    e.storage()
        .instance()
        .get(&DataKey::IssuerProposal)
        .ok_or(CompliantIdError::NoActiveProposal)
}

// ============================================================
// Issuer change proposals (add / remove)
// ============================================================

pub fn propose_issuer_change(
    e: &Env,
    proposer: &Address,
    action: IssuerAction,
    issuer: &Address,
) -> Result<(), CompliantIdError> {
    proposer.require_auth();
    require_admin(e, proposer)?;
    extend_instance_ttl(e);

    let already_trusted = is_trusted_issuer(e, issuer);
    match action {
        IssuerAction::Add if already_trusted => {
            return Err(CompliantIdError::AlreadyTrustedIssuer);
        }
        IssuerAction::Remove if !already_trusted => {
            return Err(CompliantIdError::IssuerNotFound);
        }
        _ => {}
    }

    if let Some(existing) = e
        .storage()
        .instance()
        .get::<DataKey, IssuerProposal>(&DataKey::IssuerProposal)
    {
        // A proposal that is still inside its validity window owns the slot.
        if now(e) <= existing.expires_at {
            return Err(CompliantIdError::ProposalActive);
        }
        // The expired proposal authorizes nothing, but it is still the last
        // reviewed change: audit it before the slot is overwritten so a
        // superseded proposal does not disappear silently.
        event::issuer_proposal_superseded(
            e,
            &existing.proposer,
            &governance::issuer_proposal_hash(e, &existing.action, &existing.issuer),
        );
    }

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = IssuerProposal {
        action: action.clone(),
        issuer: issuer.clone(),
        proposer: proposer.clone(),
        approvals,
        execute_after: now(e) + read_governance_timelock(e),
        expires_at: now(e) + PROPOSAL_VALIDITY,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::IssuerProposal, &proposal);

    event::issuer_proposal_created(
        e,
        proposer,
        issuer,
        action_label(&proposal.action),
        proposal.execute_after,
        proposal.expires_at,
        proposal.threshold_snapshot,
        proposal.committee_epoch,
    );
    Ok(())
}

pub fn approve_issuer_change(
    e: &Env,
    approver: &Address,
    proposal_hash: &BytesN<32>,
) -> Result<(), CompliantIdError> {
    approver.require_auth();
    require_admin(e, approver)?;
    extend_instance_ttl(e);

    let mut proposal = active_proposal(e)?;

    // An expired proposal authorizes nothing. Refuse the approval before it is
    // recorded instead of collecting consent for a window that already closed.
    if now(e) > proposal.expires_at {
        return Err(CompliantIdError::ProposalExpired);
    }

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot)?;
    governance::require_proposal_hash(
        proposal_hash,
        &governance::issuer_proposal_hash(e, &proposal.action, &proposal.issuer),
    )?;

    if has_approved(&proposal.approvals, approver) {
        return Err(CompliantIdError::AlreadyApproved);
    }

    proposal.approvals.push_back(approver.clone());
    e.storage()
        .instance()
        .set(&DataKey::IssuerProposal, &proposal);

    event::issuer_proposal_approved(e, approver, proposal.approvals.len());
    Ok(())
}

pub fn execute_issuer_change(
    e: &Env,
    caller: &Address,
    proposal_hash: &BytesN<32>,
) -> Result<(), CompliantIdError> {
    caller.require_auth();
    require_admin(e, caller)?;
    extend_instance_ttl(e);

    let proposal = active_proposal(e)?;

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot)?;
    governance::require_proposal_hash(
        proposal_hash,
        &governance::issuer_proposal_hash(e, &proposal.action, &proposal.issuer),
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

    // Re-validate against the set as it stands now, not as it stood when the
    // proposal was opened.
    let mut issuers = read_trusted_issuers(e);
    match proposal.action {
        IssuerAction::Add => {
            if issuers.contains(&proposal.issuer) {
                return Err(CompliantIdError::AlreadyTrustedIssuer);
            }
            issuers.push_back(proposal.issuer.clone());
        }
        IssuerAction::Remove => {
            let mut found = false;
            let mut remaining: Vec<Address> = Vec::new(e);
            for i in 0..issuers.len() {
                let existing = issuers.get(i).unwrap();
                if existing == proposal.issuer {
                    found = true;
                } else {
                    remaining.push_back(existing);
                }
            }
            if !found {
                return Err(CompliantIdError::IssuerNotFound);
            }
            issuers = remaining;
        }
    }
    write_trusted_issuers(e, &issuers);

    match proposal.action {
        IssuerAction::Add => event::trusted_issuer_added(e, &proposal.issuer),
        IssuerAction::Remove => event::trusted_issuer_removed(e, &proposal.issuer),
    }
    event::issuer_change_executed(
        e,
        &proposal.issuer,
        action_label(&proposal.action),
        &proposal.approvals,
    );

    e.storage().instance().remove(&DataKey::IssuerProposal);
    Ok(())
}

pub fn cancel_issuer_change(e: &Env, caller: &Address) -> Result<(), CompliantIdError> {
    caller.require_auth();
    require_admin(e, caller)?;
    extend_instance_ttl(e);

    let proposal = active_proposal(e)?;

    // While the proposal is valid only its proposer may withdraw it. Once it
    // has expired it authorizes nothing, so any administrator may clear the
    // slot: otherwise an abandoned proposal would freeze issuer governance
    // until the proposer acts.
    if now(e) <= proposal.expires_at && proposal.proposer != *caller {
        return Err(CompliantIdError::NotProposer);
    }

    e.storage().instance().remove(&DataKey::IssuerProposal);
    event::issuer_proposal_cancelled(e, caller);
    Ok(())
}

pub fn get_issuer_proposal(e: &Env) -> Option<IssuerProposal> {
    e.storage().instance().get(&DataKey::IssuerProposal)
}
