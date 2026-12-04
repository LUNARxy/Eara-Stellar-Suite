//! M-of-N recovery actions: burning during a pause and sweeping residue.
//!
//! `pause` blocks every value-moving entry point, including `burn`, so a burn
//! that is legally required while the contract is paused cannot go through the
//! ordinary path. The only two value moves that stay available are these
//! recovery actions, and both need the configured threshold of administrator
//! approvals plus an explicit execution call:
//!
//! * `Burn` removes tokens from an account and reduces total supply.
//! * `Sweep` moves tokens accidentally transferred to the contract address to a
//!   destination. It is the only withdrawal path from that residue, so no
//!   individual can take it (`design.md`, decision 18).
//!
//! Both are committee-scoped like every other proposal: the epoch and the
//! threshold are snapshotted at proposal time and re-checked at approval and at
//! execution, and the approver restates the proposal digest they reviewed.
//! The proposal also carries a review window: it becomes executable only after
//! the governance timelock (72 h by default, the same clock upgrades and signer
//! rotations use) and stops authorizing anything after `PROPOSAL_VALIDITY`
//! (7 days). Reaching the threshold records the last approval; it never moves
//! value on its own.
//!
//! ## Deliberate compliance exemption
//!
//! Recovery does **not** call `compliance::require_compliant`. It is the
//! emergency route: the most likely reason to burn during a pause is a
//! compromised or suspended holder, which is exactly when the registry may be
//! paused or unreachable too. Requiring the registry here would let an external
//! contract's outage block a committee-approved recovery. The existing controls
//! stay: only an administrator proposes, the configured threshold approves, the
//! digest binds the reviewed target and amount, and execution revalidates the
//! balance and the committee generation. The ordinary `burn` / `burn_from`
//! paths remain registry-gated.
//!
//! Execution sets `DataKey::RecoveryLock` before it moves value and clears it
//! afterwards. Today both actions are pure ledger writes with no external call,
//! so there is no callee that could re-enter; the guard is defence in depth for
//! any future recovery path that does call out, and a nested execution is
//! refused instead of moving the same residue twice.

use soroban_sdk::{Address, BytesN, Env, Vec};

use crate::admin::{
    extend_instance_ttl, read_governance_epoch, read_governance_timelock, read_threshold,
    require_admin, require_committee_current,
};
use crate::balance::{decrease_total_supply, read_balance, receive_balance, spend_balance};
use crate::event;
use crate::governance;
use crate::storage_types::{DataKey, RecoveryKind, RecoveryProposal, PROPOSAL_VALIDITY};

fn has_approved(approvals: &Vec<Address>, addr: &Address) -> bool {
    approvals.contains(addr)
}

fn check_positive_amount(amount: i128) {
    if amount <= 0 {
        panic!("recovery amount must be positive");
    }
}

fn active_proposal(e: &Env) -> Option<RecoveryProposal> {
    e.storage()
        .instance()
        .get::<DataKey, RecoveryProposal>(&DataKey::RecoveryProposal)
}

fn recovery_lock(e: &Env) -> bool {
    e.storage()
        .instance()
        .get(&DataKey::RecoveryLock)
        .unwrap_or(false)
}

fn reserve_proposal(
    e: &Env,
    proposer: &Address,
    kind: RecoveryKind,
    target: &Address,
    amount: i128,
    kind_label: &str,
) {
    let now = e.ledger().timestamp();
    if let Some(existing) = active_proposal(e) {
        // An expired proposal no longer authorizes anything; let a new one
        // replace it instead of blocking recovery until the proposer cancels.
        if now <= existing.expires_at {
            panic!("a recovery proposal is already active");
        }
        // Audit the proposal being replaced before its data is overwritten.
        event::recovery_proposal_superseded(
            e,
            &existing.proposer,
            &governance::recovery_proposal_hash(e, &existing),
        );
    }

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = RecoveryProposal {
        kind,
        target: target.clone(),
        amount,
        proposer: proposer.clone(),
        approvals,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
        execute_after: now + read_governance_timelock(e),
        expires_at: now + PROPOSAL_VALIDITY,
    };

    e.storage()
        .instance()
        .set(&DataKey::RecoveryProposal, &proposal);

    event::recovery_proposal_created(
        e,
        proposer,
        target,
        kind_label,
        amount,
        proposal.execute_after,
        proposal.expires_at,
    );
}

/// Propose burning `amount` from `target`. Works while the token is paused.
pub fn propose_recovery_burn(e: &Env, proposer: &Address, target: &Address, amount: i128) {
    proposer.require_auth();
    require_admin(e, proposer);
    extend_instance_ttl(e);

    check_positive_amount(amount);
    if read_balance(e, target) < amount {
        panic!("recovery amount exceeds target balance");
    }

    reserve_proposal(e, proposer, RecoveryKind::Burn, target, amount, "burn");
}

