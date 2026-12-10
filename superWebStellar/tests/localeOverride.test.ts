/**
 * Demo language door (`?lang=en`) — see `src/services/localeOverride.ts`.
 *
 * The door exists so a demo can be recorded in English and then go back to the
 * normal behaviour without editing the build or the persisted preference. These
 * tests pin the two halves of that promise: a supported code is honoured, and
 * anything else is ignored so `main.ts` keeps resolving the browser language.
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'

import { LOCALE_OVERRIDE_PARAM, readLocaleOverride } from '../src/services/localeOverride'

const SUPPORTED = ['en', 'es']

test('the demo door parameter is `lang`', () => {
  assert.equal(LOCALE_OVERRIDE_PARAM, 'lang')
})

test('honours a supported locale', () => {
  assert.equal(readLocaleOverride('?lang=en', SUPPORTED), 'en')
  assert.equal(readLocaleOverride('?lang=es', SUPPORTED), 'es')
})

test('finds the parameter among others', () => {
  assert.equal(readLocaleOverride('?foo=1&lang=en&bar=2', SUPPORTED), 'en')
})

test('normalizes case and surrounding spaces', () => {
  assert.equal(readLocaleOverride('?lang=EN', SUPPORTED), 'en')
  assert.equal(readLocaleOverride('?lang=%20en%20', SUPPORTED), 'en')
})

test('ignores an absent or empty parameter, leaving the normal path in charge', () => {
  assert.equal(readLocaleOverride('', SUPPORTED), '')
  assert.equal(readLocaleOverride('?foo=1', SUPPORTED), '')
  assert.equal(readLocaleOverride('?lang=', SUPPORTED), '')
})

test('refuses a locale that has no message catalogue', () => {
  assert.equal(readLocaleOverride('?lang=fr', SUPPORTED), '')
  assert.equal(readLocaleOverride('?lang=en-US', SUPPORTED), '')
  assert.equal(readLocaleOverride('?lang=../es', SUPPORTED), '')
})

test('never throws on a malformed query string', () => {
  assert.equal(readLocaleOverride('%', SUPPORTED), '')
})
