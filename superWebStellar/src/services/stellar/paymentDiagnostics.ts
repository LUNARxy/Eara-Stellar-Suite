/**
 * Diagnosis of a failed Stellar payment, in two halves:
 *
 *  - before signing: is the wallet able to pay the exact amount, and does the
 *    signed authorization still have enough life left to be submitted?
 *  - after a failed simulation: which operation failed and why.
 *
 * The mint flow makes two calls (`approve` on the payment token, then
 * `user_mint_with_token` on the invest contract). A Soroban simulation failure
 * arrives as a string (`HostError: Error(WasmVm, InvalidAction)`) plus
 * diagnostic events, and the contract panics carry no message, so telling
 * "quote expired" from "not compliant" from "wrong spender" used to be
 * impossible: the view showed one generic sentence about balances and
 * allowances that sent the investor looking in the wrong place.
 *
 * This module is dependency-free (no SDK, no Vue) so the classification and the
 * amount arithmetic are unit-tested under plain Node; the SDK layer only has to
 * pull the strings out of the diagnostic events.
 */

/** What a failed simulation most likely means, in the terms the view can explain. */
export type SimulationFailureCode =
  /** The Ed25519 authorization does not verify: the signed bytes and the call disagree. */
  | 'authorization-signature'
  /** The contract itself rejected the call through a `require`/`panic!`. */
  | 'contract-rejected'
  /** The payment could not be pulled: no balance or no allowance. */
  | 'insufficient-funds'
  /** A ledger entry the call needs is archived or not live. */
  | 'ledger-state'
  /** Anything the classification does not recognise. */
  | 'unknown'

export interface SimulationFailure {
  /** Entry point that was being simulated (`approve`, `user_mint_with_token`). */
  functionName: string
  /** The RPC's own error string, e.g. `HostError: Error(WasmVm, InvalidAction)`. */
  hostError: string
  /** Human-readable strings found in the diagnostic events. Never signatures. */
  messages: string[]
  code: SimulationFailureCode
}

export interface SimulationFailureInput {
  functionName: string
  error: unknown
  /** Strings extracted from the diagnostic events by the SDK layer. */
  messages?: readonly string[]
}

const MAX_TEXT = 240

function oneLine(value: unknown): string {
  if (typeof value !== 'string') {
    return ''
  }
  return value.trim().replace(/\s+/g, ' ').slice(0, MAX_TEXT)
}

function uniqueStrings(values: readonly string[]): string[] {
  const out: string[] = []
  for (const value of values) {
    const text = oneLine(value)
    if (text && out.indexOf(text) === -1) {
      out.push(text)
    }
  }
  return out
}

