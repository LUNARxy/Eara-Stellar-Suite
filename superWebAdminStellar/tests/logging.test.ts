/**
 * Sensitive-logging tests (security-hardening 12.6, client-api-contract spec:
 * "Sensitive values are never written to the console").
 *
 * Covers both halves of the control:
 *
 *  - the `no-sensitive-logging` lint rule, loaded the same way the linter loads
 *    it (`eslint-rules/`), fails on a fixture violation and passes on clean code;
 *  - the redacting logger masks signatures, keys, tokens and payload bodies, and
 *    truncates anything that would be a full dump.
 *
 * A coarse source scan then proves nothing in `src/` bypasses both by calling
 * the console directly.
 */
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'

/* eslint-disable @typescript-eslint/no-var-requires, @typescript-eslint/no-explicit-any */
const { Linter } = require('eslint') as any
const rule = require('../../eslint-rules/no-sensitive-logging') as any
/* eslint-enable @typescript-eslint/no-var-requires, @typescript-eslint/no-explicit-any */

import { isSensitiveKey, logger, redact, redactText } from '../src/services/logger'

const FIXTURE_PARSER_OPTIONS = { ecmaVersion: 2020, sourceType: 'module' as const }

/** Run the real rule over a code string. */
function lint(code: string): string[] {
  const linter = new Linter()
  linter.defineRule('no-sensitive-logging', rule)
  return linter
    .verify(code, {
      parserOptions: FIXTURE_PARSER_OPTIONS,
      rules: { 'no-sensitive-logging': 'error' },
    })
    .map((message: { message: string }) => message.message)
}

const SIGNATURE_HEX = 'ab'.repeat(64)
const STELLAR_SECRET = 'S' + 'A'.repeat(55)
const JWT = 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U'

describe('no-sensitive-logging lint rule: violations fail', () => {
  const violations: Array<[string, string]> = [
    ['the signature response itself', "console.debug('Stellar signature response:', sigData)"],
    ['a plain signature identifier', "console.log(signature)"],
    ['the access token', "console.log(store.state.token)"],
    ['a response body', "console.log(response.data)"],
    ['a request payload', "console.log('payload', payload)"],
    ['an inline object literal', 'console.log({ uid: 1, amount: 10 })'],
    ['an inline array literal', 'console.log([uid, amount])'],
    ['an interpolated signature', 'console.debug(`signature=${sigHex}`)'],
    ['a JWT literal', `console.log('${JWT}')`],
    ['a Stellar secret seed literal', `console.error('${STELLAR_SECRET}')`],
    ['a bearer header literal', "console.warn('Authorization: Bearer abcdefghijklmnop')"],
    ['a 64-byte hex signature literal', `console.log('${SIGNATURE_HEX}')`],
    ['a PEM block', "console.log('-----BEGIN PRIVATE KEY-----')"],
    ['a private key member', 'console.log(wallet.privateKey)'],
    ['a csrf value', 'console.info(csrf)'],
    ['a nested secret property', 'console.log(req.headers.authorization)'],
    ['a whole header bag', 'console.log(headers)'],
  ]

  for (const [label, code] of violations) {
    it(`rejects ${label}`, () => {
      const messages = lint(code)
      assert.equal(messages.length, 1, `${code} was not reported`)
      assert.match(messages[0], /redacting logger/)
    })
  }

  it('reports once per call, not once per argument', () => {
    assert.equal(lint("console.log('mint', sigData, response.data)").length, 1)
  })
})

describe('no-sensitive-logging lint rule: clean code passes', () => {
  const clean: Array<[string, string]> = [
    ['the redacting logger with a non-sensitive field', "logger.debug('stellar.mint.prepared', { invest_id: investId })"],
    ['a plain diagnostic message', "console.warn('contract state unavailable')"],
    ['an error through the logger', "logger.error('governance.action.failed', error)"],
    ['a status code read off a response', 'console.error(err.response.status)'],
    ['a zero-argument debug call', 'console.debug()'],
    ['a numeric amount', 'logger.info("mint", { amount: 10 })'],
    ['a commented-out console call', "// console.log(sigData)\nlogger.debug('noop')"],
    ['a name that merely contains a sensitive word', "console.log(design)"],
    ['a transaction hash', "console.log(tx_hash)"],
    ['a doc comment', "/** console.log(response.data) is forbidden */\nconst x = 1"],
  ]

  for (const [label, code] of clean) {
    it(`accepts ${label}`, () => {
      assert.deepEqual(lint(code), [])
    })
  }
})

