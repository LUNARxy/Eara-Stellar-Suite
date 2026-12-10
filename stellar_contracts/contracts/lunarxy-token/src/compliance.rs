//! Compliant-ID enforcement (security-hardening 14.4 and 14.5).
//!
//! The registry address is stored once under `DataKey::ComplianceRegistry` and
//! consulted before any holder position is created or moved:
//!
//! * `transfer` / `transfer_from` validate both `from` and `to`;
//! * `burn` / `burn_from` validate the holder whose balance is destroyed
//!   (`from`); `burn_from`'s spender is not a holder position and is only
//!   authorized, not checked;
//! * `user_mint` / `user_mint_with_token` validate the recipient. Those entry
//!   points have no recipient parameter: they credit `caller`, so the caller is
//!   the recipient.
//!
//! The M-of-N recovery actions (`execute_recovery` burn and sweep) are
//! deliberately **not** gated. They are the emergency path: the registry's own
//! pause must not be able to block a committee-ordered recovery, and they
//! already require the administrator threshold and a reviewed proposal digest.
//! See `crate::recovery` for the full rationale.
//!
//! ## Interface assumption
//!
//! The only authoritative read is the registry's own view
//!
//! ```text
//! is_compliant(user: Address, min_level: u32) -> bool
//! ```
//!
//! which is the interface `compliant-id` already exposes, so the two contracts
//! do not need a shared crate. `min_level` is [`MIN_COMPLIANCE_LEVEL`] (1), the
//! same floor the backend uses when it calls the registry.
//!
//! ## Fail closed
//!
//! Every outcome other than a successful `true` denies the action, before any
//! balance or supply is touched: no configured registry, an address that is
//! not a contract, a reverted or missing entry point, an out-of-range answer,
//! and an explicit `false` all panic.
//!
//! ## Pause
//!
//! The registry may additionally expose `is_paused() -> bool`, which
//! `compliant-id` does. It is probed before the compliance read: a successful
//! `true` denies the action and a successful `false` continues. The probe is
//! deliberately tolerant of a *failed* call: a registry that predates the pause
//! feature has no pause state to honour. That is not a fail-open, because
//! `is_compliant` is still required to succeed right after, so an unreachable
//! registry is denied either way. A registry that publishes `is_paused` is
//! authoritative for it.
//!
//! ## Ordering
//!
//! The read happens before the balance mutation (checks before effects). The
//! registry is governance-controlled and `is_compliant` is a view; the binding
//! assumption is that its address can only change through the M-of-N proposal
//! below, never through a single administrator.

use soroban_sdk::{Address, BytesN, Env, IntoVal, Symbol, Vec};

use crate::admin::{
    extend_instance_ttl, read_governance_epoch, read_governance_timelock, read_threshold,
    require_admin, require_committee_current,
};
use crate::event;
use crate::governance;
use crate::storage_types::{ComplianceRegistryProposal, DataKey, PROPOSAL_VALIDITY};

/// Minimum compliance level required of a holder or recipient. Level 1 is the
/// KYC floor the backend uses; it is part of the read so a registry can raise
/// the requirement without a token redeploy.
pub const MIN_COMPLIANCE_LEVEL: u32 = 1;

pub fn read_registry(e: &Env) -> Option<Address> {
    e.storage().instance().get(&DataKey::ComplianceRegistry)
}

pub(crate) fn write_registry(e: &Env, registry: &Address) {
    e.storage()
        .instance()
        .set(&DataKey::ComplianceRegistry, registry);
    extend_instance_ttl(e);
}

fn registry_paused(e: &Env, registry: &Address) -> bool {
    match e.try_invoke_contract::<bool, soroban_sdk::Error>(
        registry,
        &Symbol::new(e, "is_paused"),
        Vec::new(e),
    ) {
        Ok(Ok(paused)) => paused,
        // The registry predates the pause flag; `is_compliant` still gates.
        _ => false,
    }
}

fn registry_says_compliant(e: &Env, registry: &Address, account: &Address) -> bool {
    match e.try_invoke_contract::<bool, soroban_sdk::Error>(
        registry,
        &Symbol::new(e, "is_compliant"),
        Vec::from_array(e, [account.into_val(e), MIN_COMPLIANCE_LEVEL.into_val(e)]),
    ) {
        Ok(Ok(compliant)) => compliant,
        _ => false,
    }
}

/// Deny unless the configured registry reports `account` as compliant right
/// now. See the module docs for why this fails closed.
pub fn require_compliant(e: &Env, account: &Address) {
    let registry = read_registry(e).unwrap_or_else(|| panic!("compliance registry not configured"));
    if registry_paused(e, &registry) {
        panic!("compliance registry is paused");
    }
    if !registry_says_compliant(e, &registry, account) {
        panic!("address is not compliant");
    }
}

// ============================================================
// Registry address change (M-of-N)
// ============================================================
//
// One proposal at a time, bound to the digest the approver reviewed, with the
// same 72 h timelock and 7-day validity the upgrade and signer-rotation
// proposals use. Reaching the threshold records the last approval; the address
// changes only when an administrator explicitly calls
// `execute_registry_change` inside the window.

fn active_proposal(e: &Env) -> Option<ComplianceRegistryProposal> {
    e.storage()
        .instance()
        .get::<DataKey, ComplianceRegistryProposal>(&DataKey::ComplianceRegistryProposal)
}

fn has_approved(approvals: &Vec<Address>, addr: &Address) -> bool {
    approvals.contains(addr)
}

