/**
 * Stored-payload rendering tests for administrator views (security-hardening 11.1).
 *
 * The administrator app must show investor data as text. Two layers prove it:
 *
 *  1. The views that display investor records are rendered with hostile stored
 *     payloads (`<img onerror>`, `<script>`, quotes). The rendered markup must
 *     contain the payload escaped as text and no executable element.
 *  2. A static guard fails if any admin view or component reintroduces an HTML
 *     sink (`v-html`, jQuery `.html()`, `innerHTML`), so a view that is not
 *     rendered here cannot silently bypass the first check.
 *
 * Rendering uses Vue's SSR renderer with the real `<template>` block compiled
 * from the SFC, so no browser, jsdom or component-test framework is required.
 */
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'

import { formatMoney } from '../src/services/money'
import { compile } from '@vue/compiler-dom'
import { parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import { renderToString } from '@vue/server-renderer'

const APP_ROOT = path.resolve(__dirname, '..', '..')

function readSource(relativePath: string): string {
  return readFileSync(path.join(APP_ROOT, relativePath), 'utf8')
}

function listVueFiles(relativeDir: string): string[] {
  const absoluteDir = path.join(APP_ROOT, relativeDir)
  const entries = readdirSync(absoluteDir)
  const files: string[] = []

  for (const entry of entries) {
    const relativePath = path.posix.join(relativeDir, entry)
    if (statSync(path.join(APP_ROOT, relativePath)).isDirectory()) {
      files.push(...listVueFiles(relativePath))
    } else if (entry.endsWith('.vue')) {
      files.push(relativePath)
    }
  }
  return files
}

function compileTemplate(relativePath: string): (ctx: unknown, cache: unknown[]) => unknown {
  const { descriptor, errors } = parse(readSource(relativePath), { filename: relativePath })
  assert.deepEqual(errors, [], `${relativePath} has SFC parse errors`)
  assert.ok(descriptor.template, `${relativePath} has no template block`)

  const { code } = compile(descriptor.template.content, { mode: 'function' })
  return new Function('Vue', code)(Vue)
}

/** Render an SFC template with fake context, stubbing every child component. */
async function renderView(
  relativePath: string,
  data: Record<string, unknown>,
  componentNames: string[]
): Promise<string> {
  const render = compileTemplate(relativePath)
  const app = Vue.createSSRApp({ render, data: () => data })

  app.config.globalProperties.$t = (key: string) => `t:${key}`
  for (const name of componentNames) {
    // Render the slot so interpolated investor data inside a child still appears.
    app.component(name, {
      props: ['to', 'data_item'],
      setup: (_props: unknown, { slots }: { slots: Record<string, () => unknown> }) => () =>
        Vue.h('span', slots.default ? (slots.default() as never) : []),
    })
  }

  return renderToString(app)
}

const HOSTILE_INVESTOR = {
  user_id: 99,
  email: '<img src=x onerror="alert(1)">',
  name: '<script>alert(2)</script>',
  surname: "O'Brien \"Jr\", Ltd",
  value: 12.5,
  value_display: '12.50',
  currency: 'EUR',
  bic: '<svg onload=alert(3)>',
  iban: 'ES00 0000, "cuenta"',
}

describe('investor data is rendered as text', () => {
  it('InvestProfitsListView shows expanded profit rows literally', async () => {
    const html = await renderView(
      'src/views/InvestProfitsListView.vue',
      {
        VUE_APP_WHITE_LABEL_CURRENCY: '$',
        loading: false,
        profit: 0,
        is_completed: false,
        list_profits: [{ id: 7, date_profit: '2026-01-02T03:04:05', profit: 100 }],
        list_users: [],
        expanded_users: { 7: [HOSTILE_INVESTOR] },
        myFormatNumber: (value: unknown) => String(value),
        formatDate: (value: unknown) => String(value),
      },
      ['Menu', 'router-link']
    )

    assert.doesNotMatch(html, /<img/i)
    assert.doesNotMatch(html, /<script/i)
    assert.doesNotMatch(html, /<svg/i)

    assert.ok(html.includes('&lt;img src=x onerror=&quot;alert(1)&quot;&gt;'))
    assert.ok(html.includes('&lt;script&gt;alert(2)&lt;/script&gt;'))
    assert.ok(html.includes('&lt;svg onload=alert(3)&gt;'))
    // Quotes are text too: apostrophes stay literal, double quotes are escaped.
    assert.ok(html.includes('O&#39;Brien'))
    assert.ok(html.includes('&quot;Jr&quot;, Ltd'))
    assert.ok(html.includes('ES00 0000, &quot;cuenta&quot;'))
  })

  it('InvestCompletedListView shows investor rows literally', async () => {
    const html = await renderView(
      'src/views/InvestCompletedListView.vue',
      {
        VUE_APP_WHITE_LABEL_CURRENCY: '$',
        page_loaded: true,
        loading: false,
        invest_id: '42',
        is_completed: false,
        list_investors: [HOSTILE_INVESTOR],
        myFormatNumber: (value: unknown) => String(value),
        moneyDisplay: formatMoney,
        formatDate: (value: unknown) => String(value),
      },
      ['Menu', 'router-link']
    )

    assert.doesNotMatch(html, /<img/i)
    assert.doesNotMatch(html, /<script/i)
    assert.ok(html.includes('&lt;img src=x onerror=&quot;alert(1)&quot;&gt;'))
    assert.ok(html.includes('&lt;script&gt;alert(2)&lt;/script&gt;'))
  })
})

/** Views/components that display investor identity or settlement data. */
const INVESTOR_DATA_VIEWS: Array<{ file: string; fields: string[] }> = [
  {
    file: 'src/views/InvestProfitsListView.vue',
    fields: ['user.email', 'user.name', 'user.surname', 'user.bic', 'user.iban'],
  },
  {
    file: 'src/views/InvestCompletedListView.vue',
    fields: ['item.email', 'item.name', 'item.bic', 'item.iban'],
  },
  { file: 'src/views/UsersListView.vue', fields: ['item.email'] },
  { file: 'src/views/InvestProjectsUserInvestListView.vue', fields: ['item.email'] },
  { file: 'src/views/InvestProjectsUserGroupInvestListView.vue', fields: ['item.email'] },
  { file: 'src/views/InvestProjectsUserRefundListView.vue', fields: ['item.email', 'email_select'] },
  { file: 'src/views/InvestProjectsUserWhitelistListView.vue', fields: ['item.email'] },
  {
    file: 'src/components/ProfileKYC.vue',
    fields: ['data_item.name', 'data_item.email', 'data_item.kyc_no_valid_reason'],
  },
  { file: 'src/components/TableInvestHistory.vue', fields: ['item.email', 'item.name', 'item.surname'] },
]

/** Any API that turns a string into markup instead of text. */
const HTML_SINK = /(?:\.html\s*\(|innerHTML|outerHTML|insertAdjacentHTML|document\.write)/

describe('admin markup safety guard', () => {
  it('no admin view or component writes investor data through an HTML sink', () => {
    const files = [...listVueFiles('src/views'), ...listVueFiles('src/components')]

    for (const file of files) {
      const sink = readSource(file).match(HTML_SINK)
      assert.equal(sink, null, `${file} uses an HTML sink: ${sink?.[0]}`)
    }
  })

  it('v-html is never bound to an investor field', () => {
    const files = [...listVueFiles('src/views'), ...listVueFiles('src/components')]

    for (const file of files) {
      for (const match of readSource(file).matchAll(/v-html="([^"]*)"/g)) {
        assert.doesNotMatch(
          match[1],
          /(email|surname|bic|iban|wallet|dni|nif|company|address)/i,
          `${file} binds v-html to investor data: ${match[1]}`
        )
      }
    }
  })

  it('every investor-data view renders its fields with interpolation', () => {
    for (const { file, fields } of INVESTOR_DATA_VIEWS) {
      const source = readSource(file)
      for (const field of fields) {
        const interpolation = new RegExp('\\{\\{\\s*' + field.replace(/\./g, '\\.') + '\\s*\\}\\}')
        assert.ok(
          interpolation.test(source),
          `${file} does not interpolate ${field}`
        )
      }
    }
  })

  it('wallet and personal-data fields are bound with Vue bindings, not markup', () => {
    // The wallet is read-only: it can only change through a signed challenge.
    assert.match(readSource('src/components/ProfileWallet.vue'), /:value="wallet_address"/)
    const personalData = readSource('src/components/ProfilePersonalData.vue')
    assert.match(personalData, /v-model="data_item\.name"/)
    assert.match(personalData, /v-model="data_item\.dni"/)
    assert.match(personalData, /v-model="data_item\.company_name"/)
  })

  it('the shared alert helper writes text, not HTML', () => {
    const source = readSource('src/functions.ts')
    assert.match(source, /alert_text\.textContent = msg/)
    assert.doesNotMatch(source, /alert_text\.innerHTML/)
    assert.doesNotMatch(source, /modal_alert_header\.innerHTML/)
  })
})
