//! Signer-key rotation as a timelocked M-of-N proposal.
//!
//! The signer key authorizes every `user_mint` / `user_mint_with_token`
//! signature, so replacing it is as powerful as minting: a single
//! administrator must not be able to do it. A rotation is proposed by one
//! administrator, approved until the threshold, and then executed explicitly
//! inside `[execute_after, expires_at]`, where the old and new keys, the
//! proposal digest, the approvals and the effective time are emitted in a
//! `signer_key_rotated` event.

use curve25519_dalek::edwards::CompressedEdwardsY;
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

/// `p = 2^255 - 19`, the Ed25519 field prime, little-endian.
///
/// A compressed point encodes `y` in the low 255 bits; a `y` at or above `p`
/// is a non-canonical encoding that a permissive verifier would still accept
/// as the reduced value.
const ED25519_FIELD_PRIME_LE: [u8; 32] = [
    0xed, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
    0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x7f,
];

/// Whether the 255-bit `y` carried by `bytes` is below the field prime.
///
/// The sign of `x` lives in bit 255, so it is masked off before the
/// little-endian comparison. The canonical encodings are exactly those with
/// `y < p`; `p .. 2^255 - 1` alias `0 .. 18` and are rejected here.
fn is_canonical_y(bytes: &[u8; 32]) -> bool {
    let mut y = *bytes;
    y[31] &= 0x7f;
    let mut i = 32;
    while i > 0 {
        i -= 1;
        if y[i] != ED25519_FIELD_PRIME_LE[i] {
            return y[i] < ED25519_FIELD_PRIME_LE[i];
        }
    }
    // y == p, which is not a field element.
    false
}

/// Validate a signer key as an Ed25519 public key, on-chain (D-09).
///
/// A key is accepted only when it is:
///
/// 1. not the all-zero value (the fast reject kept from the original check);
/// 2. canonically encoded, i.e. its `y` coordinate is below `p`;
/// 3. the decompression of an actual curve point, and not a point of small
///    order (1, 2, 4 or 8).
///
/// The all-zero value is itself a valid point of order 4, which is why the
/// explicit check is not redundant with (3): it keeps the cheapest refusal
/// first, and it still holds if the curve backend is ever swapped.
///
/// The host only uses the key when it verifies a signature, and standard
/// Ed25519 verification accepts any point that decompresses, including the
/// small-order ones. This check is therefore the only place a malformed key is
/// refused. It runs at construction, when a rotation is proposed and again when
/// it executes, so neither the constructor nor a proposal can install a key the
/// current code would reject.
pub(crate) fn validate_signer_key(key: &BytesN<32>) {
    let bytes = key.to_array();
    if bytes == [0u8; 32] {
        panic!("invalid signer key");
    }
    if !is_canonical_y(&bytes) {
        panic!("invalid signer key");
    }
    let valid_point = CompressedEdwardsY(bytes)
        .decompress()
        .map(|point| !point.is_small_order())
        .unwrap_or(false);
    if !valid_point {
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
