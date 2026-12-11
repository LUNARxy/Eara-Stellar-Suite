/**
 * The governance console must send whole token units: lunarxy-token has 0
 * decimals, so seizure, recovery and sweep amounts are not scaled.
 */
import './dom'

import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'

import { displayToRaw } from '../src/services/stellar/tokenAmount'

const APP_ROOT = path.resolve(__dirname, '..', '..')

describe('displayToRaw', () => {
  it('keeps whole units unscaled for a 0-decimal token', () => {
    assert.equal(displayToRaw(100, 0), 100n)
    assert.equal(displayToRaw(1, 0), 1n)
  })

  it('refuses an amount the token cannot represent instead of rounding it', () => {
    assert.throws(() => displayToRaw(1.5, 0), /more decimals/)
  })

  it('scales by the given exponent', () => {
    assert.equal(displayToRaw(2.5, 1), 25n)
  })

  it('rejects a non-finite amount and an invalid exponent', () => {
    assert.throws(() => displayToRaw(Number.NaN, 0))
    assert.throws(() => displayToRaw(1, -1))
    assert.throws(() => displayToRaw(1, 0.5))
    assert.throws(() => displayToRaw(1, 19))
  })

  it('refuses zero, negative, tiny and unrepresentable amounts', () => {
    assert.throws(() => displayToRaw(0, 0), /greater than zero/)
    assert.throws(() => displayToRaw(-5, 0), /greater than zero/)
    assert.throws(() => displayToRaw(1e-10, 0))
    assert.throws(() => displayToRaw(100.0000000005, 0), /more decimals/)
    assert.throws(() => displayToRaw(1e21, 0))
  })

  it('converts exactly where a float product would not', () => {
    assert.equal(displayToRaw(123456789.1234567, 7), 1234567891234567n)
    assert.equal(displayToRaw(0.1, 1), 1n)
  })
})

describe('console token decimals', () => {
  it('defaults to 0 and no env file overrides it', () => {
    const config = readFileSync(path.join(APP_ROOT, 'src/services/stellar/StellarConfig.ts'), 'utf8')
    assert.match(config, /VUE_APP_LUNARXY_TOKEN_DECIMALS \?\? '0'/)
    for (const file of ['.env', '.env.desa', '.env.development']) {
      const text = readFileSync(path.join(APP_ROOT, file), 'utf8')
      assert.doesNotMatch(text, /VUE_APP_LUNARXY_TOKEN_DECIMALS=[1-9]/, file)
    }
  })

  it('the service converts through displayToRaw, never with its own exponent', () => {
    const service = readFileSync(path.join(APP_ROOT, 'src/services/stellar/LunarxyAdminService.ts'), 'utf8')
    assert.doesNotMatch(service, /Math\.pow\(10, stellarConfig\.tokenDecimals\)/)
  })
})
