//! Canonical proposal digests for the Compliant-ID registry.
//!
//! Every approval and execution entry point takes the digest of the proposal
//! the signer reviewed. The contract recomputes it from stored state and
//! refuses the call when the two differ, so an approval can never land on a
//! proposal whose content changed after it was displayed.
//!
//! Layout — every value is XDR-encoded, so the concatenation is unambiguous:
//!
//! ```text
//! sha256( "CID-GOV" | layout_version:u8 | kind:u8 | body... )
//! ```
//!
//! | kind | id | body                                             |
//! |------|----|--------------------------------------------------|
//! | admin    | 1 | action `u32` (1 add, 2 remove), target `Address` |
//! | pause    | 2 | action `u32` (1 pause, 2 unpause)                |
//! | upgrade  | 3 | wasm_hash `BytesN<32>`                           |
//! | rotation | 4 | old_admin `Address`, new_admin `Address`         |
//! | issuer   | 5 | action `u32` (1 add, 2 remove), issuer `Address` |
//!
//! Proposer, approvals, `execute_after` and `expires_at` are deliberately
//! excluded: approvals are appended as the proposal advances and the windows
//! are derived at proposal time, so the digest must stay stable across them.
//! The domain separator plus the kind byte keep digests of different proposal
//! families from ever colliding.
//!
//! A governance console that builds these digests off-chain MUST reproduce this
//! layout byte-for-byte; a mismatch fails closed because the contract rejects
//! the approval instead of accepting a stale one.

use soroban_sdk::xdr::ToXdr;
use soroban_sdk::{Address, Bytes, BytesN, Env, IntoVal, Val};

use crate::storage_types::{AdminAction, CompliantIdError, IssuerAction, PauseAction};

const DOMAIN: &[u8] = b"CID-GOV";

/// Bump whenever the field order or the encoding of any body changes.
pub const LAYOUT_VERSION: u8 = 1;

pub const KIND_ADMIN: u8 = 1;
pub const KIND_PAUSE: u8 = 2;
pub const KIND_UPGRADE: u8 = 3;
pub const KIND_ROTATION: u8 = 4;
pub const KIND_ISSUER: u8 = 5;

const ACTION_ADD: u32 = 1;
const ACTION_REMOVE: u32 = 2;
const PAUSE_ACTION_PAUSE: u32 = 1;
const PAUSE_ACTION_UNPAUSE: u32 = 2;

fn buffer(e: &Env, kind: u8) -> Bytes {
    let mut buf = Bytes::from_slice(e, DOMAIN);
    buf.push_back(LAYOUT_VERSION);
    buf.push_back(kind);
    buf
}

fn push<T: IntoVal<Env, Val>>(e: &Env, buf: &mut Bytes, value: T) {
    buf.append(&value.to_xdr(e));
}

fn finish(e: &Env, buf: &Bytes) -> BytesN<32> {
    e.crypto().sha256(buf).to_bytes()
}

fn admin_tag(action: &AdminAction) -> u32 {
    match action {
        AdminAction::Add => ACTION_ADD,
        AdminAction::Remove => ACTION_REMOVE,
    }
}

fn pause_tag(action: &PauseAction) -> u32 {
    match action {
        PauseAction::Pause => PAUSE_ACTION_PAUSE,
        PauseAction::Unpause => PAUSE_ACTION_UNPAUSE,
    }
}

fn issuer_tag(action: &IssuerAction) -> u32 {
    match action {
        IssuerAction::Add => ACTION_ADD,
        IssuerAction::Remove => ACTION_REMOVE,
    }
}

// ============================================================
// Body builders
// ============================================================

pub fn admin_hash(e: &Env, action: &AdminAction, target: &Address) -> BytesN<32> {
    let mut buf = buffer(e, KIND_ADMIN);
    push(e, &mut buf, admin_tag(action));
    push(e, &mut buf, target.clone());
    finish(e, &buf)
}

pub fn pause_hash(e: &Env, action: &PauseAction) -> BytesN<32> {
    let mut buf = buffer(e, KIND_PAUSE);
    push(e, &mut buf, pause_tag(action));
    finish(e, &buf)
}

pub fn upgrade_hash(e: &Env, wasm_hash: &BytesN<32>) -> BytesN<32> {
    let mut buf = buffer(e, KIND_UPGRADE);
    push(e, &mut buf, wasm_hash.clone());
    finish(e, &buf)
}

pub fn rotation_hash(e: &Env, old_admin: &Address, new_admin: &Address) -> BytesN<32> {
    let mut buf = buffer(e, KIND_ROTATION);
    push(e, &mut buf, old_admin.clone());
    push(e, &mut buf, new_admin.clone());
    finish(e, &buf)
}

pub fn issuer_hash(e: &Env, action: &IssuerAction, issuer: &Address) -> BytesN<32> {
    let mut buf = buffer(e, KIND_ISSUER);
    push(e, &mut buf, issuer_tag(action));
    push(e, &mut buf, issuer.clone());
    finish(e, &buf)
}

// ============================================================
// Digest of a stored proposal
// ============================================================

pub fn admin_proposal_hash(e: &Env, action: &AdminAction, target: &Address) -> BytesN<32> {
    admin_hash(e, action, target)
}

pub fn pause_proposal_hash(e: &Env, action: &PauseAction) -> BytesN<32> {
    pause_hash(e, action)
}

pub fn upgrade_proposal_hash(e: &Env, wasm_hash: &BytesN<32>) -> BytesN<32> {
    upgrade_hash(e, wasm_hash)
}

pub fn rotation_proposal_hash(e: &Env, old_admin: &Address, new_admin: &Address) -> BytesN<32> {
    rotation_hash(e, old_admin, new_admin)
}

pub fn issuer_proposal_hash(e: &Env, action: &IssuerAction, issuer: &Address) -> BytesN<32> {
    issuer_hash(e, action, issuer)
}

/// Fail closed when the approver signed a digest that no longer describes the
/// stored proposal.
pub fn require_proposal_hash(
    reviewed: &BytesN<32>,
    current: &BytesN<32>,
) -> Result<(), CompliantIdError> {
    if reviewed != current {
        return Err(CompliantIdError::ProposalHashMismatch);
    }
    Ok(())
}
