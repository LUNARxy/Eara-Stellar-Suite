/**
 * Static gate for the style surface that `style-src-attr` actually governs
 * (D-03).
 *
 * `style-src-attr 'none'` blocks style attributes *parsed from markup*. It does
 * not govern CSSOM writes (`el.style.x = …`, `el.style.cssText = …`) nor the
 * static `style="…"` attributes in Vue templates, because Vue turns those into
 * CSSOM properties at runtime. The real exposure is markup that reaches the DOM
 * as a string — localized strings rendered through `v-html` — and script code
 * that assembles HTML or patches style attributes imperatively.
 *
 * This test fails if any of the following reappears under `src/`:
 *   - `style=` inside a JSON string (the locale files rendered by `v-html`);
 *   - `style=` inside a `<script>` block of a `.vue` file, or any `.ts`/`.js`;
 *   - `setAttribute('style', …)`, `attr('style', …)` or `cssText`.
 *
 * It deliberately ignores static `style="…"` attributes in `<template>` blocks:
 * those are maintainability/SSR debt, not a CSP surface.
 */
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'

const APP_ROOT = path.resolve(__dirname, '..', '..')
const SRC_ROOT = path.join(APP_ROOT, 'src')

const STYLE_ATTR = /style\s*=\s*["']/i
const SET_ATTRIBUTE_STYLE = /setAttribute\s*\(\s*["']style["']/i
const JQUERY_ATTR_STYLE = /\.attr\s*\(\s*["']style["']/i
const CSS_TEXT = /\bcssText\b/

const SCRIPT_BLOCK = /<script\b[^>]*>([\s\S]*?)<\/script>/gi

function walk(dir: string): string[] {
  const out: string[] = []
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      out.push(...walk(full))
    } else if (entry.isFile()) {
      out.push(full)
    }
  }
  return out
}

function relative(file: string): string {
  return path.relative(APP_ROOT, file)
}

function scriptBlocks(source: string): string {
  let blocks = ''
  for (const match of source.matchAll(SCRIPT_BLOCK)) {
    blocks += match[1] + '\n'
  }
  return blocks
}

/**
 * Return a `path:line` description for every line that matches `pattern`, or
 * `null` when the text is clean.
 */
function offendingLines(text: string, pattern: RegExp): string[] {
  const hits: string[] = []
  const lines = text.split(/\r?\n/)
  for (let index = 0; index < lines.length; index += 1) {
    if (pattern.test(lines[index])) {
      hits.push(lines[index].trim())
    }
  }
  return hits
}

describe('style surface gate', () => {
  const files = walk(SRC_ROOT)

  it('keeps `style=` out of JSON strings rendered through v-html', () => {
    const offenders: string[] = []
    for (const file of files.filter((f) => f.endsWith('.json'))) {
      const hits = offendingLines(readFileSync(file, 'utf8'), STYLE_ATTR)
      if (hits.length > 0) {
        offenders.push(`${relative(file)}: ${hits.join(' | ')}`)
      }
    }
    assert.deepEqual(offenders, [], `style= found in JSON:\n${offenders.join('\n')}`)
  })

  it('keeps `style=` out of JavaScript/TypeScript and Vue script blocks', () => {
    const offenders: string[] = []
    for (const file of files) {
      if (/\.(ts|js)$/i.test(file)) {
        const hits = offendingLines(readFileSync(file, 'utf8'), STYLE_ATTR)
        if (hits.length > 0) {
          offenders.push(`${relative(file)}: ${hits.join(' | ')}`)
        }
      } else if (/\.vue$/i.test(file)) {
        const hits = offendingLines(scriptBlocks(readFileSync(file, 'utf8')), STYLE_ATTR)
        if (hits.length > 0) {
          offenders.push(`${relative(file)}: ${hits.join(' | ')}`)
        }
      }
    }
    assert.deepEqual(offenders, [], `style= found in script code:\n${offenders.join('\n')}`)
  })

  it('keeps imperative style writes out of the source', () => {
    const offenders: string[] = []
    for (const file of files) {
      if (!/\.(ts|js|vue)$/i.test(file)) {
        continue
      }
      const source = readFileSync(file, 'utf8')
      const text = file.endsWith('.vue') ? scriptBlocks(source) : source
      const hits = [
        ...offendingLines(text, SET_ATTRIBUTE_STYLE),
        ...offendingLines(text, JQUERY_ATTR_STYLE),
        ...offendingLines(text, CSS_TEXT)
      ]
      if (hits.length > 0) {
        offenders.push(`${relative(file)}: ${hits.join(' | ')}`)
      }
    }
    assert.deepEqual(offenders, [], `imperative style writes found:\n${offenders.join('\n')}`)
  })
})
