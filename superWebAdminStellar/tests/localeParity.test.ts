/**
 * Locale parity guard.
 *
 * The admin app keeps its copy in `src/locales/en.json` and
 * `src/locales/es.json`, with the Spanish text as the key. Two classes of bug
 * are easy to introduce and invisible until a user hits the screen:
 *
 *   1. a key added to one file and not the other, so the language falls back to
 *      the raw key;
 *   2. a `$t('views.…')` call (or a `label: 'views.…'` entry consumed through
 *      `$t(label)`) that no locale defines.
 *
 * This suite fails on both, and on empty translations.
 */
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'

const srcDir = path.resolve(__dirname, '..', '..', 'src')

type Locale = Record<string, string>

function flatten(node: Record<string, unknown>, prefix = ''): Locale {
  const flat: Locale = {}
  for (const [key, value] of Object.entries(node)) {
    const full = prefix ? `${prefix}.${key}` : key
    if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
      Object.assign(flat, flatten(value as Record<string, unknown>, full))
    } else {
      flat[full] = String(value)
    }
  }
  return flat
}

function loadLocale(name: string): Locale {
  return flatten(JSON.parse(readFileSync(path.join(srcDir, 'locales', name), 'utf8')))
}

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const absolute = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      return entry.name === 'locales' ? [] : sourceFiles(absolute)
    }
    return entry.isFile() && (entry.name.endsWith('.vue') || entry.name.endsWith('.ts'))
      ? [absolute]
      : []
  })
}

/** Every quoted string that looks like a locale key, however it is consumed. */
function referencedKeys(): Map<string, string[]> {
  const found = new Map<string, string[]>()
  const pattern = /(['"])((?:views|server)\.[^'"]+)\1/g
  for (const file of sourceFiles(srcDir)) {
    const relative = path.relative(srcDir, file)
    const lines = readFileSync(file, 'utf8').split('\n')
    lines.forEach((line, index) => {
      for (const match of line.matchAll(pattern)) {
        const key = match[2]
        found.set(key, [...(found.get(key) ?? []), `${relative}:${index + 1}`])
      }
    })
  }
  return found
}

const en = loadLocale('en.json')
const es = loadLocale('es.json')

describe('locales', () => {
  it('define the same keys in English and Spanish', () => {
    const onlyEn = Object.keys(en).filter((key) => !(key in es)).sort()
    const onlyEs = Object.keys(es).filter((key) => !(key in en)).sort()
    assert.deepEqual(onlyEn, [], 'keys missing from es.json')
    assert.deepEqual(onlyEs, [], 'keys missing from en.json')
  })

  it('have no empty translation', () => {
    for (const [name, locale] of [['en.json', en], ['es.json', es]] as const) {
      const empty = Object.entries(locale)
        .filter(([, value]) => value.trim() === '')
        .map(([key]) => key)
      assert.deepEqual(empty, [], `${name} has empty values`)
    }
  })
})

describe('locale keys used by the app', () => {
  it('exist in both files', () => {
    const missing: string[] = []
    for (const [key, places] of referencedKeys()) {
      if (!(key in en) || !(key in es)) {
        missing.push(`${key} (${places.join(', ')})`)
      }
    }
    assert.deepEqual(missing.sort(), [], 'referenced but undefined locale keys')
  })
})
