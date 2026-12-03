/**
 * CMS HTML sanitization and the rendering rules around it (task 11.3).
 *
 * Three layers are pinned here:
 *
 *  1. DOMPurify with the strict allowlist removes `script`, `on*`,
 *     `javascript:`, `iframe`, `style` and SVG payloads;
 *  2. the rendered result contains no executable node — asserted by walking the
 *     sanitized markup with jsdom and looking for elements/attributes that
 *     could run;
 *  3. no view or component reintroduces a raw `v-html` sink: CMS markup goes
 *     through `<SafeHtml>` and investor/KYC values are interpolated as text.
 *
 * The third check is static on purpose: a new view that forgets the rule must
 * fail here, even if no render test covers it.
 */
import './dom'

import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'

import { sanitizeCmsHtml, CMS_ALLOWED_TAGS } from '../src/services/sanitizeHtml'
import { compile } from '@vue/compiler-dom'
import { parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import { renderToString } from 'vue/server-renderer'

const APP_ROOT = path.resolve(__dirname, '..', '..')

/** Every payload the spec names, plus the usual obfuscations. */
const PAYLOADS = [
  '<script>alert(1)</script>',
  '<SCRIPT SRC=//evil.example/x.js></SCRIPT>',
  '<div onclick="alert(1)">hola</div>',
  '<img src=x onerror="alert(1)">',
  '<a href="javascript:alert(1)">link</a>',
  '<a href="JaVaScRiPt:alert(1)">link</a>',
  '<a href="java\tscript:alert(1)">link</a>',
  '<a href="//evil.example/x">link</a>',
  '<iframe src="https://evil.example"></iframe>',
  '<iframe srcdoc="<script>alert(1)</script>"></iframe>',
  '<style>body{background:url(javascript:alert(1))}</style><p>ok</p>',
  '<p style="position:fixed;top:0">ok</p>',
  '<svg onload="alert(1)"><circle r="1"/></svg>',
  '<svg><script>alert(1)</script></svg>',
  '<math><mtext><script>alert(1)</script></mtext></math>',
  '<object data="x"></object><embed src="x">',
  '<form action="//evil"><input name="x"></form>',
  '<template><script>alert(1)</script></template>',
  '<a href="data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==">x</a>',
  '<img src="data:image/svg+xml;base64,PHN2ZyBvbmxvYWQ9YWxlcnQoMSk+" alt="x">',
  '<div onmouseover="alert(1)" onfocus="alert(2)">x</div>'
]

/** Elements and attributes that would make the output executable. */
const DANGEROUS_ELEMENTS = new Set([
  'script',
  'style',
  'iframe',
  'frame',
  'frameset',
  'object',
  'embed',
  'applet',
  'form',
  'input',
  'button',
  'textarea',
  'select',
  'svg',
  'math',
  'template',
  'link',
  'meta',
  'base'
])

function dangerousNodes(markup: string): string[] {
  const container = document.createElement('div')
  container.innerHTML = markup
  const found: string[] = []

  container.querySelectorAll('*').forEach((element) => {
    const tag = element.tagName.toLowerCase()
    if (DANGEROUS_ELEMENTS.has(tag)) {
      found.push(`<${tag}>`)
    }
    for (const attribute of Array.from(element.attributes)) {
      const name = attribute.name.toLowerCase()
      const value = attribute.value.trim().toLowerCase()
      if (name.startsWith('on')) {
        found.push(`${tag}[${name}]`)
      }
      if (name === 'style' || name === 'srcset' || name === 'formaction') {
        found.push(`${tag}[${name}]`)
      }
      if ((name === 'href' || name === 'src') && /^\s*(javascript|vbscript|data):/i.test(value)) {
        found.push(`${tag}[${name}=${value.slice(0, 20)}]`)
      }
    }
  })

  return found
}

describe('CMS sanitizer removes executable payloads', () => {
  for (const payload of PAYLOADS) {
    it(`neutralises ${payload.slice(0, 48)}`, () => {
      const clean = sanitizeCmsHtml(payload)
      assert.deepEqual(
        dangerousNodes(clean),
        [],
        `sanitized output still contains a dangerous node: ${clean}`
      )
      assert.doesNotMatch(clean, /<script/i)
      assert.doesNotMatch(clean, /\son\w+\s*=/i)
      assert.doesNotMatch(clean, /javascript:/i)
    })
  }

  it('keeps the allowlisted formatting', () => {
    const clean = sanitizeCmsHtml(
      '<p>Hola <strong>mundo</strong> <em>!</em></p><ul><li>uno</li></ul><a href="https://example.com">x</a>'
    )
    assert.match(clean, /<p>Hola <strong>mundo<\/strong>/)
    assert.match(clean, /<li>uno<\/li>/)
    assert.match(clean, /href="https:\/\/example.com"/)
  })

  it('drops class, id and data-* attributes (no CSS hooks for injected markup)', () => {
    const clean = sanitizeCmsHtml('<div class="x" id="y" data-z="1">hola</div>')
    assert.equal(clean, '<div>hola</div>')
  })

  it('never returns raw markup when the value is not a string', () => {
    assert.equal(sanitizeCmsHtml(null), '')
    assert.equal(sanitizeCmsHtml(undefined), '')
    assert.equal(sanitizeCmsHtml(''), '')
  })

  it('exposes the allowlist as data so the backend list can be compared', () => {
    assert.ok(CMS_ALLOWED_TAGS.includes('p'))
    assert.ok(!(CMS_ALLOWED_TAGS as readonly string[]).includes('script'))
    assert.ok(!(CMS_ALLOWED_TAGS as readonly string[]).includes('iframe'))
  })
})

/**
 * Render the real `<SafeHtml>` template with hostile payloads. This is the
 * closest thing to "the browser shows this" that runs without a browser: the
 * SFC's own template is compiled, the sanitizer runs, and the produced markup is
 * parsed back to look for executable nodes.
 */
async function renderSafeHtml(payload: string, tag = 'div'): Promise<string> {
  const relativePath = 'src/components/SafeHtml.vue'
  const source = readFileSync(path.join(APP_ROOT, relativePath), 'utf8')
  const { descriptor, errors } = parse(source, { filename: relativePath })
  assert.deepEqual(errors, [], 'SafeHtml.vue has SFC parse errors')
  assert.ok(descriptor.template, 'SafeHtml.vue has no template block')

  const { code } = compile(descriptor.template.content, { mode: 'function' })
  const render = new Function('Vue', code)(Vue) as (
    ctx: unknown,
    cache: unknown[]
  ) => unknown

  const app = Vue.createSSRApp({
    render,
    data: () => ({ tag, clean: sanitizeCmsHtml(payload) })
  })
  return renderToString(app)
}

function listVueFiles(relativeDir: string): string[] {
  const absolute = path.join(APP_ROOT, relativeDir)
  const files: string[] = []
  for (const entry of readdirSync(absolute)) {
    const relativePath = path.posix.join(relativeDir, entry)
    if (statSync(path.join(APP_ROOT, relativePath)).isDirectory()) {
      files.push(...listVueFiles(relativePath))
    } else if (entry.endsWith('.vue')) {
      files.push(relativePath)
    }
  }
  return files
}

/** Fields a CMS endpoint owns; these must go through `<SafeHtml>`. */
const CMS_FIELDS = /(summary|description|proposal_to_investors|comment)\b/i

describe('rendering rules', () => {
  it('v-html only exists inside SafeHtml.vue', () => {
    const offenders: string[] = []
    for (const file of [...listVueFiles('src/views'), ...listVueFiles('src/components')]) {
      if (file.endsWith('SafeHtml.vue')) {
        continue
      }
      const source = readFileSync(path.join(APP_ROOT, file), 'utf8')
      for (const match of source.matchAll(/v-html="([^"]*)"/g)) {
        // Static translations are build-time content, not a stored payload.
        if (/^\$t\(/.test(match[1])) {
          continue
        }
        offenders.push(`${file}: v-html="${match[1]}"`)
      }
    }
    assert.deepEqual(offenders, [])
  })

  it('CMS fields are passed to SafeHtml, never interpolated as markup', () => {
    const offenders: string[] = []
    for (const file of [...listVueFiles('src/views'), ...listVueFiles('src/components')]) {
      const source = readFileSync(path.join(APP_ROOT, file), 'utf8')
      for (const match of source.matchAll(/<[^>]*v-html="[^"]*"/g)) {
        if (CMS_FIELDS.test(match[0])) {
          offenders.push(`${file}: ${match[0].slice(0, 80)}`)
        }
      }
    }
    assert.deepEqual(offenders, [])
  })

  it('SafeHtml is the only component that writes sanitized markup', () => {
    const source = readFileSync(path.join(APP_ROOT, 'src/components/SafeHtml.vue'), 'utf8')
    assert.match(source, /v-html="clean"/)
    assert.match(source, /sanitizeCmsHtml/)
  })

  it('KYC text is interpolated, never bound to an HTML sink', () => {
    const offenders: string[] = []
    for (const file of [...listVueFiles('src/views'), ...listVueFiles('src/components')]) {
      const source = readFileSync(path.join(APP_ROOT, file), 'utf8')
      if (/v-html="[^"]*kyc/i.test(source)) {
        offenders.push(`${file}: v-html bound to a KYC field`)
      }
      // Only the template matters: a field assigned in <script> is not rendered.
      const template = source.slice(0, source.indexOf('</template>'))
      if (/kyc_no_valid_reason/.test(template) && !/\{\{\s*[^}]*kyc_no_valid_reason/.test(template)) {
        const usesTextarea = /<textarea[^>]*v-model="[^"]*kyc_no_valid_reason/.test(template)
        if (!usesTextarea) {
          offenders.push(`${file}: kyc_no_valid_reason is not interpolated`)
        }
      }
    }
    assert.deepEqual(offenders, [])
  })

  it('SafeHtml renders hostile CMS content without executable nodes', async () => {
    for (const payload of PAYLOADS) {
      const html = await renderSafeHtml(payload)
      assert.deepEqual(
        dangerousNodes(html),
        [],
        `rendered SafeHtml output still contains a dangerous node: ${html}`
      )
      assert.doesNotMatch(html, /<script/i)
      assert.doesNotMatch(html, /javascript:/i)
    }
  })

  it('SafeHtml keeps the allowlisted markup visible', async () => {
    const html = await renderSafeHtml('<p>Hola <strong>mundo</strong></p><script>x</script>')
    assert.match(html, /<p>Hola <strong>mundo<\/strong><\/p>/)
    assert.doesNotMatch(html, /<script/i)
  })

  it('SafeHtml renders nothing when there is no value', async () => {
    const html = await renderSafeHtml(null as unknown as string)
    assert.doesNotMatch(html, /<p>|<img|<a /)
  })
})
