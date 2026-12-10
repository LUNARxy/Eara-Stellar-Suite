/**
 * Locale key contract — every key the UI asks for must exist in both catalogues.
 *
 * `$t()` almost always receives a literal, but nothing checks those literals: a
 * typo, a forgotten translation or a sentence that was reworded in the component
 * but not in the JSON turns into the raw key on screen. That is exactly what
 * happened with the pending-purchase alert, which asked for a key that did not
 * exist and rendered `La compra quedó pendiente…` in English.
 *
 * These tests read `src/locales/*.json` and the sources directly (no bundler, no
 * Vue runtime) and fail when:
 *
 *   - a key used in code is missing from `en.json` or `es.json`;
 *   - the two catalogues disagree on which keys exist;
 *   - a namespace key contains a dot — vue-i18n resolves keys as dotted paths,
 *     so such a key can never be found and its raw text is rendered instead.
 *
 * Keys reached through a variable (`this.$t(someCode)`) are still covered as long
 * as the component holds them as quoted literals, which is the convention here
 * (`message: 'blockchainDialog.confirmTransaction'`).
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'

import fs from 'node:fs'
import path from 'node:path'

const PROJECT_ROOT = path.join(__dirname, '..', '..')
const SOURCE_ROOT = path.join(PROJECT_ROOT, 'src')
const LOCALES_ROOT = path.join(SOURCE_ROOT, 'locales')

type Catalogue = Record<string, Record<string, string>>

function readCatalogue(locale: string): Catalogue {
  const raw = fs.readFileSync(path.join(LOCALES_ROOT, `${locale}.json`), 'utf8')
  return JSON.parse(raw) as Catalogue
}

const en = readCatalogue('en')
const es = readCatalogue('es')

/** Every non-test source file of the app. */
function sourceFiles(directory: string, acc: string[] = []): string[] {
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const full = path.join(directory, entry.name)
    if (entry.isDirectory()) {
      sourceFiles(full, acc)
    } else if (/\.(vue|ts)$/.test(entry.name)) {
      acc.push(full)
    }
  }
  return acc
}

const KEY_PATTERN = /^(views|server|blockchainDialog|governor)\..+$/u

/**
 * Quoted literals that name a key: `$t('views.X')` and keys stored for later
 * (`message: 'blockchainDialog.confirmTransaction'`). Backtick literals are only
 * accepted when they are constant — a template with `${…}` is not a key.
 */
function keysUsedInSource(): Map<string, string[]> {
  const found = new Map<string, string[]>()
  const quoted = /(['"`])([^'"`\n]+)\1/g
  for (const file of sourceFiles(SOURCE_ROOT)) {
    const text = fs.readFileSync(file, 'utf8')
    let match: RegExpExecArray | null
    while ((match = quoted.exec(text)) !== null) {
      const literal = match[2]
      if (literal.includes('${')) continue
      if (!KEY_PATTERN.test(literal)) continue
      const relative = path.relative(PROJECT_ROOT, file)
      const seen = found.get(literal) || []
      if (!seen.includes(relative)) seen.push(relative)
      found.set(literal, seen)
    }
  }
  return found
}

/** Resolve a dotted key the way vue-i18n does, or `undefined` when unreachable. */
function resolve(catalogue: Catalogue, key: string): string | undefined {
  const [namespace, ...rest] = key.split('.')
  if (rest.length === 0) return undefined
  let node: unknown = catalogue[namespace]
  if (!node || typeof node !== 'object') return undefined
  for (const segment of rest) {
    if (!node || typeof node !== 'object' || !Object.prototype.hasOwnProperty.call(node, segment)) {
      return undefined
    }
    node = (node as Record<string, unknown>)[segment]
  }
  return typeof node === 'string' ? node : undefined
}

test('every locale key used in the app exists in English and Spanish', () => {
  const missing: string[] = []
  for (const [key, files] of keysUsedInSource()) {
    if (resolve(en, key) === undefined) missing.push(`${key}  (en)  ← ${files.join(', ')}`)
    if (resolve(es, key) === undefined) missing.push(`${key}  (es)  ← ${files.join(', ')}`)
  }
  assert.deepEqual(missing, [], `keys used in code but absent from the catalogues:\n${missing.join('\n')}`)
})

test('both catalogues expose the same keys', () => {
  const problems: string[] = []
  for (const namespace of new Set([...Object.keys(en), ...Object.keys(es)])) {
    const enKeys = Object.keys(en[namespace] || {})
    const esKeys = Object.keys(es[namespace] || {})
    for (const key of enKeys) {
      if (!esKeys.includes(key)) problems.push(`${namespace}.${key}  missing in es`)
    }
    for (const key of esKeys) {
      if (!enKeys.includes(key)) problems.push(`${namespace}.${key}  missing in en`)
    }
  }
  assert.deepEqual(problems, [], problems.join('\n'))
})

test('no UI namespace key contains a dot', () => {
  // `server.*` mirrors backend-provided detail strings and is resolved verbatim,
  // so it is excluded. A dotted key in the UI namespaces is unreachable: vue-i18n
  // splits the request on every dot and never finds it, rendering the raw key.
  const offenders: string[] = []
  for (const namespace of ['views', 'blockchainDialog', 'governor']) {
    for (const locale of [en, es]) {
      for (const key of Object.keys(locale[namespace] || {})) {
        if (key.includes('.')) offenders.push(`${namespace}.${key}`)
      }
    }
  }
  assert.deepEqual([...new Set(offenders)], [], offenders.join('\n'))
})

test('the pending-purchase alert is translated in both locales', () => {
  // The key keeps the legacy sentence-as-key convention, so it is spelled out
  // here: the point of the test is that the wording the user asked for survives
  // any future rename of the call site.
  const key =
    'views.La transacción se envió pero la confirmación no llegó a tiempo Revisa el estado de la orden antes de volver a comprar'

  assert.equal(
    resolve(en, key),
    'The purchase is pending confirmation. Check your portfolio before buying again.',
  )
  assert.equal(
    resolve(es, key),
    'La compra quedó pendiente de confirmación. Revisa tu portfolio antes de comprar de nuevo.',
  )
})

test('Spanish copy uses peninsular tuteo, never voseo', () => {
  // Voseo reached this app through a message written in the component instead of
  // the catalogue ("Revisá tu portfolio…"), so the whole Spanish catalogue is
  // checked, not only the key that was fixed.
  const voseo = new Set(['revisá', 'fijate', 'tenés', 'podés', 'querés', 'firmá', 'elegí',
    'ingresá', 'seleccioná', 'hacé', 'cambiala', 'esperá', 'mirá', 'accedé', 'completá'])
  const words = (text: string) => text.toLowerCase().split(/[^a-záéíóúüñ]+/u)
  const offenders: string[] = []
  for (const namespace of ['views', 'blockchainDialog', 'governor']) {
    for (const [key, value] of Object.entries(es[namespace] || {})) {
      for (const word of new Set(words(value))) {
        if (voseo.has(word)) offenders.push(`${namespace}.${key} → "${word}"`)
      }
    }
  }
  assert.deepEqual([...new Set(offenders)], [], offenders.join('\n'))
})
