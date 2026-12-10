/**
 * Money rendering (investor app).
 *
 * The activity table used to print the stored minor units with a hardcoded `$`:
 * 90_597_764 stroops showed as `90.597.764 $`. The real amount is 9,0597764 XLM,
 * and the currency is part of the row, not a white-label constant.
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
    assert.equal(moneyScale('xlm'), 7)
    assert.equal(moneyScale('EUR'), 2)
    assert.equal(moneyScale('USD'), 2)
    assert.equal(moneyScale('GBP'), 2)
  })

  it('falls back to 2 decimals when the currency is missing', () => {
    assert.equal(moneyScale(null), 2)
    assert.equal(moneyScale(undefined), 2)
  })
})

describe('formatMoney', () => {
  it('renders the two reported XLM rows with their real amount', () => {
    assert.equal(formatMoney('9.0597764', 'XLM'), '9,0597764 XLM')
    assert.equal(formatMoney('905.9776400', 'XLM'), '905,97764 XLM')
    assert.equal(formatMoney('9.1160196', 'XLM'), '9,1160196 XLM')
    assert.equal(formatMoney('911.6019600', 'XLM'), '911,60196 XLM')
  })

  it('keeps two decimals and groups thousands for fiat', () => {
    assert.equal(formatMoney('6.50', 'EUR'), '6,50 EUR')
    assert.equal(formatMoney('1300.00', 'EUR'), '1.300,00 EUR')
  })

  it('never shows the raw minor units', () => {
    assert.notEqual(formatMoney('9.0597764', 'XLM'), '90.597.764 XLM')
    assert.doesNotMatch(formatMoney('905.9776400', 'XLM'), /\$/)
  })

  it('renders nothing when the API sends no amount', () => {
    assert.equal(formatMoney(null, 'XLM'), '')
    assert.equal(formatMoney(undefined, 'XLM'), '')
  })

  it('omits the code when the currency is unknown instead of guessing $', () => {
    assert.equal(formatMoney('9.0597764', null), '9,0597764')
  })
})

describe('exact conversions', () => {
  it('turns integer minor units into the decimal string', () => {
    assert.equal(minorToDisplay(90_597_764, 'XLM'), '9.0597764')
    assert.equal(minorToDisplay(9_059_776_400, 'XLM'), '905.9776400')
    assert.equal(minorToDisplay(650, 'EUR'), '6.50')
  })

  it('formats minor units directly', () => {
    assert.equal(formatMoneyMinor(90_597_764, 'XLM'), '9,0597764 XLM')
    assert.equal(formatMoneyMinor(9_059_776_400, 'XLM'), '905,97764 XLM')
    assert.equal(formatMoneyMinor(650, 'EUR'), '6,50 EUR')
  })

  it('formats client-side amounts in major units', () => {
    assert.equal(formatMoneyAmount(905.97764, 'XLM'), '905,97764 XLM')
    assert.equal(formatMoneyAmount(6.5, 'EUR'), '6,50 EUR')
  })
})

describe('crypto activity cells', () => {
  it('renders price and value from the display fields and the row currency', () => {
    for (const file of ['components/TableActivity.vue', 'views/InvestDetailView.vue']) {
      const source = readFileSync(path.join(SRC, file), 'utf8')
      assert.match(
        source,
        /moneyDisplay\(item\.price_token_display, item\.currency\)/,
        `${file} should render the scaled price with its currency`
      )
      assert.match(
        source,
        /moneyDisplay\(item\.value_display, item\.currency\)/,
        `${file} should render the scaled value with its currency`
      )
    }
  })

  it('does not suffix the crypto activity amounts with a hardcoded symbol', () => {
    const source = readFileSync(path.join(SRC, 'components', 'TableActivity.vue'), 'utf8')
    const template = source.slice(0, source.indexOf('<script'))
    // `$t(...)` is i18n; the currency must not be a constant appended to a cell.
    assert.doesNotMatch(template, /VUE_APP_WHITE_LABEL_CURRENCY/)
    assert.doesNotMatch(template, /['"]\$['"]/)
    assert.doesNotMatch(template, /\}\}\s*\$\b/)
  })
})
