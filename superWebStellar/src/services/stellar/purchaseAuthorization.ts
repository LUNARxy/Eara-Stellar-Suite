/**
 * Client-side binding for the self-service mint.
 *
 * The backend returns a signed `user_mint_with_token` authorization after it has
 * created a `crypto` order and consumed a single-use quote. The wallet must not
 * sign anything until the client has checked that the authorization really
 * matches the order the investor is looking at.
 *
 * The contract entry point takes nine arguments, in this exact order (see
 * `stellar_contracts/contracts/lunarxy-token/src/contract.rs`):
 *
 *   caller, amount, payment_token, treasury, total_payment,
 *   quote_id, nonce, expires_at, signature
 *
 * This module is dependency-free so the order and the comparison rules can be
 * unit-tested under plain Node, with no Freighter and no Soroban SDK.
 */

import type { StellarSignatureResponse } from './StellarTypes'

/** Argument order of `user_mint_with_token`, mirrored from the Rust contract. */
export const USER_MINT_WITH_TOKEN_ARGUMENTS = [
  'caller',
  'amount',
  'payment_token',
  'treasury',
  'total_payment',
  'quote_id',
  'nonce',
  'expires_at',
  'signature',
] as const

export type UserMintArgumentName = (typeof USER_MINT_WITH_TOKEN_ARGUMENTS)[number]

export type MintArgumentEncoding = 'address' | 'i128' | 'u64' | 'bytesN16' | 'bytesN64'

/** One argument, ready to be turned into an `xdr.ScVal` by the SDK layer. */
export interface MintArgument {
  name: UserMintArgumentName
  encoding: MintArgumentEncoding
  value: string
}

/** The order projection returned by `GET /buy_tokens/{order_id}`. */
export interface LocalPurchaseOrder {
  order_id: number | string
  amount: number | string
  total_payment: number | string
  payment_token: string
  treasury: string
  network: string
  wallet: string
}

/** What the client already knows before the backend signed anything. */
export interface PurchaseExpectation {
  /** LunarXY contract of the invest the investor opened. */
  contract: string
  /** Wallet currently connected to the app. */
  wallet: string
  /** Token amount the investor typed into the form. */
  amount: number | string
  /** Stellar network name selected by this build (`testnet`/`mainnet`). */
  network: string
  /** Clock override for tests. */
  nowMs?: number
}

/** A mismatch is reported by field name, never by echoing the value. */
export class MintAuthorizationError extends Error {
  readonly field: string

  constructor(field: string, message?: string) {
    super(message || `Mint authorization does not match the order (${field})`)
    this.name = 'MintAuthorizationError'
    this.field = field
  }
}

const ACCOUNT_ADDRESS = /^G[A-Z2-7]{55}$/
const CONTRACT_ADDRESS = /^C[A-Z2-7]{55}$/
const HEX_16_BYTES = /^[0-9a-fA-F]{32}$/
const HEX_32_BYTES = /^[0-9a-fA-F]{64}$/
const HEX_64_BYTES = /^[0-9a-fA-F]{128}$/

/** The network names the backend uses, keyed by the passphrase this app pays on. */
const NETWORK_NAMES: Record<string, string> = {
  'Test SDF Network ; September 2015': 'testnet',
  'Public Global Stellar Network ; September 2015': 'mainnet',
  'Test SDF Future Network ; October 2022': 'futurenet',
}

/** Map this build's passphrase to the name the order/signature must carry. */
export function networkNameFromPassphrase(passphrase: string): string | null {
  return NETWORK_NAMES[passphrase] || null
}

function text(value: unknown): string {
  return value === null || value === undefined ? '' : String(value).trim()
}

function hex(value: unknown): string {
  return text(value).replace(/^0x/i, '')
}

function integer(value: unknown, field: string): bigint {
  const raw = text(value)
  if (!/^\d+$/.test(raw)) {
    throw new MintAuthorizationError(field, `Mint authorization has an invalid ${field}`)
  }
  return BigInt(raw)
}

function same(field: string, ...values: unknown[]): void {
  const first = text(values[0])
  for (const value of values) {
    if (text(value) !== first) {
      throw new MintAuthorizationError(field)
    }
  }
}

/**
 * Build the nine call arguments in contract order.
 *
 * Throws when a field is missing or malformed; it never guesses a value.
 */