describe('redactText', () => {
  it('masks credential-shaped values inside free text', () => {
    assert.equal(redactText(SIGNATURE_HEX), '[redacted]')
    assert.equal(redactText(`sig=${SIGNATURE_HEX}`), 'sig=[redacted]')
    assert.equal(redactText(`token ${JWT}`), 'token [redacted]')
    assert.equal(redactText(`seed ${STELLAR_SECRET}`), 'seed [redacted]')
    assert.equal(redactText('Authorization: Bearer abcdefghijkl'), 'Authorization: [redacted]')
    assert.equal(redactText('-----BEGIN PRIVATE KEY-----abc'), '[redacted]abc')
  })

  it('leaves ordinary diagnostics alone', () => {
    assert.equal(redactText('Simulation failed: user_mint_with_token'), 'Simulation failed: user_mint_with_token')
    assert.equal(redactText('a1b2c3d4'), 'a1b2c3d4')
  })

  it('truncates long text instead of echoing it', () => {
    const long = 'x'.repeat(500)
    const redacted = redactText(long)
    assert.equal(redacted.length < long.length, true)
    assert.match(redacted, /\[truncated\]$/)
  })
})

describe('redact', () => {
  it('replaces values under sensitive key names', () => {
    assert.deepEqual(
      redact({
        invest_id: 7,
        signature: SIGNATURE_HEX,
        sigData: { uid: 1 },
        access_token: JWT,
        contract_address: 'CABC',
      }),
      {
        invest_id: 7,
        signature: '[redacted]',
        sigData: '[redacted]',
        access_token: '[redacted]',
        contract_address: 'CABC',
      }
    )
  })

  it('only treats whole words as sensitive, so `design` and `tx_hash` survive', () => {
    assert.equal(isSensitiveKey('sigData'), true)
    assert.equal(isSensitiveKey('private_key'), true)
    assert.equal(isSensitiveKey('access_token'), true)
    assert.equal(isSensitiveKey('design'), false)
    assert.equal(isSensitiveKey('signal'), false)
    assert.equal(isSensitiveKey('tx_hash'), false)
    assert.equal(isSensitiveKey('contract_address'), false)
    assert.deepEqual(redact({ design: 'x', tx_hash: 'ab', signal: 2 }), { design: 'x', tx_hash: 'ab', signal: 2 })
  })

  it('redacts nested objects and arrays', () => {
    assert.deepEqual(redact({ user: { name: 'Ana', password: 'hunter2' } }), {
      user: { name: 'Ana', password: '[redacted]' },
    })
    assert.deepEqual(redact([{ token: 'abc' }, 2]), [{ token: '[redacted]' }, 2])
  })

  it('caps depth, breadth and text length so a payload cannot be dumped', () => {
    // Deep chain
    assert.deepEqual(redact({ a: { b: { c: { d: { e: 1 } } } } }), {
      a: { b: { c: { d: '[truncated]' } } },
    })

    // Wide object
    const wide: Record<string, number> = {}
    for (let i = 0; i < 30; i++) {
      wide[`field_${i}`] = i
    }
    const redactedWide = redact(wide) as Record<string, unknown>
    assert.equal(Object.keys(redactedWide).length, 17)
    assert.match(String(redactedWide['[truncated]']), /^\+14$/)

    // Long array
    const redactedArray = redact(new Array(20).fill(1)) as unknown[]
    assert.equal(redactedArray.length, 9)
    assert.equal(redactedArray[8], '[truncated] +12')
  })

  it('keeps the error name and message but not the stack', () => {
    const error = new Error(`signing failed for ${SIGNATURE_HEX}`)
    const redacted = redact(error) as Record<string, unknown>

    assert.equal(redacted.name, 'Error')
    assert.equal(redacted.message, 'signing failed for [redacted]')
    assert.equal('stack' in redacted, false)
  })

  it('passes scalars through', () => {
    assert.equal(redact(0), 0)
    assert.equal(redact(false), false)
    assert.equal(redact(null), null)
    assert.equal(redact(BigInt(10)), '10')
  })
})

