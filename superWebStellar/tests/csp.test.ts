/**
 * Content Security Policy assertions (task 11.3).
 *
 * The policy is built by `csp.config.js` and emitted into `public/index.html`
 * as a `<meta http-equiv>`. These tests pin the two things that matter:
 *
 *  - `script-src` never carries `'unsafe-inline'` (or `'unsafe-eval'` in a
 *    production build), because that is the control that stops an injected
 *    inline script from running even if sanitization were bypassed;
 *  - the style attribute slot is fully closed (`style-src-attr 'none'`) and no
 *    directive carries `'unsafe-inline'`. Template `style="..."` attributes and
 *    `:style` bindings keep working because the browser applies them through
 *    the CSSOM, which `style-src-attr` does not govern; the markup surface it
 *    guards (`v-html` localized strings) is covered by
 *    `tests/cspStyleSurface.test.ts`.
 *
 * What these tests cannot prove is that a browser enforces it. DP-07 in
 * `docs/security-test-matrix.md` keeps that as an explicit manual check.
 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'

// eslint-disable-next-line @typescript-eslint/no-var-requires
const { buildCsp } = require('../../csp.config') as {
  buildCsp: (env?: Record<string, string>) => string
}

const APP_ROOT = path.resolve(__dirname, '..', '..')

const PRODUCTION_ENV = {
  NODE_ENV: 'production',
  VUE_APP_BASEURL: 'https://api.example.com/',
  VUE_APP_ASSETS_URL: 'https://assets.example.com/',
  VUE_APP_WHITE_LABEL_URL: 'https://public.example.com/',
  VUE_APP_STELLAR_HORIZON_URL: 'https://horizon-testnet.stellar.org',
  VUE_APP_STELLAR_RPC_URL: 'https://soroban-testnet.stellar.org'
}

function directives(policy: string): Map<string, string> {
  const map = new Map<string, string>()
  for (const part of policy.split(';')) {
    const trimmed = part.trim()
    if (!trimmed) {
      continue
    }
    const [name, ...rest] = trimmed.split(/\s+/)
    map.set(name, rest.join(' '))
  }
  return map
}

describe('production CSP', () => {
  const policy = buildCsp(PRODUCTION_ENV)
  const parsed = directives(policy)

  it('script-src is self only, with no inline and no eval', () => {
    const scriptSrc = parsed.get('script-src')
    assert.equal(scriptSrc, "'self'")
    assert.doesNotMatch(policy, /script-src[^;]*unsafe-inline/)
    assert.doesNotMatch(policy, /script-src[^;]*unsafe-eval/)
  })

  it('blocks markup style attributes and leaves only CSSOM writes', () => {
    assert.equal(parsed.get('style-src'), "'self'")
    assert.equal(parsed.get('style-src-elem'), "'self'")
    assert.equal(parsed.get('style-src-attr'), "'none'")
    // No `'unsafe-inline'` may survive anywhere: the attribute slot is closed,
    // and `<style>` elements stay `'self'`. Static template `style="..."`
    // attributes and `:style` bindings are applied via the CSSOM, which this
    // directive does not govern, so they still render.
    assert.doesNotMatch(policy, /'unsafe-inline'/)
  })

  it('blocks plugin content and framing', () => {
    assert.equal(parsed.get('object-src'), "'none'")
    assert.equal(parsed.get('frame-src'), "'none'")
  })

  it('restricts base-uri and form-action', () => {
    assert.equal(parsed.get('base-uri'), "'self'")
    assert.equal(parsed.get('form-action'), "'self'")
  })

  it('allows the API origin for fetch and images', () => {
    assert.match(parsed.get('connect-src'), /https:\/\/api\.example\.com/)
    assert.match(parsed.get('connect-src'), /https:\/\/horizon-testnet\.stellar\.org/)
    assert.match(parsed.get('img-src'), /https:\/\/api\.example\.com/)
    assert.match(parsed.get('img-src'), /data:/)
    assert.match(parsed.get('img-src'), /blob:/)
  })

  it('allows the upload origin for images', () => {
    assert.match(parsed.get('img-src'), /https:\/\/assets\.example\.com/)
  })

  it('does not need a websocket outside development', () => {
    assert.doesNotMatch(parsed.get('connect-src'), /wss?:/)
  })

  it('keeps the development-only allowances out of the production policy', () => {
    const dev = buildCsp({ ...PRODUCTION_ENV, NODE_ENV: 'development' })
    assert.match(directives(dev).get('script-src'), /unsafe-eval/)
    assert.doesNotMatch(directives(policy).get('script-src'), /unsafe-eval/)
  })
})

describe('index.html delivery', () => {
  it('carries the CSP meta tag as a build-time template parameter', () => {
    const html = readFileSync(path.join(APP_ROOT, 'public/index.html'), 'utf8')
    assert.match(html, /<meta http-equiv="Content-Security-Policy" content="<%= VUE_APP_CSP %>">/)
  })

  it('has no inline script left in the document', () => {
    const html = readFileSync(path.join(APP_ROOT, 'public/index.html'), 'utf8')
    assert.doesNotMatch(html, /<script(?![^>]*\bsrc=)[^>]*>/i)
  })

  it('has no inline style attribute left in the document', () => {
    const html = readFileSync(path.join(APP_ROOT, 'public/index.html'), 'utf8')
    assert.doesNotMatch(html, /\sstyle="/i)
  })

  it('registers the service worker from the bundle, not the document', () => {
    const main = readFileSync(path.join(APP_ROOT, 'src/main.ts'), 'utf8')
    assert.match(main, /registerServiceWorker\(\)/)
  })
})