/// Propose moving `amount` of this token held by the contract itself to
/// `destination`, covering tokens accidentally sent to the token address.
pub fn propose_sweep(e: &Env, proposer: &Address, destination: &Address, amount: i128) {
    proposer.require_auth();
    require_admin(e, proposer);
    extend_instance_ttl(e);

    check_positive_amount(amount);
    if *destination == e.current_contract_address() {
        panic!("destination cannot be the token contract");
    }
    if read_balance(e, &e.current_contract_address()) < amount {
        panic!("sweep amount exceeds contract residue");
    }

    reserve_proposal(
        e,
        proposer,
        RecoveryKind::Sweep,
        destination,
        amount,
        "sweep",
    );
}

pub fn approve_recovery(e: &Env, approver: &Address, proposal_hash: &BytesN<32>) {
    approver.require_auth();
    require_admin(e, approver);
    extend_instance_ttl(e);

    let mut proposal: RecoveryProposal = e
        .storage()
        .instance()
        .get(&DataKey::RecoveryProposal)
        .expect("no active recovery proposal");

    // An expired proposal authorizes nothing: refuse the approval before it is
    // recorded rather than collecting consent for a closed window.
    if e.ledger().timestamp() > proposal.expires_at {
        panic!("recovery proposal expired");
    }

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);
    governance::require_proposal_hash(
        proposal_hash,
        &governance::recovery_proposal_hash(e, &proposal),
    );

    if has_approved(&proposal.approvals, approver) {
        panic!("already approved this proposal");
    }

    proposal.approvals.push_back(approver.clone());
    e.storage()
        .instance()
        .set(&DataKey::RecoveryProposal, &proposal);

    event::recovery_proposal_approved(e, approver, proposal.approvals.len());
}

pub fn cancel_recovery(e: &Env, caller: &Address) {
    caller.require_auth();
    require_admin(e, caller);
    extend_instance_ttl(e);

    let proposal: RecoveryProposal = e
        .storage()
        .instance()
        .get(&DataKey::RecoveryProposal)
        .expect("no active recovery proposal");

    if proposal.proposer != *caller {
        panic!("only the proposer can cancel");
    }

    e.storage().instance().remove(&DataKey::RecoveryProposal);
    event::recovery_proposal_cancelled(e, caller);
}

pub fn get_recovery_proposal(e: &Env) -> Option<RecoveryProposal> {
    active_proposal(e)
}

/// Execute an approved recovery action inside its window.
///
/// Revalidates, in order: the reentrancy guard, the committee generation, the
/// threshold snapshot, the digest the caller reviewed, the approval count, the
/// timelock, the expiry and the current balance/destination preconditions. Only
/// then does it move value.
pub fn execute_recovery(e: &Env, caller: &Address, proposal_hash: &BytesN<32>) {
    caller.require_auth();
    require_admin(e, caller);
    extend_instance_ttl(e);

    if recovery_lock(e) {
        panic!("recovery already in progress");
    }

    let proposal: RecoveryProposal = e
        .storage()
        .instance()
        .get(&DataKey::RecoveryProposal)
        .expect("no active recovery proposal");

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);
    governance::require_proposal_hash(
        proposal_hash,
        &governance::recovery_proposal_hash(e, &proposal),
    );

    if proposal.approvals.len() < proposal.threshold_snapshot {
        panic!("insufficient approvals to execute");
    }

    // Approvals only record consent. The value move waits for the governance
    // timelock and is refused once the proposal has expired.
    let now = e.ledger().timestamp();
    if now < proposal.execute_after {
        panic!("recovery timelock not elapsed");
    }
    if now > proposal.expires_at {
        panic!("recovery proposal expired");
    }

    check_positive_amount(proposal.amount);

    e.storage().instance().set(&DataKey::RecoveryLock, &true);

    match proposal.kind {
        RecoveryKind::Burn => {
            if read_balance(e, &proposal.target) < proposal.amount {
                panic!("recovery amount exceeds target balance");
            }
            spend_balance(e, &proposal.target, proposal.amount);
            decrease_total_supply(e, proposal.amount);
            event::recovery_executed(
                e,
                &proposal.target,
                "burn",
                proposal.amount,
                &proposal.approvals,
            );
        }
        RecoveryKind::Sweep => {
            let contract = e.current_contract_address();
            if proposal.target == contract {
                panic!("destination cannot be the token contract");
            }
            if read_balance(e, &contract) < proposal.amount {
                panic!("sweep amount exceeds contract residue");
            }
            spend_balance(e, &contract, proposal.amount);
            receive_balance(e, &proposal.target, proposal.amount);
            event::recovery_executed(
                e,
                &proposal.target,
                "sweep",
                proposal.amount,
                &proposal.approvals,
            );
        }
    }

    e.storage().instance().set(&DataKey::RecoveryLock, &false);
    e.storage().instance().remove(&DataKey::RecoveryProposal);
}