describe('logger output', () => {
  function capture(level: 'debug' | 'info' | 'warn' | 'error', run: () => void): unknown[][] {
    const original = console[level]
    const lines: unknown[][] = []
    console[level] = (...args: unknown[]) => {
      lines.push(args)
    }
    try {
      run()
    } finally {
      console[level] = original
    }
    return lines
  }

  it('never prints a signature it is given under a sensitive key', () => {
    const lines = capture('debug', () => {
      logger.debug('stellar.mint.signature_received', { uid: 12, signature: SIGNATURE_HEX, sigData: { sig: SIGNATURE_HEX } })
    })

    assert.equal(lines.length, 1)
    const printed = JSON.stringify(lines[0])
    assert.equal(printed.includes(SIGNATURE_HEX), false)
    assert.match(printed, /\[redacted\]/)
    assert.match(printed, /stellar\.mint\.signature_received/)
  })

  it('never prints a token or an authorization header', () => {
    const lines = capture('error', () => {
      logger.error('request.failed', { headers: { authorization: `Bearer ${JWT}` }, access_token: JWT })
    })

    assert.equal(JSON.stringify(lines[0]).includes(JWT), false)
  })

  it('prints only an error code and message for an exception', () => {
    const error = Object.assign(new Error('boom'), { code: 'E_TIMEOUT' })
    const lines = capture('warn', () => logger.warn('stellar.payment.failed', error))

    assert.deepEqual(lines[0][1], { name: 'Error', message: 'boom', code: 'E_TIMEOUT' })
  })

  it('stays quiet for debug output in a production build', () => {
    const previous = process.env.NODE_ENV
    process.env.NODE_ENV = 'production'
    try {
      const lines = capture('debug', () => logger.debug('stellar.mint.prepared', { invest_id: 1 }))
      assert.equal(lines.length, 0)

      const errors = capture('error', () => logger.error('stellar.mint.failed', { code: 'X' }))
      assert.equal(errors.length, 1)
    } finally {
      process.env.NODE_ENV = previous
    }
  })
})

describe('source guard: no direct console output in application code', () => {
  const APP_ROOT = path.resolve(__dirname, '..', '..')
  const ALLOWED = path.join('src', 'services', 'logger.ts')

  function sourceFiles(relativeDir: string): string[] {
    const absoluteDir = path.join(APP_ROOT, relativeDir)
    return readdirSync(absoluteDir).flatMap((entry) => {
      const relativePath = path.posix.join(relativeDir, entry)
      const absolutePath = path.join(APP_ROOT, relativePath)
      if (statSync(absolutePath).isDirectory()) {
        return sourceFiles(relativePath)
      }
      return /\.(ts|vue)$/.test(entry) ? [relativePath] : []
    })
  }

  const COMMENT = /^\s*(\/\/|\/\*|\*|<!--)/

  it('every source file except the logger avoids the console', () => {
    const offenders: string[] = []

    for (const relativePath of sourceFiles('src')) {
      if (relativePath === ALLOWED) {
        continue
      }
      const lines = readFileSync(path.join(APP_ROOT, relativePath), 'utf8').split('\n')
      lines.forEach((line, index) => {
        if (COMMENT.test(line)) {
          return
        }
        if (/\bconsole\s*[.[]/.test(line)) {
          offenders.push(`${relativePath}:${index + 1}`)
        }
      })
    }

    assert.deepEqual(offenders, [])
  })
})
