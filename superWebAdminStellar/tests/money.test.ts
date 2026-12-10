/**
 * Money rendering (admin app).
 *
 * The administrator's transaction history reads the same `users_invest` rows as
 * the investor activity table, so it needs the same scale: XLM has 7 decimals
 * (stroops) and fiat has 2, and the currency travels with the row.
 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'

import {
  MONEY_SCALES,
  formatMoney,
  formatMoneyAmount,
  formatMoneyMinor,
  minorToDisplay,
  moneyScale,
} from '../src/services/money'

const APP_ROOT = path.resolve(__dirname, '..', '..')
const SRC = path.join(APP_ROOT, 'src')

describe('money scales', () => {
  it('uses 7 decimals for XLM and 2 for fiat', () => {
    assert.equal(MONEY_SCALES.XLM, 7)
    assert.equal(moneyScale('XLM'), 7)
    assert.equal(moneyScale('EUR'), 2)
    assert.equal(moneyScale(null), 2)
  })
})

describe('formatMoney', () => {
  it('renders the reported XLM rows with their real amount', () => {
    assert.equal(formatMoney('9.0597764', 'XLM'), '9,0597764 XLM')
    assert.equal(formatMoney('905.9776400', 'XLM'), '905,97764 XLM')
    assert.equal(formatMoney('9.1160196', 'XLM'), '9,1160196 XLM')
    assert.equal(formatMoney('911.6019600', 'XLM'), '911,60196 XLM')
  })

  it('keeps two decimals and groups thousands for fiat', () => {
    assert.equal(formatMoney('6.50', 'EUR'), '6,50 EUR')
    assert.equal(formatMoney('1300.00', 'EUR'), '1.300,00 EUR')
  })

  it('never renders the raw minor units or a dollar sign', () => {
    assert.doesNotMatch(formatMoney('905.9776400', 'XLM'), /\$/)
    assert.notEqual(formatMoney('9.0597764', 'XLM'), '90.597.764 XLM')
  })

  it('turns integer minor units into the decimal string', () => {
    assert.equal(minorToDisplay(90_597_764, 'XLM'), '9.0597764')
    assert.equal(minorToDisplay(9_059_776_400, 'XLM'), '905.9776400')
    assert.equal(minorToDisplay(650, 'EUR'), '6.50')
    assert.equal(formatMoneyMinor(9_059_776_400, 'XLM'), '905,97764 XLM')
    assert.equal(formatMoneyAmount(905.97764, 'XLM'), '905,97764 XLM')
  })
})

describe('transaction history cells', () => {
  it('renders price and value from the display fields and the row currency', () => {
    const source = readFileSync(path.join(SRC, 'components', 'TableInvestHistory.vue'), 'utf8')
    assert.match(source, /moneyDisplay\(item\.price_token_display, item\.currency\)/)
    assert.match(source, /moneyDisplay\(item\.value_display, item\.currency\)/)
    const template = source.slice(0, source.indexOf('<script'))
    assert.doesNotMatch(template, /VUE_APP_WHITE_LABEL_CURRENCY/)
    assert.doesNotMatch(template, /['"]\$['"]/)
  })
})
