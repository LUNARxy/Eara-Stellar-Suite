/**
 * Money rendering at the UI boundary (mirror of `api/v1/services/money.py`).
 *
 * The API stores integer minor units and now also sends a canonical display
 * string plus the currency of the row (`value_display`, `price_token_display`,
 * `currency`). Rendering the raw amount is what printed `90.597.764 $` for
 * 9,0597764 XLM: the integer is stroops, and the `$` came from a hardcoded
 * white-label symbol.
 *
 * This helper only formats. It never converts currencies and never re-scales a
 * number, so no screen can apply the scale twice:
 *
 *   formatMoney('9.0597764', 'XLM')  -> '9,0597764 XLM'
 *   formatMoney('905.9776400', 'XLM') -> '905,97764 XLM'
 *   formatMoney('6.50', 'EUR')       -> '6,50 EUR'
 *
 * Grouping is de-DE (`.` thousands, `,` decimals) because that is what the rest
 * of the app uses through `formatNumber`.
 */

/** Decimals per currency. Keep in sync with `CURRENCY_SCALES` on the backend. */
export const MONEY_SCALES: Record<string, number> = {
  EUR: 2,
  USD: 2,
  GBP: 2,
  XLM: 7,
}

/** Fiat keeps a fixed number of decimals; crypto drops trailing zeros. */
const FIXED_DECIMALS = new Set(['EUR', 'USD', 'GBP'])

export function normalizeCurrency(currency?: string | null): string {
  return String(currency || 'EUR').trim().toUpperCase()
}

export function moneyScale(currency?: string | null): number {
  return MONEY_SCALES[normalizeCurrency(currency)] ?? 2
}

function groupThousands(digits: string): string {
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, '.')
}

function formatFraction(fraction: string, currency: string): string {
  const scale = moneyScale(currency)
  let digits = fraction.replace(/\D/g, '').slice(0, scale)

  if (FIXED_DECIMALS.has(currency)) {
    digits = digits.padEnd(scale, '0')
  } else {
    digits = digits.replace(/0+$/, '')
  }

  return digits
}

/**
 * Format an API display amount (canonical decimal string) with its currency.
 *
 * A missing amount renders as an empty cell. A missing currency renders the
 * amount without a code rather than guessing a symbol.
 */
export function formatMoney(
  display?: string | null,
  currency?: string | null
): string {
  if (display === null || display === undefined) return ''
  const text = String(display).trim()
  if (text === '') return ''

  const negative = text.startsWith('-')
  const unsigned = negative ? text.slice(1) : text
  const [integerPart, fractionPart = ''] = unsigned.split('.')
  const code = currency ? normalizeCurrency(currency) : ''

  const grouped = groupThousands(integerPart === '' ? '0' : integerPart)
  const fraction = code ? formatFraction(fractionPart, code) : fractionPart.replace(/0+$/, '')
  const amount = fraction ? `${grouped},${fraction}` : grouped

  return `${negative ? '-' : ''}${amount}${code ? ` ${code}` : ''}`
}

/** Minor units (integer) to a display amount. Exact: string math, no float. */
export function minorToDisplay(minor: number, currency?: string | null): string {
  const scale = moneyScale(currency)
  const digits = String(Math.trunc(Math.abs(minor))).padStart(scale + 1, '0')
  const cut = digits.length - scale
  const text = `${digits.slice(0, cut)}.${digits.slice(cut)}`
  return minor < 0 ? `-${text}` : text
}

/** Convenience for screens that only hold the integer minor amount. */
export function formatMoneyMinor(
  minor?: number | null,
  currency?: string | null
): string {
  if (minor === null || minor === undefined) return ''
  return formatMoney(minorToDisplay(minor, currency), currency)
}

/**
 * Format an amount already expressed in major units (a number the client
 * derived, e.g. a chart delta). The value is quantized to the currency scale
 * first so `formatMoney` never receives an exponent or a float tail.
 */
export function formatMoneyAmount(
  amount?: number | null,
  currency?: string | null
): string {
  if (amount === null || amount === undefined) return ''
  return formatMoney(amount.toFixed(moneyScale(currency)), currency)
}
