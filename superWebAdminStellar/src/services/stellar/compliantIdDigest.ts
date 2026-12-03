/**
 * Canonical governance proposal digests for the Compliant-ID registry.
 *
 * Mirrors `stellar_contracts/contracts/compliant-id/src/governance.rs`
 * byte-for-byte. This is a DIFFERENT digest family from the LunarXY token
 * (`LXY-GOV`, see `proposalDigest.ts`): same idea, different domain separator
 * and different kind table, so the two must never share a helper.
 *
 * Layout (every value is XDR-encoded, so the concatenation is unambiguous):
 *
 *   sha256( "CID-GOV" | layout_version:u8 (1) | kind:u8 | body... )
 *
 *   | kind | id | body                                             |
 *   |------|----|--------------------------------------------------|
 *   | admin    | 1 | action u32 (1 add, 2 remove), target Address |
 *   | pause    | 2 | action u32 (1 pause, 2 unpause)              |
 *   | upgrade  | 3 | wasm_hash BytesN<32>                         |
 *   | rotation | 4 | old_admin Address, new_admin Address         |
 *   | issuer   | 5 | action u32 (1 add, 2 remove), issuer Address |
 *
 * Only the issuer family (kind 5) is exposed here because it is the only one
 * this console drives. Adding another kind means adding it to this file, its
 * golden vectors and the contract, together.
 *
 * Proposer, approvals, `execute_after` and `expires_at` are excluded: approvals
 * are appended as the proposal advances and the windows are set once at
 * proposal time, so the digest has to stay stable across them.
 *
 * A mismatch between this implementation and the contract fails closed: the
 * contract recomputes the digest from stored state and rejects the approval
 * (`ProposalHashMismatch`) instead of applying content nobody reviewed.
 */
import { Address, hash as sha256, xdr } from '@stellar/stellar-sdk'

/** The two members of the contract's `IssuerAction` enum. */
export type IssuerChangeAction = 'add' | 'remove'

export interface IssuerChangeDigestInput {
  action: IssuerChangeAction
  /** Stellar `G...` address of the trusted issuer being added or removed. */
  issuer: string
}

/** ASCII domain separator; must match `governance::DOMAIN`. */
const DOMAIN = 'CID-GOV'

/** Layout version; must match `governance::LAYOUT_VERSION`. */
const LAYOUT_VERSION = 1

/** Issuer kind byte; must match `governance::KIND_ISSUER`. */
const KIND_ISSUER = 5

/** Body action tags; must match the `ACTION_*` constants in `governance.rs`. */
const ACTION_ID: Record<IssuerChangeAction, number> = { add: 1, remove: 2 }

function encodeAddress(address: string): Buffer {
  return new Address(address).toScVal().toXDR()
}

function encodeU32(value: number): Buffer {
  return xdr.ScVal.scvU32(value >>> 0).toXDR()
}

/** Unhashed byte string the contract hashes. Exported for the parity tests. */
export function buildIssuerChangeDigestPreimage(input: IssuerChangeDigestInput): Buffer {
  return Buffer.concat([
    Buffer.from(DOMAIN, 'ascii'),
    Buffer.from([LAYOUT_VERSION, KIND_ISSUER]),
    encodeU32(ACTION_ID[input.action]),
    encodeAddress(input.issuer),
  ])
}

/** Lower-case hex SHA-256 digest of an issuer-change proposal. */
export function computeIssuerChangeDigest(input: IssuerChangeDigestInput): string {
  return sha256(buildIssuerChangeDigestPreimage(input)).toString('hex')
}
