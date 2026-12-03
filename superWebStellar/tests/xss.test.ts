/**
 * Residual XSS sinks in the investor app.
 *
 * Alert and countdown helpers used to write to `innerHTML`. Values such as a
 * backend error message can contain markup, so the fix is a literal text write:
 * `<img onerror=...>` must appear as text and create no node.
 */
import './dom'

import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'

import { appendIcon, resetElement, setText } from '../src/services/domText'

describe('DOM text helpers', () => {
  it('writes markup as text and creates no element', () => {
    const element = document.createElement('div')
    const payload = '<img src=x onerror="alert(1)"><script>alert(2)</script>'

    setText(element, payload)

    assert.equal(element.childNodes.length, 1)
    assert.equal(element.firstChild?.nodeType, 3, 'only a text node may be created')
    assert.equal(element.textContent, payload)
    assert.equal(element.querySelector('img'), null)
    assert.equal(element.querySelector('script'), null)
  })

  it('renders a missing value as empty text', () => {
    const element = document.createElement('div')
    element.textContent = 'stale'

    setText(element, null)

    assert.equal(element.textContent, '')
  })

  it('appends icons as real elements with a fixed ligature', () => {
    const element = document.createElement('div')
    appendIcon(element, '<img onerror=alert(1)>')

    const icon = element.firstElementChild
    assert.ok(icon)
    assert.equal(icon?.tagName, 'I')
    assert.equal(icon?.className, 'material-icons')
    assert.equal(icon?.textContent, '<img onerror=alert(1)>')
    assert.equal(element.querySelector('img'), null)
  })

  it('resets an element without re-parsing its markup', () => {
    const parent = document.createElement('div')
    const original = document.createElement('span')
    original.textContent = '<b>literal</b>'
    original.setAttribute('data-state', 'old')
    parent.appendChild(original)

    resetElement(original)

    const fresh = parent.firstElementChild
    assert.notEqual(fresh, original)
    assert.equal(fresh?.textContent, '<b>literal</b>')
    assert.equal(fresh?.querySelector('b'), null)
    assert.equal(fresh?.getAttribute('data-state'), 'old')
  })
})

describe('functions.ts has no HTML sink', () => {
  const source = readFileSync(path.resolve(__dirname, '..', '..', 'src', 'functions.ts'), 'utf8')

  it('never assigns innerHTML or outerHTML', () => {
    assert.doesNotMatch(source, /\.innerHTML\s*=/)
    assert.doesNotMatch(source, /\.outerHTML\s*=/)
  })

  it('never inserts HTML strings or writes a document', () => {
    assert.doesNotMatch(source, /insertAdjacentHTML\s*\(/)
    assert.doesNotMatch(source, /document\.write\s*\(/)
  })
})
