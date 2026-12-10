/**
 * Ticket rules for the crypto purchase form.
 *
 * The buy button used to start from a quantity of `0` and reject the click with
 * an untitled alert, so the whole flow looked like a dead button. These rules
 * are pure (no store, no DOM, no Freighter) so the default quantity and every
 * rejection can be unit-tested in plain Node:
 *
 *  - `defaultTokenAmount` picks the smallest ticket the phase allows, clamped to
 *    what is still available, so the form never opens at `0`.
 *  - `validateTicket` returns the first rule the amount breaks, as a code plus
 *    the limit that broke it, so the view can explain it in the active locale
 *    instead of refusing silently.
 *
 * No rule here talks to the API: whether the investor may buy at all is the
 * backend's decision, and it is enforced again server-side.
 */

export interface PurchaseTicketLimits {
  /** `num_tokens_min_to_buy` of the active phase. */
  minimum?: unknown
  /** `num_tokens_max_to_buy` for this investor, when the phase caps it. */
  maximum?: unknown
  /** Tokens still available in the phase, after reservations. */
  available?: unknown
}

export type PurchaseIssueCode =
  | 'invest-not-loaded'
  | 'invest-not-deployed'
  | 'amount-missing'
  | 'amount-not-integer'
  | 'amount-below-minimum'
  | 'amount-above-maximum'
  | 'amount-above-available'

export interface PurchaseIssue {
  code: PurchaseIssueCode
  /** Limit that rejected the amount, for the message the view renders. */
  minimum?: number
  maximum?: number
  available?: number
}

/** A limit is only meaningful as a positive whole number of tokens. */
function positiveInteger(value: unknown): number | null {
  const parsed = Number(value)
  if (!Number.isFinite(parsed) || parsed <= 0) {
    return null
  }
  return Math.floor(parsed)
}

/**
 * Quantity the form opens with: the minimum ticket, or everything left when the
 * phase is about to sell out — never `0`, which no validation would accept.
 */
export function defaultTokenAmount(limits: PurchaseTicketLimits): number {
  const minimum = positiveInteger(limits.minimum) ?? 1
  const ceilings = [positiveInteger(limits.available), positiveInteger(limits.maximum)]
    .filter((value): value is number => value !== null)
  const ceiling = ceilings.length ? Math.min(...ceilings) : minimum
  return Math.max(1, Math.min(minimum, ceiling))
}

/**
 * First broken rule for `value`, or `null` when the amount is buyable.
 *
 * `maximum` is checked before `available` because it is the limit the investor
 * owns (their own cap); `available` depends on other buyers and changes.
 */
export function validateTicket(value: unknown, limits: PurchaseTicketLimits): PurchaseIssue | null {
  const raw = typeof value === 'string' ? value.trim() : value
  const amount = Number(raw)
  if (raw === '' || raw === null || raw === undefined || !Number.isFinite(amount)) {
    return { code: 'amount-missing' }
  }
  if (!Number.isInteger(amount)) {
    return { code: 'amount-not-integer' }
  }
  if (amount <= 0) {
    return { code: 'amount-missing' }
  }

  const minimum = positiveInteger(limits.minimum)
  if (minimum !== null && amount < minimum) {
    return { code: 'amount-below-minimum', minimum }
  }

  const maximum = positiveInteger(limits.maximum)
  if (maximum !== null && amount > maximum) {
    return { code: 'amount-above-maximum', maximum }
  }

  const available = positiveInteger(limits.available)
  if (available !== null && amount > available) {
    return { code: 'amount-above-available', available }
  }

  return null
}