/** Ordered patterns: the first match wins, so funds beat the generic trap. */
const FAILURE_PATTERNS: ReadonlyArray<{ code: SimulationFailureCode; pattern: RegExp }> = [
  // `Error(Crypto, InvalidInput)` + "failed ED25519 verification": the signature
  // does not cover the bytes the contract rebuilt, so nothing was authorized.
  { code: 'authorization-signature', pattern: /error\(crypto|failed ed25519|verify_sig_ed25519/i },
  // The SAC refuses the pull: expired allowance, empty balance, missing trust.
  { code: 'insufficient-funds', pattern: /insufficient (allowance|balance)|underfunded|trustline|not enough (funds|balance)/i },
  // The entry was archived and the call needs a restore first.
  { code: 'ledger-state', pattern: /error\(storage|archived|not live|needs? (a )?restore/i },
  // A `panic!` inside the contract: `quote expired`, `invalid nonce`,
  // `address is not compliant`, `payment token not allowed`, ...
  { code: 'contract-rejected', pattern: /error\(wasmvm|vm call trapped|unreachablecodereached|contract is paused/i },
]

/**
 * Turn the raw simulation failure into a code plus the text worth showing.
 *
 * The returned `hostError` and `messages` are safe to display and to log: the
 * SDK layer only collects string/symbol values, so a diagnostic event that
 * quotes the nine call arguments (including the signature bytes) contributes
 * none of them.
 */
export function classifySimulationFailure(input: SimulationFailureInput): SimulationFailure {
  const functionName = oneLine(input.functionName) || 'unknown'
  const hostError = oneLine(input.error) || 'unknown simulation error'
  const messages = uniqueStrings(input.messages ?? [])
  const haystack = [hostError].concat(messages).join(' | ')

  let code: SimulationFailureCode = 'unknown'
  for (const candidate of FAILURE_PATTERNS) {
    if (candidate.pattern.test(haystack)) {
      code = candidate.code
      break
    }
  }

  return { functionName, hostError, messages, code }
}

/** A failed Soroban simulation, with the diagnosis attached. */
export class StellarSimulationError extends Error {
  readonly failure: SimulationFailure

  constructor(failure: SimulationFailure) {
    super(`Simulation failed (${failure.functionName}): ${failure.hostError}`)
    this.name = 'StellarSimulationError'
    this.failure = failure
  }
}

/** The wallet cannot pay the order's total; nothing was signed. */
export class InsufficientPaymentBalanceError extends Error {
  /** Exact amount the order requires, in whole units (already formatted). */
  readonly needed: string
  /** Exact amount the wallet can spend, in whole units (already formatted). */
  readonly available: string

  constructor(needed: string, available: string) {
    super(`Wallet cannot pay this order: needs ${needed}, has ${available} spendable`)
    this.name = 'InsufficientPaymentBalanceError'
    this.needed = needed
    this.available = available
  }
}

const INTEGER = /^-?\d+$/
const DECIMAL = /^-?(\d+)(?:\.(\d+))?$/

/**
 * Integer minor units (as the backend sends them: `"8872405900"`) to `bigint`.
 *
 * Returns `null` instead of guessing: a `number` that is not a safe integer has
 * already lost precision, and an exponential form cannot be read back.
 */
export function parseMinorUnits(value: unknown): bigint | null {
  if (typeof value === 'bigint') {
    return value
  }
  if (typeof value === 'number') {
    return Number.isSafeInteger(value) ? BigInt(value) : null
  }
  if (typeof value === 'string') {
    const raw = value.trim()
    return INTEGER.test(raw) ? BigInt(raw) : null
  }
  return null
}

/**
 * Decimal string (as Horizon reports a balance: `"9999.9843838"`) to minor units.
 *
 * Digits beyond `decimals` are dropped, never rounded up, so a spendable amount
 * is never overstated.
 */
export function decimalToMinorUnits(value: unknown, decimals = 7): bigint | null {
  if (typeof value !== 'string') {
    return null
  }
  const match = DECIMAL.exec(value.trim())
  if (!match) {
    return null
  }
  const whole = match[1]
  const fraction = (match[2] || '').slice(0, decimals).padEnd(decimals, '0')
  const sign = whole.startsWith('-') ? -1n : 1n
  const digits = whole.replace(/^-/, '') + fraction
  return sign * BigInt(digits)
}

/**
 * Minor units to an exact decimal string, with every configured digit kept
 * (`formatMinorUnits(8872405900)` → `"887.2405900"`).
 *
 * The purchase total is signed on chain, so it is displayed verbatim: rounding
 * it would show an amount the investor never pays.
 */
export function formatMinorUnits(value: unknown, decimals = 7): string | null {
  const units = parseMinorUnits(value)
  if (units === null) {
    return null
  }
  const negative = units < 0n
  const digits = (negative ? -units : units).toString().padStart(decimals + 1, '0')
  const whole = digits.slice(0, digits.length - decimals)
  const fraction = digits.slice(digits.length - decimals)
  return `${negative ? '-' : ''}${whole}${decimals > 0 ? `.${fraction}` : ''}`
}

/** `null` when the wallet can cover `total`, otherwise both amounts for the message. */
export function paymentBalanceIssue(args: {
  total: bigint
  spendable: bigint
  decimals?: number
}): { code: 'insufficient-payment-balance'; needed: string; available: string } | null {
  if (args.spendable >= args.total) {
    return null
  }
  const decimals = args.decimals === undefined ? 7 : args.decimals
  return {
    code: 'insufficient-payment-balance',
    needed: formatMinorUnits(args.total, decimals) || args.total.toString(),
    available: formatMinorUnits(args.spendable, decimals) || args.spendable.toString(),
  }
}

/**
 * Seconds of life left in a signed authorization. `null` when `expires_at` is
 * not a whole number of seconds.
 */
export function quoteSecondsRemaining(expiresAt: unknown, nowMs: number = Date.now()): number | null {
  const seconds = parseMinorUnits(expiresAt)
  if (seconds === null) {
    return null
  }
  return Number(seconds - BigInt(Math.floor(nowMs / 1000)))
}
