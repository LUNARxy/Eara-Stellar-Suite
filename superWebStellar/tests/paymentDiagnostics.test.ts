/**
 * Diagnosis of a failed Stellar payment.
 *
 * The view used to answer every simulation failure with one sentence about
 * balances and allowances, which is wrong for the most common causes (an expired
 * 5-minute authorization, an Ed25519 signature that does not verify). These
 * tests pin the classification and the exact amount arithmetic that replaced it.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  InsufficientPaymentBalanceError,
  StellarSimulationError,
  classifySimulationFailure,
  decimalToMinorUnits,
  formatMinorUnits,
  parseMinorUnits,
  paymentBalanceIssue,
  quoteSecondsRemaining,
} from '../src/services/stellar/paymentDiagnostics'

describe('formatMinorUnits', () => {
  it('prints the exact signed total, never a rounded one', () => {
    assert.equal(formatMinorUnits('8872405900'), '887.2405900')
    assert.equal(formatMinorUnits(8872405900), '887.2405900')
    assert.equal(formatMinorUnits('1'), '0.0000001')
    assert.equal(formatMinorUnits('0'), '0.0000000')
    assert.equal(formatMinorUnits('10000000'), '1.0000000')
  })

  it('honours another asset precision and negative amounts', () => {
    assert.equal(formatMinorUnits('1234567', 6), '1.234567')
    assert.equal(formatMinorUnits('42', 0), '42')
    assert.equal(formatMinorUnits('-15000000'), '-1.5000000')
  })

  it('refuses values it cannot read instead of inventing one', () => {
    assert.equal(formatMinorUnits('887.24'), null)
    assert.equal(formatMinorUnits('nope'), null)
    assert.equal(formatMinorUnits(null), null)
    assert.equal(formatMinorUnits(1.5), null)
    assert.equal(formatMinorUnits('1e9'), null)
  })
})

describe('decimalToMinorUnits', () => {
  it('reads a Horizon balance without overstating it', () => {
    assert.equal(decimalToMinorUnits('9999.9843838'), 99999843838n)
    assert.equal(decimalToMinorUnits('2.5'), 25000000n)
    assert.equal(decimalToMinorUnits('0.0000001'), 1n)
  })

  it('truncates surplus digits rather than rounding up', () => {
    assert.equal(decimalToMinorUnits('1.99999999'), 19999999n)
  })

  it('ignores anything that is not a plain decimal string', () => {
    assert.equal(decimalToMinorUnits(''), null)
    assert.equal(decimalToMinorUnits('1e7'), null)
    assert.equal(decimalToMinorUnits(7), null)
    assert.equal(decimalToMinorUnits(undefined), null)
  })
})

describe('parseMinorUnits', () => {
  it('accepts integers as the backend sends them', () => {
    assert.equal(parseMinorUnits('8872405900'), 8872405900n)
    assert.equal(parseMinorUnits(8872405900), 8872405900n)
    assert.equal(parseMinorUnits(0n), 0n)
  })

  it('refuses a number that already lost precision', () => {
    assert.equal(parseMinorUnits(1.5), null)
    assert.equal(parseMinorUnits(Number.MAX_SAFE_INTEGER + 2), null)
    assert.equal(parseMinorUnits('12a'), null)
  })
})

describe('paymentBalanceIssue', () => {
  it('passes when the wallet covers the total exactly', () => {
    assert.equal(paymentBalanceIssue({ total: 1000n, spendable: 1000n }), null)
    assert.equal(paymentBalanceIssue({ total: 1000n, spendable: 1001n }), null)
  })

  it('reports both exact amounts when it does not', () => {
    assert.deepEqual(paymentBalanceIssue({ total: 8872405900n, spendable: 1000000000n }), {
      code: 'insufficient-payment-balance',
      needed: '887.2405900',
      available: '100.0000000',
    })
  })
})

describe('classifySimulationFailure', () => {
  it('separates a rejected authorization signature from a contract panic', () => {
    const signature = classifySimulationFailure({
      functionName: 'user_mint_with_token',
      error: 'HostError: Error(Crypto, InvalidInput)',
      messages: ['failed ED25519 verification', 'verify_sig_ed25519'],
    })
    assert.equal(signature.code, 'authorization-signature')

    const trap = classifySimulationFailure({
      functionName: 'user_mint_with_token',
      error: 'HostError: Error(WasmVm, InvalidAction)',
      messages: ['VM call trapped: UnreachableCodeReached', 'user_mint_with_token'],
    })
    assert.equal(trap.code, 'contract-rejected')
  })

  it('recognises a pull the payment token refused', () => {
    const failure = classifySimulationFailure({
      functionName: 'user_mint_with_token',
      error: 'HostError: Error(Contract, #7)',
      messages: ['insufficient allowance'],
    })
    assert.equal(failure.code, 'insufficient-funds')
  })

  it('recognises an archived entry', () => {
    const failure = classifySimulationFailure({
      functionName: 'approve',
      error: 'HostError: Error(Storage, MissingValue)',
      messages: ['entry is not live and cannot be read'],
    })
    assert.equal(failure.code, 'ledger-state')
  })

  it('keeps the entry point and the host error for an unknown failure', () => {
    const failure = classifySimulationFailure({
      functionName: 'approve',
      error: 'HostError: Error(Budget, ExceededLimit)',
    })
    assert.equal(failure.code, 'unknown')
    assert.equal(failure.functionName, 'approve')
    assert.equal(failure.hostError, 'HostError: Error(Budget, ExceededLimit)')
    assert.deepEqual(failure.messages, [])
  })

  it('deduplicates and trims the diagnostic strings', () => {
    const failure = classifySimulationFailure({
      functionName: 'approve',
      error: '  HostError:   Error(WasmVm, InvalidAction) ',
      messages: ['a  b', 'a  b', '   '],
    })
    assert.equal(failure.hostError, 'HostError: Error(WasmVm, InvalidAction)')
    assert.deepEqual(failure.messages, ['a b'])
  })
})

describe('quoteSecondsRemaining', () => {
  it('counts the seconds the authorization still has', () => {
    assert.equal(quoteSecondsRemaining(2_000_000_100, 2_000_000_000_000), 100)
    assert.equal(quoteSecondsRemaining('2000000000', 2_000_000_100_000), -100)
  })

  it('returns null when the field is unreadable', () => {
    assert.equal(quoteSecondsRemaining(undefined), null)
    assert.equal(quoteSecondsRemaining('soon'), null)
  })
})

describe('errors', () => {
  it('carries the failure and keeps the simulation wording', () => {
    const failure = classifySimulationFailure({
      functionName: 'user_mint_with_token',
      error: 'HostError: Error(WasmVm, InvalidAction)',
    })
    const error = new StellarSimulationError(failure)
    assert.equal(error.name, 'StellarSimulationError')
    assert.equal(error.failure, failure)
    assert.match(error.message, /Simulation failed \(user_mint_with_token\)/)
  })

  it('carries the two exact amounts for the message', () => {
    const error = new InsufficientPaymentBalanceError('887.2405900', '100.0000000')
    assert.equal(error.name, 'InsufficientPaymentBalanceError')
    assert.equal(error.needed, '887.2405900')
    assert.equal(error.available, '100.0000000')
  })
})