export function buildUserMintArguments(sig: StellarSignatureResponse): MintArgument[] {
  const amount = integer(sig.amount, 'amount')
  const totalPayment = integer(sig.total_payment ?? sig.payment_amount, 'total_payment')
  const nonce = integer(sig.nonce, 'nonce')
  const expiresAt = integer(sig.expires_at, 'expires_at')

  const caller = text(sig.caller)
  const paymentToken = text(sig.payment_token)
  const treasury = text(sig.treasury)
  const quoteId = hex(sig.quote_id)
  const signature = hex(sig.signature)

  if (!ACCOUNT_ADDRESS.test(caller)) {
    throw new MintAuthorizationError('caller')
  }
  if (!CONTRACT_ADDRESS.test(paymentToken)) {
    throw new MintAuthorizationError('payment_token')
  }
  if (!ACCOUNT_ADDRESS.test(treasury)) {
    throw new MintAuthorizationError('treasury')
  }
  if (!HEX_16_BYTES.test(quoteId)) {
    throw new MintAuthorizationError('quote_id')
  }
  if (!HEX_64_BYTES.test(signature)) {
    throw new MintAuthorizationError('signature')
  }

  return [
    { name: 'caller', encoding: 'address', value: caller },
    { name: 'amount', encoding: 'i128', value: amount.toString() },
    { name: 'payment_token', encoding: 'address', value: paymentToken },
    { name: 'treasury', encoding: 'address', value: treasury },
    { name: 'total_payment', encoding: 'i128', value: totalPayment.toString() },
    { name: 'quote_id', encoding: 'bytesN16', value: quoteId },
    { name: 'nonce', encoding: 'u64', value: nonce.toString() },
    { name: 'expires_at', encoding: 'u64', value: expiresAt.toString() },
    { name: 'signature', encoding: 'bytesN64', value: signature },
  ]
}

/**
 * Refuse a signature that does not match the order and the displayed purchase.
 *
 * The payment token and treasury are pinned by the backend signature and, on
 * chain, by the contract that verifies it; the client compares them with the
 * order projection it just read. `quote_id` is bound in the signed preimage and
 * has no counterpart in the order payload, so its format is checked here and
 * the contract enforces its uniqueness and expiry.
 */
export function assertSignatureMatchesOrder(
  sig: StellarSignatureResponse,
  order: LocalPurchaseOrder,
  expected: PurchaseExpectation,
): void {
  if (text(sig.function) !== 'user_mint_with_token') {
    throw new MintAuthorizationError('function')
  }
  same('order_id', sig.order_id, order.order_id)
  same('contract', sig.contract, expected.contract)
  same('caller', sig.caller, order.wallet, expected.wallet)

  const sigAmount = integer(sig.amount, 'amount')
  if (sigAmount !== integer(order.amount, 'amount') || sigAmount !== integer(expected.amount, 'amount')) {
    throw new MintAuthorizationError('amount')
  }

  const sigTotal = integer(sig.total_payment, 'total_payment')
  if (
    sigTotal !== integer(order.total_payment, 'total_payment') ||
    sigTotal !== integer(sig.payment_amount, 'total_payment')
  ) {
    throw new MintAuthorizationError('total_payment')
  }

  same('treasury', sig.treasury, order.treasury)
  same('network', sig.network, order.network, expected.network)

  const orderPaymentToken = text(order.payment_token)
  if (orderPaymentToken === 'native') {
    // Native XLM has no address of its own: the order stores the marker and the
    // backend resolves the SAC address, which the signature must carry.
    if (!CONTRACT_ADDRESS.test(text(sig.payment_token))) {
      throw new MintAuthorizationError('payment_token')
    }
  } else {
    same('payment_token', sig.payment_token, orderPaymentToken)
  }

  if (!ACCOUNT_ADDRESS.test(text(sig.treasury))) {
    throw new MintAuthorizationError('treasury')
  }
  if (!CONTRACT_ADDRESS.test(text(sig.contract))) {
    throw new MintAuthorizationError('contract')
  }
  if (!HEX_16_BYTES.test(hex(sig.quote_id))) {
    throw new MintAuthorizationError('quote_id')
  }
  if (!HEX_64_BYTES.test(hex(sig.signature))) {
    throw new MintAuthorizationError('signature')
  }
  if (sig.network_id !== undefined && !HEX_32_BYTES.test(hex(sig.network_id))) {
    throw new MintAuthorizationError('network_id')
  }

  const nowMs = expected.nowMs === undefined ? Date.now() : expected.nowMs
  const expiresAt = integer(sig.expires_at, 'expires_at')
  if (expiresAt * 1000n <= BigInt(Math.floor(nowMs))) {
    throw new MintAuthorizationError('expires_at', 'Mint authorization has expired')
  }
  integer(sig.nonce, 'nonce')
}
