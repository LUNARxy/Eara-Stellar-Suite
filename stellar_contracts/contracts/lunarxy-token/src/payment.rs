//! On-chain payment-token allowlist, maintained through M-of-N proposals.
//!
//! `user_mint_with_token` accepts payment only in tokens on this list, so a
//! substituted or malicious token contract cannot be used to fake a payment.
//! The constructor may seed the list (an empty list is valid: the contract then
//! supports fiat-only issuance until a token is allowlisted), and every later
//! change needs the configured threshold of administrators to approve the same
//! proposal.

use soroban_sdk::{Address, BytesN, Env, Vec};

use crate::admin::{
    extend_instance_ttl, read_governance_epoch, read_threshold, require_admin,
    require_committee_current,
};
use crate::event;
use crate::governance;
use crate::storage_types::{DataKey, PaymentTokenAction, PaymentTokenProposal};

pub fn read_payment_tokens(e: &Env) -> Vec<Address> {
    e.storage()
        .instance()
        .get(&DataKey::PaymentTokens)
        .unwrap_or_else(|| Vec::new(e))
}

pub fn is_allowed_payment_token(e: &Env, token: &Address) -> bool {
    read_payment_tokens(e).contains(token)
}

pub fn require_allowed_payment_token(e: &Env, token: &Address) {
    if !is_allowed_payment_token(e, token) {
        panic!("payment token not allowed");
    }
}

/// Reject a constructor-supplied allowlist that could never be used safely:
/// a duplicate entry (the removal path would leave an ambiguous list) and the
/// token's own address (it is not a payment asset, and paying itself would be
/// a no-op that fakes the treasury delta). An empty list is accepted: a token
/// deployed for fiat-only purchases has no allowlisted asset until the
/// committee adds one.
pub(crate) fn validate_payment_tokens(e: &Env, tokens: &Vec<Address>) {
    let self_address = e.current_contract_address();
    for i in 0..tokens.len() {
        let token = tokens.get(i).unwrap();
        if token == self_address {
            panic!("payment token cannot be the token contract");
        }
        for j in (i + 1)..tokens.len() {
            if tokens.get(j).unwrap() == token {
                panic!("duplicate payment token");
            }
        }
    }
}

pub(crate) fn write_payment_tokens(e: &Env, tokens: &Vec<Address>) {
    e.storage().instance().set(&DataKey::PaymentTokens, tokens);
    extend_instance_ttl(e);
}

fn has_approved(approvals: &Vec<Address>, addr: &Address) -> bool {
    approvals.contains(addr)
}

fn active_proposal(e: &Env) -> Option<PaymentTokenProposal> {
    e.storage()
        .instance()
        .get::<DataKey, PaymentTokenProposal>(&DataKey::PaymentTokenProposal)
}

// ============================================================
// Proposals
// ============================================================

pub fn propose_add_payment_token(e: &Env, proposer: &Address, token: &Address) {
    proposer.require_auth();
    require_admin(e, proposer);
    extend_instance_ttl(e);

    if is_allowed_payment_token(e, token) {
        panic!("payment token is already allowed");
    }
    if active_proposal(e).is_some() {
        panic!("a payment token proposal is already active");
    }

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = PaymentTokenProposal {
        action: PaymentTokenAction::Add,
        token: token.clone(),
        proposer: proposer.clone(),
        approvals,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::PaymentTokenProposal, &proposal);

    event::payment_token_proposal_created(e, proposer, token, "add");

    maybe_execute_payment_token_proposal(e);
}

pub fn propose_remove_payment_token(e: &Env, proposer: &Address, token: &Address) {
    proposer.require_auth();
    require_admin(e, proposer);
    extend_instance_ttl(e);

    if !is_allowed_payment_token(e, token) {
        panic!("payment token is not allowed");
    }
    if active_proposal(e).is_some() {
        panic!("a payment token proposal is already active");
    }

    let mut approvals = Vec::new(e);
    approvals.push_back(proposer.clone());

    let proposal = PaymentTokenProposal {
        action: PaymentTokenAction::Remove,
        token: token.clone(),
        proposer: proposer.clone(),
        approvals,
        threshold_snapshot: read_threshold(e),
        committee_epoch: read_governance_epoch(e),
    };

    e.storage()
        .instance()
        .set(&DataKey::PaymentTokenProposal, &proposal);

    event::payment_token_proposal_created(e, proposer, token, "remove");

    maybe_execute_payment_token_proposal(e);
}

pub fn approve_payment_token_proposal(e: &Env, approver: &Address, proposal_hash: &BytesN<32>) {
    approver.require_auth();
    require_admin(e, approver);
    extend_instance_ttl(e);

    let mut proposal: PaymentTokenProposal = e
        .storage()
        .instance()
        .get(&DataKey::PaymentTokenProposal)
        .expect("no active payment token proposal");

    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);
    governance::require_proposal_hash(
        proposal_hash,
        &governance::payment_token_proposal_hash(e, &proposal),
    );

    if has_approved(&proposal.approvals, approver) {
        panic!("already approved this proposal");
    }

    proposal.approvals.push_back(approver.clone());
    e.storage()
        .instance()
        .set(&DataKey::PaymentTokenProposal, &proposal);

    event::payment_token_proposal_approved(e, approver, proposal.approvals.len());

    maybe_execute_payment_token_proposal(e);
}

pub fn cancel_payment_token_proposal(e: &Env, caller: &Address) {
    caller.require_auth();
    require_admin(e, caller);
    extend_instance_ttl(e);

    let proposal: PaymentTokenProposal = e
        .storage()
        .instance()
        .get(&DataKey::PaymentTokenProposal)
        .expect("no active payment token proposal");

    if proposal.proposer != *caller {
        panic!("only the proposer can cancel");
    }

    e.storage()
        .instance()
        .remove(&DataKey::PaymentTokenProposal);
    event::payment_token_proposal_cancelled(e, caller);
}

pub fn get_payment_token_proposal(e: &Env) -> Option<PaymentTokenProposal> {
    active_proposal(e)
}

fn maybe_execute_payment_token_proposal(e: &Env) {
    let proposal: PaymentTokenProposal = match active_proposal(e) {
        Some(p) => p,
        None => return,
    };

    if proposal.approvals.len() < proposal.threshold_snapshot {
        return;
    }
    require_committee_current(e, proposal.committee_epoch, proposal.threshold_snapshot);

    let mut tokens = read_payment_tokens(e);
    match proposal.action {
        PaymentTokenAction::Add => {
            if tokens.contains(&proposal.token) {
                panic!("payment token is already allowed");
            }
            tokens.push_back(proposal.token.clone());
            event::payment_token_allowed(e, &proposal.token, &proposal.approvals);
        }
        PaymentTokenAction::Remove => {
            if !tokens.contains(&proposal.token) {
                panic!("payment token is not allowed");
            }
            let mut remaining = Vec::new(e);
            for i in 0..tokens.len() {
                let token = tokens.get(i).unwrap();
                if token != proposal.token {
                    remaining.push_back(token);
                }
            }
            tokens = remaining;
            event::payment_token_removed(e, &proposal.token, &proposal.approvals);
        }
    }
    write_payment_tokens(e, &tokens);

    e.storage()
        .instance()
        .remove(&DataKey::PaymentTokenProposal);
}
