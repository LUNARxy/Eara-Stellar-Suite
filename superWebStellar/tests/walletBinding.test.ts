/**
 * Wallet binding contract tests.
 *
 * The wallet is bound with a signed challenge, never with a plain wallet write:
 * the retired `PUT /users/wallet` must not come back, the two binding endpoints
 * must be called as JSON, and the signature Freighter returns must reach the
 * backend exactly as it was produced (base64, never a hex/hash re-encoding).
 */
import './alias'
import './dom'

import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import path from 'node:path'
import { beforeEach, describe, it } from 'node:test'

import http from '../src/services/Http-common'
import UserServices from '../src/services/UserServices'

const APP_ROOT = path.resolve(__dirname, '..', '..')
const WALLET = 'G' + 'A'.repeat(55)

interface CapturedRequest {
  method?: string
  url?: string
  data?: unknown
}

let captured: CapturedRequest[] = []

beforeEach(() => {
  captured = []
  ;(http.defaults as { adapter?: unknown }).adapter = async (config: CapturedRequest & Record<string, unknown>) => {
    captured.push({ method: config.method, url: config.url, data: config.data })
    return { data: {}, status: 200, statusText: 'OK', headers: {}, config }
  }
})

describe('wallet binding requests', () => {
  it('asks for a challenge with the wallet as JSON', async () => {
    await UserServices.requestWalletBindingChallenge(WALLET)

    assert.equal(captured.length, 1)
    assert.equal(captured[0].method, 'post')
    assert.equal(captured[0].url, 'v1/private/wallet/binding/challenge')
    assert.deepEqual(JSON.parse(String(captured[0].data)), { wallet: WALLET })
  })

  it('submits the challenge fields and the base64 signature untouched', async () => {
    const signature = 'AbC+/def=='
    await UserServices.bindWallet({
      wallet: WALLET,
      nonce: 'a'.repeat(64),
      issued_at: 1764680400,
      expires_at: 1764680700,
      signature,
    })

    assert.equal(captured.length, 1)
    assert.equal(captured[0].method, 'post')
    assert.equal(captured[0].url, 'v1/private/wallet/binding')

    const body = JSON.parse(String(captured[0].data))
    assert.equal(body.signature, signature)
    assert.deepEqual(Object.keys(body).sort(), [
      'expires_at',
      'issued_at',
      'nonce',
      'signature',
      'wallet',
    ])
  })

  it('refreshes the session and replays the binding when the access token expired (401)', async () => {
    const calls: string[] = []
    let bindingCalls = 0
    ;(http.defaults as { adapter?: unknown }).adapter = async (
      config: { url?: string } & Record<string, unknown>
    ) => {
      calls.push(String(config.url))
      if (config.url === 'v1/private/wallet/binding') {
        bindingCalls += 1
        if (bindingCalls === 1) {
          throw {
            message: 'Request failed with status code 401',
            code: 'ERR_BAD_REQUEST',
            config,
            response: { status: 401, statusText: 'Unauthorized', headers: {}, data: {}, config },
          }
        }
        return { data: { wallet: WALLET }, status: 200, statusText: 'OK', headers: {}, config }
      }
      return { data: { access_token: 'fresh' }, status: 200, statusText: 'OK', headers: {}, config }
    }

    const response = await UserServices.bindWallet({
      wallet: WALLET,
      nonce: 'a'.repeat(64),
      issued_at: 1,
      expires_at: 2,
      signature: 'AbC+/def==',
    })

    assert.deepEqual(calls, [
      'v1/private/wallet/binding',
      'v1/public/login/access_token_refresh',
      'v1/private/wallet/binding',
    ])
    assert.equal((response as { data?: { wallet?: string } }).data?.wallet, WALLET)
  })

  it('reports a rejected signature (422) without refreshing the session', async () => {
    const calls: string[] = []
    ;(http.defaults as { adapter?: unknown }).adapter = async (
      config: { url?: string } & Record<string, unknown>
    ) => {
      calls.push(String(config.url))
      throw {
        message: 'Request failed with status code 422',
        code: 'ERR_BAD_REQUEST',
        config,
        response: {
          status: 422,
          statusText: 'Unprocessable',
          headers: {},
          data: { error_code: 'invalid_signature', message: 'server.Invalid signature' },
          config,
        },
      }
    }

    await assert.rejects(
      UserServices.bindWallet({
        wallet: WALLET,
        nonce: 'a'.repeat(64),
        issued_at: 1,
        expires_at: 2,
        signature: 'AbC+/def==',
      }),
      (error: unknown) => {
        assert.equal((error as { status?: number }).status, 422)
        return true
      }
    )
    assert.deepEqual(calls, ['v1/private/wallet/binding'])
  })
})

describe('wallet binding is the only wallet write', () => {
  function sourceFiles(dir: string): string[] {
    return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
      const absolute = path.join(dir, entry.name)
      if (entry.isDirectory()) {
        return sourceFiles(absolute)
      }
      return entry.isFile() && /\.(ts|vue)$/.test(entry.name) ? [absolute] : []
    })
  }

  it('no source file calls the retired users/wallet endpoint', () => {
    const offenders = sourceFiles(path.join(APP_ROOT, 'src')).filter((file) =>
      /users\/wallet/.test(readFileSync(file, 'utf8'))
    )
    assert.deepEqual(offenders, [])
  })

  it('the KYC view signs the challenge instead of sending a wallet', () => {
    const view = readFileSync(path.join(APP_ROOT, 'src/views/dashboard/UserKYCView.vue'), 'utf8')

    assert.doesNotMatch(view, /sendWallet/)
    assert.match(view, /requestWalletBindingChallenge/)
    assert.match(view, /signWalletBindingMessage/)
    assert.match(view, /UserServices\.bindWallet/)
  })

  it('the Stellar service signs the canonical message with SEP-53 and keeps base64', () => {
    const service = readFileSync(path.join(APP_ROOT, 'src/services/stellar/StellarService.ts'), 'utf8')

    assert.match(service, /signMessage\(message, \{ address \}\)/)
    assert.match(service, /signatureToBase64/)
    assert.doesNotMatch(service, /\.toString\(['"]hex['"]\)/)
  })
})