/// Reject an address the token could not read, so a typo cannot freeze every
/// transfer once the proposal executes. The probe only needs the call to
/// answer; `false` is a valid answer (the proposer may not be compliant).
fn require_readable_registry(e: &Env, registry: &Address) {
    if e.try_invoke_contract::<bool, soroban_sdk::Error>(
        registry,
        &Symbol::new(e, "is_compliant"),
        Vec::from_array(
            e,
            [
                e.current_contract_address().into_val(e),
                MIN_COMPLIANCE_LEVEL.into_val(e),
            ],
        ),
    )
    .is_err()
    {
        panic!("proposed registry is not readable");
    }
}

pub fn propose_registry_change(e: &Env, proposer: &Address, new_registry: &Address) {
    proposer.require_auth();
    require_admin(e, proposer);
    extend_instance_ttl(e);

    let now = e.ledger().timestamp();
    if let Some(existing) = active_proposal(e) {
        // An expired proposal authorizes nothing; a new one may replace it.
        if now <= existing.expires_at {
            panic!("a compliance registry proposal is already active");
        }
        // Audit the proposal being replaced before its data is overwritten.
        event::compliance_registry_proposal_superseded(
            e,
            &existing.proposer,
            &governance::compliance_registry_proposal_hash(e, &existing),
        );
    }
    if read_registry(e).as_ref() == Some(new_registry) {
        panic!("registry address is unchanged");
    }
    require_readable_registry(e, new_registry);

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = ComplianceRegistryProposal {
        new_registry: new_registry.clone(),
        proposer: proposer.clone(),
        approvals,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
        execute_after: now + read_governance_timelock(e),
        expires_at: now + PROPOSAL_VALIDITY,
    };

    e.storage()
        .instance()
        .set(&DataKey::ComplianceRegistryProposal, &proposal);

    event::compliance_registry_proposal_created(
        e,
        proposer,
        new_registry,
        proposal.execute_after,
        proposal.expires_at,
    );

    // Approvals only record consent. Execution is a separate, explicit step
    // that must happen inside [execute_after, expires_at].
}

pub fn approve_registry_change(e: &Env, approver: &Address, proposal_hash: &BytesN<32>) {
    approver.require_auth();
    require_admin(e, approver);
    extend_instance_ttl(e);

    let mut proposal: ComplianceRegistryProposal = e
        .storage()
        .instance()
        .get(&DataKey::ComplianceRegistryProposal)
        .expect("no active compliance registry proposal");

    // An expired proposal authorizes nothing: refuse the approval before it is
    // recorded rather than collecting consent for a closed window.
    if e.ledger().timestamp() > proposal.expires_at {
        panic!("registry change proposal expired");
    }

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);
    governance::require_proposal_hash(
        proposal_hash,
        &governance::compliance_registry_proposal_hash(e, &proposal),
    );

    if has_approved(&proposal.approvals, approver) {
        panic!("already approved this proposal");
    }

    proposal.approvals.push_back(approver.clone());
    e.storage()
        .instance()
        .set(&DataKey::ComplianceRegistryProposal, &proposal);

    event::compliance_registry_proposal_approved(e, approver, proposal.approvals.len());
}

pub fn cancel_registry_change(e: &Env, caller: &Address) {
    caller.require_auth();
    require_admin(e, caller);
    extend_instance_ttl(e);

    let proposal: ComplianceRegistryProposal = e
        .storage()
        .instance()
        .get(&DataKey::ComplianceRegistryProposal)
        .expect("no active compliance registry proposal");

    if proposal.proposer != *caller {
        panic!("only the proposer can cancel");
    }

    e.storage()
        .instance()
        .remove(&DataKey::ComplianceRegistryProposal);
    event::compliance_registry_proposal_cancelled(e, caller);
}

pub fn get_registry_proposal(e: &Env) -> Option<ComplianceRegistryProposal> {
    active_proposal(e)
}

/// Apply an approved registry change inside its window.
///
/// The caller re-states the digest they reviewed; the contract recomputes it
/// from the stored proposal. Approval count, committee generation, threshold
/// snapshot, timelock, expiry and the target precondition (still different from
/// the configured registry, still readable) are all revalidated here,
/// immediately before the address is replaced.
pub fn execute_registry_change(e: &Env, caller: &Address, proposal_hash: &BytesN<32>) {
    caller.require_auth();
    require_admin(e, caller);
    extend_instance_ttl(e);

    let proposal: ComplianceRegistryProposal = e
        .storage()
        .instance()
        .get(&DataKey::ComplianceRegistryProposal)
        .expect("no active compliance registry proposal");

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);
    governance::require_proposal_hash(
        proposal_hash,
        &governance::compliance_registry_proposal_hash(e, &proposal),
    );

    if proposal.approvals.len() < proposal.threshold_snapshot {
        panic!("insufficient approvals to execute");
    }

    let now = e.ledger().timestamp();
    if now < proposal.execute_after {
        panic!("registry change timelock not elapsed");
    }
    if now > proposal.expires_at {
        panic!("registry change proposal expired");
    }

    // Re-check the target against current state before applying: it may have
    // become the configured registry while the proposal was open, or stopped
    // answering.
    if read_registry(e).as_ref() == Some(&proposal.new_registry) {
        panic!("registry address is unchanged");
    }
    require_readable_registry(e, &proposal.new_registry);

    let old_registry = read_registry(e);
    write_registry(e, &proposal.new_registry);

    event::compliance_registry_changed(
        e,
        &old_registry,
        &proposal.new_registry,
        &proposal.approvals,
    );

    e.storage()
        .instance()
        .remove(&DataKey::ComplianceRegistryProposal);
}
