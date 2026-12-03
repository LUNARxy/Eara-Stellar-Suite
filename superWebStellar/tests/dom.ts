/**
 * jsdom bootstrap for the `node --test` suites.
 *
 * DOMPurify needs a real DOM. The unit tests run under plain Node (no browser,
 * no test runner that ships jsdom), so this module installs a jsdom window on
 * the globals *as a side effect of being imported first*. Import it before
 * anything that imports DOMPurify:
 *
 *   import './dom'
 *   import { sanitizeCmsHtml } from '../src/services/sanitizeHtml'
 */
/* eslint-disable @typescript-eslint/no-var-requires, @typescript-eslint/no-explicit-any */
const { JSDOM } = require('jsdom') as {
  JSDOM: new (html?: string, options?: unknown) => { window: any }
}

const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'https://app.example.test/'
})

const globals = globalThis as any

if (!globals.window) {
  globals.window = dom.window
  globals.document = dom.window.document
  globals.Node = dom.window.Node
  globals.Element = dom.window.Element
  globals.HTMLElement = dom.window.HTMLElement
  globals.DOMParser = dom.window.DOMParser
  globals.NodeFilter = dom.window.NodeFilter
}

export const testWindow = dom.window
