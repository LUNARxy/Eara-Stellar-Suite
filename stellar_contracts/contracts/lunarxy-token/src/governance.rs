//! Canonical proposal digests.
//!
//! Every approval entry point takes the digest of the proposal the approver
//! reviewed. The contract recomputes the same digest from stored state and
//! refuses the approval when the two differ, so an approval can never land on a
//! proposal whose content changed after it was displayed.
//!
//! The digest is recomputed from the stored fields instead of being persisted,
//! which keeps the storage layout of the proposals untouched: there is no
//! mutation path for an active proposal, so the recomputed value is the value
//! an approver saw.
//!
//! Layout — every value is XDR-encoded, so the concatenation is unambiguous:
//!
//! ```text
//! sha256( "LXY-GOV" | layout_version:u8 | kind:u8 | body... )
//! ```
//!
//! | kind | id | body                                                     |
//! |------|----|----------------------------------------------------------|
//! | upgrade       | 1 | wasm_hash `BytesN<32>`                          |
//! | admin         | 2 | action `u32` (1 add, 2 remove), target `Address` |
//! | threshold     | 3 | new_threshold `u32`                             |
//! | unpause       | 4 | —                                               |
//! | freeze        | 5 | action `u32` (1 freeze, 2 unfreeze), target `Address` |
//! | seizure       | 6 | target `Address`, destination `Address`, amount `i128` |
//! | payment token | 7 | action `u32` (1 add, 2 remove), token `Address`   |
//! | signer rotation | 8 | new_signer `BytesN<32>`                         |
//! | recovery      | 9 | kind `u32` (1 burn, 2 sweep), target `Address`, amount `i128`, execute_after `u64`, expires_at `u64` |
//! | compliance registry | 10 | new_registry `Address`                    |
//!
//! Proposer and approvals are deliberately excluded: approvals are appended as
//! the proposal advances, and the digest must stay stable across them. The
//! domain separator plus the kind byte keep digests of different proposal
//! families from ever colliding.
//!
//! `LAYOUT_VERSION` stays `1` even though the kind-9 body gained its two
//! trailing `u64` fields: it is a single shared byte, and bumping it would
//! change every digest, including a pending signer rotation (kind 8) whose
//! approvals are already being collected. Kinds 1-8 and 10 are byte-for-byte
//! unchanged here, so an open rotation keeps its digest; only kind 9
//! (recovery) is new, and no deployment has approved one under the old body.
//!
//! The frontend reproduces this layout byte-for-byte
//! (`superWebAdminStellar/src/services/stellar/proposalDigest.ts`) and the
//! contract tests pin the golden digests, so any divergence fails closed: the
//! contract rejects the approval instead of accepting a stale one.

use soroban_sdk::xdr::ToXdr;
use soroban_sdk::{Address, Bytes, BytesN, Env, IntoVal, Val};

use crate::storage_types::{
    AdminAction, AdminProposal, ComplianceRegistryProposal, FreezeAction, FreezeProposal,
    PaymentTokenAction, PaymentTokenProposal, RecoveryKind, RecoveryProposal, SeizureProposal,
    SignerRotationProposal, ThresholdProposal, UpgradeProposal,
};

const DOMAIN: &[u8] = b"LXY-GOV";

/// Bump whenever the field order or the encoding of any body changes.
pub const LAYOUT_VERSION: u8 = 1;

pub const KIND_UPGRADE: u8 = 1;
pub const KIND_ADMIN: u8 = 2;
pub const KIND_THRESHOLD: u8 = 3;
pub const KIND_UNPAUSE: u8 = 4;
pub const KIND_FREEZE: u8 = 5;
pub const KIND_SEIZURE: u8 = 6;
pub const KIND_PAYMENT_TOKEN: u8 = 7;
pub const KIND_SIGNER_ROTATION: u8 = 8;
pub const KIND_RECOVERY: u8 = 9;
pub const KIND_COMPLIANCE_REGISTRY: u8 = 10;

const ACTION_ADD: u32 = 1;
const ACTION_REMOVE: u32 = 2;
const FREEZE_ACTION_FREEZE: u32 = 1;
const FREEZE_ACTION_UNFREEZE: u32 = 2;
const RECOVERY_KIND_BURN: u32 = 1;
const RECOVERY_KIND_SWEEP: u32 = 2;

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

fn action_tag(action: &AdminAction) -> u32 {
    match action {
        AdminAction::Add => ACTION_ADD,
        AdminAction::Remove => ACTION_REMOVE,
    }
}

fn freeze_tag(action: &FreezeAction) -> u32 {
    match action {
        FreezeAction::Freeze => FREEZE_ACTION_FREEZE,
        FreezeAction::Unfreeze => FREEZE_ACTION_UNFREEZE,
    }
}

fn payment_token_tag(action: &PaymentTokenAction) -> u32 {
    match action {
        PaymentTokenAction::Add => ACTION_ADD,
        PaymentTokenAction::Remove => ACTION_REMOVE,
    }
}

// ============================================================
// Body builders
// ============================================================

pub fn upgrade_hash(e: &Env, wasm_hash: &BytesN<32>) -> BytesN<32> {
    let mut buf = buffer(e, KIND_UPGRADE);
    push(e, &mut buf, wasm_hash.clone());
    finish(e, &buf)
}

