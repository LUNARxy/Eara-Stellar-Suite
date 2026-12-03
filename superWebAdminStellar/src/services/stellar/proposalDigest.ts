/**
 * Canonical governance proposal digests.
 *
 * Mirrors `stellar_contracts/contracts/lunarxy-token/src/governance.rs`
 * byte-for-byte. The console displays this digest and signs it with the
 * approval, and the contract recomputes the same value from stored state and
 * refuses the approval when it does not match. Any drift between the two
 * implementations is therefore fail-closed: the approval is rejected instead of
 * being applied to a proposal nobody reviewed.
 *
 * Layout (every value is XDR-encoded, so the concatenation is unambiguous):
 *
 *   sha256( "LXY-GOV" | layout_version:u8 | kind:u8 | body... )
 *
 *   | kind          | id | body                                                  |
 *   |---------------|----|-------------------------------------------------------|
 *   | upgrade       | 1  | wasm_hash BytesN<32>                                  |
 *   | admin         | 2  | action u32 (1 add, 2 remove), target Address          |
 *   | threshold     | 3  | new_threshold u32                                     |
 *   | unpause       | 4  | —                                                     |
 *   | freeze        | 5  | action u32 (1 freeze, 2 unfreeze), target Address     |
 *   | seizure       | 6  | target Address, destination Address, amount i128      |
 *   | payment_token | 7  | action u32 (1 add, 2 remove), token Address           |
 *   | signer_rotation | 8 | new_signer BytesN<32>                               |
 *   | recovery      | 9  | kind u32 (1 burn, 2 sweep), target Address, amount i128, execute_after u64, expires_at u64 |
 *   | compliance_registry | 10 | new_registry Address                          |
 *
 * Proposer and approvals are excluded: approvals are appended as the proposal
 * advances, so the digest must stay stable across them.
 *
 * The window fields are bound only for recovery (kind 9). They are set once at
 * proposal time and never mutated, but they decide whether the action can ever
 * execute, so an approval has to cover them. The other kinds keep their body
 * unchanged: kinds 1-8 and 10 are byte-for-byte stable, and the registry
 * revalidates its window at execution instead of binding it.
 */
import { Address, hash as sha256, nativeToScVal, xdr } from '@stellar/stellar-sdk'

export type ProposalKind =
  | 'upgrade'
  | 'admin'
  | 'threshold'
  | 'unpause'
  | 'freeze'
  | 'seizure'
  | 'payment_token'
  | 'signer_rotation'
  | 'recovery'
  | 'compliance_registry'

export type ProposalDigestInput =
  | { kind: 'upgrade'; wasmHash: string }
  | { kind: 'admin'; action: 'add' | 'remove'; target: string }
  | { kind: 'threshold'; newThreshold: number }
  | { kind: 'unpause' }
  | { kind: 'freeze'; action: 'freeze' | 'unfreeze'; target: string }
  | { kind: 'seizure'; target: string; destination: string; amount: string }
  | { kind: 'payment_token'; action: 'add' | 'remove'; token: string }
  | { kind: 'signer_rotation'; newSigner: string }
  | {
      kind: 'recovery'
      recoveryKind: 'burn' | 'sweep'
      target: string
      amount: string
      /** Unix seconds; part of the digest the approver signs. */
      executeAfter: number
      /** Unix seconds; part of the digest the approver signs. */
      expiresAt: number
    }
  | { kind: 'compliance_registry'; newRegistry: string }

/** ASCII domain separator; must match `governance::DOMAIN`. */
const DOMAIN = 'LXY-GOV'

/** Layout version; must match `governance::LAYOUT_VERSION`. */
const LAYOUT_VERSION = 1

/** Kind bytes; must match the `governance::KIND_*` constants. */
const KIND_ID: Record<ProposalKind, number> = {
  upgrade: 1,
  admin: 2,
  threshold: 3,
  unpause: 4,
  freeze: 5,
  seizure: 6,
  payment_token: 7,
  signer_rotation: 8,
  recovery: 9,
  compliance_registry: 10,
}

const ACTION_ID = { add: 1, remove: 2 } as const
const FREEZE_ACTION_ID = { freeze: 1, unfreeze: 2 } as const
const RECOVERY_KIND_ID = { burn: 1, sweep: 2 } as const

export const PROPOSAL_KIND_LABEL: Record<ProposalKind, string> = {
  upgrade: 'Contract upgrade',
  admin: 'Admin set change',
  threshold: 'Threshold change',
  unpause: 'Unpause',
  freeze: 'Freeze / unfreeze',
  seizure: 'Seizure',
  payment_token: 'Payment token allowlist',
  signer_rotation: 'Signer key rotation',
  recovery: 'Recovery (burn / sweep)',
  compliance_registry: 'Compliance registry',
}

function encodeAddress(address: string): Buffer {
  return new Address(address).toScVal().toXDR()
}

function encodeU32(value: number): Buffer {
  return xdr.ScVal.scvU32(value >>> 0).toXDR()
}

function encodeU64(value: number): Buffer {
  return nativeToScVal(BigInt(value), { type: 'u64' }).toXDR()
}

function encodeI128(value: string): Buffer {
  return nativeToScVal(BigInt(value), { type: 'i128' }).toXDR()
}

function encodeBytes32Hex(hex: string): Buffer {
  const clean = hex.replace(/^0x/, '').toLowerCase()
  if (!/^[0-9a-f]{64}$/.test(clean)) {
    throw new Error('Expected a 32-byte value as 64 hex characters')
  }
  return xdr.ScVal.scvBytes(Buffer.from(clean, 'hex')).toXDR()
}

/** Unhashed byte string the contract hashes. Exported for the parity tests. */
export function buildProposalDigestPreimage(input: ProposalDigestInput): Buffer {
  const parts: Buffer[] = [
    Buffer.from(DOMAIN, 'ascii'),
    Buffer.from([LAYOUT_VERSION, KIND_ID[input.kind]]),
  ]

  switch (input.kind) {
    case 'upgrade':
      parts.push(encodeBytes32Hex(input.wasmHash))
      break
    case 'admin':
      parts.push(encodeU32(ACTION_ID[input.action]), encodeAddress(input.target))
      break
    case 'threshold':
      parts.push(encodeU32(input.newThreshold))
      break
    case 'unpause':
      break
    case 'freeze':
      parts.push(encodeU32(FREEZE_ACTION_ID[input.action]), encodeAddress(input.target))
      break
    case 'seizure':
      parts.push(
        encodeAddress(input.target),
        encodeAddress(input.destination),
        encodeI128(input.amount),
      )
      break
    case 'payment_token':
      parts.push(encodeU32(ACTION_ID[input.action]), encodeAddress(input.token))
      break
    case 'signer_rotation':
      parts.push(encodeBytes32Hex(input.newSigner))
      break
    case 'recovery':
      parts.push(
        encodeU32(RECOVERY_KIND_ID[input.recoveryKind]),
        encodeAddress(input.target),
        encodeI128(input.amount),
        encodeU64(input.executeAfter),
        encodeU64(input.expiresAt),
      )
      break
    case 'compliance_registry':
      parts.push(encodeAddress(input.newRegistry))
      break
  }

  return Buffer.concat(parts)
}

/** Lower-case hex SHA-256 digest of a proposal, exactly as the contract computes it. */
export function computeProposalDigest(input: ProposalDigestInput): string {
  return sha256(buildProposalDigestPreimage(input)).toString('hex')
}
