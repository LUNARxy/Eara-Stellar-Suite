/**
 * Display units → the raw i128 a lunarxy-token contract stores.
 *
 * The token has 0 decimals (`decimals()` returns 0 and the supply cap is
 * 10^12 whole units), so a display amount and its raw amount are the same
 * integer. Scaling by a larger exponent would turn "seize 100 tokens" into a
 * proposal for 10^9 units, so the exponent comes from one place and an amount
 * the token cannot represent is refused instead of rounded.
 */
export function displayToRaw(displayAmount: number, decimals: number): bigint {
  if (!Number.isInteger(decimals) || decimals < 0 || decimals > 18) {
    throw new Error('Token decimals must be an integer between 0 and 18')
  }
  if (typeof displayAmount !== 'number' || !Number.isFinite(displayAmount)) {
    throw new Error('The amount must be a finite number')
  }
  if (displayAmount <= 0) {
    throw new Error('The amount must be greater than zero')
  }
  // Work on the decimal text, not on a floating-point product, so a large or
  // fractional amount is converted exactly or refused, never rounded.
  const text = displayAmount.toString()
  if (/e/i.test(text)) {
    throw new Error('The amount cannot be written exactly; enter fewer digits')
  }
  const [whole, fraction = ''] = text.split('.')
  if (fraction.length > decimals) {
    throw new Error(`The amount has more decimals than the token supports (${decimals})`)
  }
  const raw = BigInt(whole + fraction.padEnd(decimals, '0'))
  if (raw <= 0n) {
    throw new Error('The amount must be greater than zero')
  }
  return raw
}
