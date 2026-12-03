/**
 * jsdom bootstrap for the `node --test` suites (task 12.4).
 *
 * `Http-common` is imported by the API-client test because the point is to
 * exercise the real shared client, not a copy of it. That module (and the Vuex
 * store it reads the token from) expects `window` and `document`, so this file
 * installs a jsdom window on the globals as a side effect of being imported
 * first:
 *
 *   import './dom'
 *   import http from '../src/services/Http-common'
 */
/* eslint-disable @typescript-eslint/no-var-requires, @typescript-eslint/no-explicit-any */
const { JSDOM } = require('jsdom') as {
  JSDOM: new (html?: string, options?: unknown) => { window: any }
}

const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'https://admin.example.test/'
})

const globals = globalThis as any

if (!globals.window) {
  globals.window = dom.window
  globals.document = dom.window.document
  globals.localStorage = dom.window.localStorage
  globals.Node = dom.window.Node
  globals.Element = dom.window.Element
  globals.HTMLElement = dom.window.HTMLElement
  globals.DOMParser = dom.window.DOMParser
  globals.NodeFilter = dom.window.NodeFilter
}

export const testWindow = dom.window