pub fn admin_hash(e: &Env, action: &AdminAction, target: &Address) -> BytesN<32> {
    let mut buf = buffer(e, KIND_ADMIN);
    push(e, &mut buf, action_tag(action));
    push(e, &mut buf, target.clone());
    finish(e, &buf)
}

pub fn threshold_hash(e: &Env, new_threshold: u32) -> BytesN<32> {
    let mut buf = buffer(e, KIND_THRESHOLD);
    push(e, &mut buf, new_threshold);
    finish(e, &buf)
}

pub fn unpause_hash(e: &Env) -> BytesN<32> {
    let buf = buffer(e, KIND_UNPAUSE);
    finish(e, &buf)
}

pub fn freeze_hash(e: &Env, action: &FreezeAction, target: &Address) -> BytesN<32> {
    let mut buf = buffer(e, KIND_FREEZE);
    push(e, &mut buf, freeze_tag(action));
    push(e, &mut buf, target.clone());
    finish(e, &buf)
}

pub fn seizure_hash(e: &Env, target: &Address, destination: &Address, amount: i128) -> BytesN<32> {
    let mut buf = buffer(e, KIND_SEIZURE);
    push(e, &mut buf, target.clone());
    push(e, &mut buf, destination.clone());
    push(e, &mut buf, amount);
    finish(e, &buf)
}

pub fn payment_token_hash(e: &Env, action: &PaymentTokenAction, token: &Address) -> BytesN<32> {
    let mut buf = buffer(e, KIND_PAYMENT_TOKEN);
    push(e, &mut buf, payment_token_tag(action));
    push(e, &mut buf, token.clone());
    finish(e, &buf)
}

pub fn signer_rotation_hash(e: &Env, new_signer: &BytesN<32>) -> BytesN<32> {
    let mut buf = buffer(e, KIND_SIGNER_ROTATION);
    push(e, &mut buf, new_signer.clone());
    finish(e, &buf)
}

fn recovery_tag(kind: &RecoveryKind) -> u32 {
    match kind {
        RecoveryKind::Burn => RECOVERY_KIND_BURN,
        RecoveryKind::Sweep => RECOVERY_KIND_SWEEP,
    }
}

pub fn recovery_hash(
    e: &Env,
    kind: &RecoveryKind,
    target: &Address,
    amount: i128,
    execute_after: u64,
    expires_at: u64,
) -> BytesN<32> {
    let mut buf = buffer(e, KIND_RECOVERY);
    push(e, &mut buf, recovery_tag(kind));
    push(e, &mut buf, target.clone());
    push(e, &mut buf, amount);
    push(e, &mut buf, execute_after);
    push(e, &mut buf, expires_at);
    finish(e, &buf)
}

pub fn compliance_registry_hash(e: &Env, new_registry: &Address) -> BytesN<32> {
    let mut buf = buffer(e, KIND_COMPLIANCE_REGISTRY);
    push(e, &mut buf, new_registry.clone());
    finish(e, &buf)
}

// ============================================================
// Digest of a stored proposal
// ============================================================

pub fn upgrade_proposal_hash(e: &Env, proposal: &UpgradeProposal) -> BytesN<32> {
    upgrade_hash(e, &proposal.wasm_hash)
}

pub fn admin_proposal_hash(e: &Env, proposal: &AdminProposal) -> BytesN<32> {
    admin_hash(e, &proposal.action, &proposal.target)
}

pub fn threshold_proposal_hash(e: &Env, proposal: &ThresholdProposal) -> BytesN<32> {
    threshold_hash(e, proposal.new_threshold)
}

pub fn unpause_proposal_hash(e: &Env) -> BytesN<32> {
    unpause_hash(e)
}

pub fn freeze_proposal_hash(e: &Env, proposal: &FreezeProposal) -> BytesN<32> {
    freeze_hash(e, &proposal.action, &proposal.target)
}

pub fn seizure_proposal_hash(e: &Env, proposal: &SeizureProposal) -> BytesN<32> {
    seizure_hash(e, &proposal.target, &proposal.destination, proposal.amount)
}

pub fn payment_token_proposal_hash(e: &Env, proposal: &PaymentTokenProposal) -> BytesN<32> {
    payment_token_hash(e, &proposal.action, &proposal.token)
}

pub fn signer_rotation_proposal_hash(e: &Env, proposal: &SignerRotationProposal) -> BytesN<32> {
    signer_rotation_hash(e, &proposal.new_signer)
}

pub fn recovery_proposal_hash(e: &Env, proposal: &RecoveryProposal) -> BytesN<32> {
    recovery_hash(
        e,
        &proposal.kind,
        &proposal.target,
        proposal.amount,
        proposal.execute_after,
        proposal.expires_at,
    )
}

pub fn compliance_registry_proposal_hash(
    e: &Env,
    proposal: &ComplianceRegistryProposal,
) -> BytesN<32> {
    compliance_registry_hash(e, &proposal.new_registry)
}

/// Fail closed when the approver signed a digest that no longer describes the
/// stored proposal.
pub fn require_proposal_hash(reviewed: &BytesN<32>, current: &BytesN<32>) {
    if reviewed != current {
        panic!("proposal hash mismatch");
    }
}
