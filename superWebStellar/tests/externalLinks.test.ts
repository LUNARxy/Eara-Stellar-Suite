/**
 * External links carry API/CMS data (news URLs, LinkedIn, documents, scan
 * hashes). Only absolute http(s) URLs may reach `href`, and every new tab must
 * drop the opener and the referrer.
 */
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'

import { SAFE_EXTERNAL_REL, safeExternalUrl } from '../src/services/safeUrl'

describe('safeExternalUrl', () => {
  it('accepts absolute http and https URLs', () => {
    assert.equal(safeExternalUrl('https://example.test/news'), 'https://example.test/news')
    assert.equal(safeExternalUrl('http://example.test/a?b=1#c'), 'http://example.test/a?b=1#c')
    assert.equal(safeExternalUrl('  https://example.test/trimmed  '), 'https://example.test/trimmed')
  })

  it('refuses javascript:, data:, vbscript: and file: URLs', () => {
    for (const value of [
      'javascript:alert(1)',
      'JavaScript:alert(1)',
      'data:text/html,<script>alert(1)</script>',
      'vbscript:msgbox(1)',
      'file:///etc/passwd',
    ]) {
      assert.equal(safeExternalUrl(value), null, `accepted ${value}`)
    }
  })

  it('refuses relative, protocol-relative and malformed values', () => {
    for (const value of ['/v1/public/kyc/documents/1', '//example.test/x', 'example.test', '', '   ', null, undefined]) {
      assert.equal(safeExternalUrl(value), null, `accepted ${String(value)}`)
    }
  })

  it('exposes the rel required on new tabs', () => {
    assert.equal(SAFE_EXTERNAL_REL, 'noopener noreferrer')
  })
})

describe('every target=_blank link is safe', () => {
  const workspace = path.resolve(__dirname, '..', '..', '..')

  function vueFiles(dir: string): string[] {
    return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
      const absolute = path.join(dir, entry.name)
      if (entry.isDirectory()) {
        return vueFiles(absolute)
      }
      return entry.isFile() && entry.name.endsWith('.vue') ? [absolute] : []
    })
  }

  function offenders(app: string): string[] {
    const src = path.join(workspace, app, 'src')
    const found: string[] = []

    for (const file of vueFiles(src)) {
      const source = readFileSync(file, 'utf8')
      for (const match of source.matchAll(/<a\b[^>]*>/g)) {
        const tag = match[0]
        if (!tag.includes('target="_blank"')) {
          continue
        }
        const relative = path.relative(workspace, file)
        if (!/rel="noopener noreferrer"/.test(tag)) {
          found.push(`${relative}: missing rel="noopener noreferrer"`)
        }
        if (!/:href="[^"]*(?:safeExternalUrl|scanUrl)\(/.test(tag)) {
          found.push(`${relative}: href does not go through safeExternalUrl/scanUrl`)
        }
      }
    }

    return found
  }

  it('investor app validates the scheme and drops the opener', () => {
    assert.deepEqual(offenders('superWebStellar'), [])
  })

  it('admin app validates the scheme and drops the opener', () => {
    assert.deepEqual(offenders('superWebAdminStellar'), [])
  })
})
