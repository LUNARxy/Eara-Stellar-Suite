/**
 * Default quantity and ticket validation of the crypto purchase form.
 *
 * The dead buy button had a data cause: the form opened with `0` tokens (the
 * old default came from a signed document the crypto flow never creates), so
 * the click was rejected by a guard before anything happened. These tests pin
 * the default to the minimum ticket and pin every rejection to a code so the
 * view can always explain itself.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  defaultTokenAmount,
  validateTicket,
  type PurchaseIssue,
} from '../src/services/purchaseForm'

describe('defaultTokenAmount', () => {
  it('opens at the minimum ticket instead of zero', () => {
    assert.equal(
      defaultTokenAmount({ minimum: 100, maximum: 1_000_000, available: 1_000_000 }),
      100,
    )
  })

  it('never returns a quantity the validator would reject', () => {
    const limits = { minimum: 100, maximum: 1_000_000, available: 1_000_000 }
    const amount = defaultTokenAmount(limits)
    assert.equal(validateTicket(amount, limits), null)
  })

  it('falls back to one when the phase has no minimum', () => {
    assert.equal(defaultTokenAmount({}), 1)
    assert.equal(defaultTokenAmount({ minimum: null, available: null }), 1)
    assert.equal(defaultTokenAmount({ minimum: 'not-a-number' }), 1)
  })

  it('never exceeds what is still available', () => {
    // A phase about to sell out: the minimum ticket no longer fits.
    assert.equal(defaultTokenAmount({ minimum: 100, available: 40 }), 40)
  })

  it('never exceeds the personal cap', () => {
    assert.equal(defaultTokenAmount({ minimum: 100, maximum: 250, available: 1_000 }), 100)
    assert.equal(defaultTokenAmount({ minimum: 300, maximum: 250, available: 1_000 }), 250)
  })
})

describe('validateTicket', () => {
  const limits = { minimum: 100, maximum: 5_000, available: 1_000 }

  function code(issue: PurchaseIssue | null): string | null {
    return issue === null ? null : issue.code
  }

  it('accepts the amount the form opens with', () => {
    assert.equal(validateTicket(defaultTokenAmount(limits), limits), null)
  })

  it('rejects the old zero default and empty input', () => {
    // This is the click that looked like a dead button.
    assert.equal(code(validateTicket(0, limits)), 'amount-missing')
    assert.equal(code(validateTicket('0', limits)), 'amount-missing')
    assert.equal(code(validateTicket('', limits)), 'amount-missing')
    assert.equal(code(validateTicket(undefined, limits)), 'amount-missing')
    assert.equal(code(validateTicket('abc', limits)), 'amount-missing')
  })

  it('rejects a fractional quantity', () => {
    assert.equal(code(validateTicket(100.5, limits)), 'amount-not-integer')
  })

  it('reports the minimum that was not reached', () => {
    const issue = validateTicket(99, limits)
    assert.equal(code(issue), 'amount-below-minimum')
    assert.equal(issue && issue.minimum, 100)
  })

  it('reports the personal maximum before the shared availability', () => {
    const issue = validateTicket(6_000, limits)
    assert.equal(code(issue), 'amount-above-maximum')
    assert.equal(issue && issue.maximum, 5_000)
  })

  it('reports how many tokens are left when the phase is running out', () => {
    const issue = validateTicket(1_500, { minimum: 100, available: 1_000 })
    assert.equal(code(issue), 'amount-above-available')
    assert.equal(issue && issue.available, 1_000)
  })

  it('accepts the boundary values', () => {
    assert.equal(validateTicket(100, limits), null)
    assert.equal(validateTicket(1_000, limits), null)
    assert.equal(validateTicket(1_000, { minimum: 1_000, available: 1_000 }), null)
  })
})
