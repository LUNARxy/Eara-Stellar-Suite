/**
 * API client tests (security-hardening 12.4, client-api-contract spec).
 *
 * Three layers are proven here:
 *
 *  1. `src/services/apiPath.ts` refuses an identifier that does not match its
 *     format, so a malformed value never becomes a path.
 *  2. Free-text path segments and query values survive `&`, `?`, `/`, `#` and a
 *     space: the segment is percent-encoded and the query value travels as a
 *     structured `params` entry, which is what the server decodes back.
 *  3. The services really do go through the one shared axios instance: the test
 *     swaps its adapter and inspects the request the client would have sent.
 */
import './alias'
import './dom'

import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import path from 'node:path'
import { beforeEach, describe, it } from 'node:test'

import axios from 'axios'

import http from '../src/services/Http-common'
import ContractDataService from '../src/services/ContractDataService'
import InvestServices from '../src/services/InvestServices'
import SignatureServices from '../src/services/SignatureServices'
import UserServices from '../src/services/UserServices'
import {
  InvalidIdentifierError,
  InvalidPathSegmentError,
  apiPath,
  hashSegment,
  idSegment,
  isValidIdentifier,
  numberSegment,
  serializeParams,
  slugSegment,
  textSegment,
  uuidSegment,
  walletSegment,
} from '../src/services/apiPath'

const NASTY = 'a&b?c/d#e f'
const WALLET = 'G' + 'A'.repeat(55)
const TX_HASH = 'ab'.repeat(32)
const ORDER_ID = '123e4567-e89b-12d3-a456-426614174000'

interface CapturedRequest {
  method?: string
  url?: string
  params?: Record<string, unknown>
  baseURL?: string
}

let captured: CapturedRequest[] = []

/** Replace the transport so the client can be inspected without a network. */
function stubAdapter(): void {
  captured = []
  ;(http.defaults as { adapter?: unknown }).adapter = async (config: CapturedRequest & Record<string, unknown>) => {
    captured.push({
      method: config.method,
      url: config.url,
      params: config.params,
      baseURL: config.baseURL,
    })
    return { data: {}, status: 200, statusText: 'OK', headers: {}, config }
  }
}

/** The URL the client would build, with `params` serialised and encoded. */
function requestUri(request: CapturedRequest): string {
  return axios.getUri({
    baseURL: request.baseURL,
    url: request.url,
    params: request.params as never,
    // The instance's own serializer: axios' default would emit `+` for a space.
    paramsSerializer: http.defaults.paramsSerializer,
  })
}

beforeEach(stubAdapter)

describe('apiPath: identifier format guard', () => {
  it('accepts the formats the API actually uses', () => {
    assert.equal(idSegment(7), '7')
    assert.equal(idSegment('0'), '0')
    assert.equal(slugSegment('invest_demo-governance-live'), 'invest_demo-governance-live')
    assert.equal(uuidSegment(ORDER_ID), ORDER_ID)
    assert.equal(hashSegment(TX_HASH), TX_HASH)
    assert.equal(numberSegment('1234.56'), '1234.56')
    assert.equal(walletSegment(WALLET), WALLET)
  })

  it('rejects a malformed identifier instead of building a path', () => {
    // Traversal, separators and query/delimiter characters are all refused:
    // none of them can be part of a real id, slug, hash or wallet.
    for (const value of ['7/../users', '7/8', '7?x=1', '7#frag', '7 8', '7&x=1', '', '  ', 'abc', null, undefined]) {
      assert.throws(() => idSegment(value), InvalidIdentifierError, `id accepted ${JSON.stringify(value)}`)
    }
    for (const value of ['Demo Project', '../../etc/passwd', 'invest/../../', 'invest?x=1']) {
      assert.throws(() => slugSegment(value), InvalidIdentifierError, `slug accepted ${JSON.stringify(value)}`)
    }
    assert.throws(() => hashSegment('ab'.repeat(31)), InvalidIdentifierError)
    assert.throws(() => hashSegment('zz'.repeat(32)), InvalidIdentifierError)
    assert.throws(() => uuidSegment('42'), InvalidIdentifierError)
    assert.throws(() => uuidSegment(ORDER_ID + '/../users'), InvalidIdentifierError)
    assert.throws(() => walletSegment('G' + 'A'.repeat(54)), InvalidIdentifierError)
    assert.throws(() => walletSegment('S' + 'A'.repeat(55)), InvalidIdentifierError)
    assert.throws(() => numberSegment('12; DROP TABLE users'), InvalidIdentifierError)
  })

  it('accepts numeric strings, which is what route params are', () => {
    assert.equal(isValidIdentifier('12', 'id'), true)
    assert.equal(isValidIdentifier(12, 'id'), true)
    assert.equal(isValidIdentifier('12a', 'id'), false)
  })

  it('does not echo the offending value in the error', () => {
    try {
      slugSegment('../../etc/passwd', 'invest_slug')
      assert.fail('expected a throw')
    } catch (error) {
      const { message } = error as Error
      assert.doesNotMatch(message, /etc|passwd|\.\./)
      assert.match(message, /invest_slug/)
    }
  })
})

describe('apiPath: path segments are encoded', () => {
  it('encodes &, ?, /, # and space in a free-text segment', () => {
    const encoded = textSegment(NASTY)

    assert.equal(encoded, encodeURIComponent(NASTY))
    for (const char of ['&', '?', '/', '#']) {
      assert.equal(encoded.includes(char), false, `${char} leaked into the segment`)
    }
    assert.equal(decodeURIComponent(encoded), NASTY)
  })

  it('keeps the separators of the path it is joined into', () => {
    const documentName = 'Contrato de inversion / anexo #2'
    const built = apiPath('v1/private/signature/get_by_document_name', slugSegment('invest_demo'), textSegment(documentName))
    const parts = built.split('/')

    assert.equal(parts.length, 6)
    assert.deepEqual(parts.slice(0, 4), ['v1', 'private', 'signature', 'get_by_document_name'])
    assert.equal(parts[5], encodeURIComponent(documentName))
    assert.equal(decodeURIComponent(parts[5]), documentName)
  })

  it('refuses an empty or control-character segment', () => {
    assert.throws(() => textSegment(''), InvalidPathSegmentError)
    assert.throws(() => textSegment('   '), InvalidPathSegmentError)
    assert.throws(() => textSegment('a\u0000b'), InvalidPathSegmentError)
    assert.throws(() => textSegment(null), InvalidPathSegmentError)
  })

  it('collapses accidental double slashes', () => {
    assert.equal(apiPath('v1/private/invest', '', 'by_slug', 'x'), 'v1/private/invest/by_slug/x')
  })
})

describe('shared client: query values are structured params', () => {
  it('sends a free-text value as one encoded parameter', async () => {
    await SignatureServices.getContractForSignature('invest_demo', 'Contrato de inversion', NASTY)

    assert.equal(captured.length, 1)
    const request = captured[0]
    // The value is not part of the URL string...
    assert.equal(request.url, 'v1/private/signature/get_by_document_name/invest_demo/Contrato%20de%20inversion')
    assert.deepEqual(request.params, { language: NASTY })

    // ...and the serialised query keeps it inside `language`.
    const uri = requestUri(request)
    assert.match(uri, /language=a%26b%3Fc%2Fd%23e%20f/)
    assert.equal(uri.includes('?language=a&b'), false)
  })

  it('keeps numeric filters out of the query string', async () => {
    await UserServices.getDataTablePortfolio()

    assert.deepEqual(captured[0].params, { category_id: 2 })
    assert.equal(captured[0].url, 'v1/private/portfolio/portfolio_table')
  })

  it('sends the mint quote inputs as params and the wallet as a validated value', async () => {
    await ContractDataService.getTokenMintSignatureStellar(7, WALLET, 10, '1.5')

    assert.equal(captured[0].url, 'v1/private/tokens/mint_signature_token_stellar/7')
    assert.deepEqual(captured[0].params, { address: WALLET, amount: 10, price: '1.5' })
  })
})

describe('shared client: every service call goes through it', () => {
  it('routes a slug call through the shared instance', async () => {
    await InvestServices.getInvest('invest_demo-governance-live')

    assert.equal(captured[0].method, 'get')
    assert.equal(captured[0].url, 'v1/private/invest/by_slug/invest_demo-governance-live')
    assert.equal(captured[0].baseURL, process.env.VUE_APP_BASEURL)
  })

  it('routes the purchase confirmation through the shared instance', async () => {
    await ContractDataService.confirmBuyTokens(ORDER_ID, TX_HASH)

    assert.equal(captured[0].method, 'post')
    assert.equal(captured[0].url, `v1/private/marketplace/buy_tokens/${ORDER_ID}/confirm`)
  })

  it('reads the order used for polling', async () => {
    await ContractDataService.getBuyTokensOrder(ORDER_ID)

    assert.equal(captured[0].method, 'get')
    assert.equal(captured[0].url, `v1/private/marketplace/buy_tokens/${ORDER_ID}`)
  })

  it('sends an amount in the path only after validating its format', async () => {
    // The service receives the European format the form produces and normalises
    // it to `1234.56` before it becomes a segment.
    await UserServices.saveRefundWallet('1.234,56')

    assert.equal(captured[0].url, 'v1/private/wallet/wallet_refund/1234.56')
  })

  it('refuses to build a request for a malformed identifier', () => {
    assert.throws(() => InvestServices.getInvest('../../etc/passwd'), InvalidIdentifierError)
    assert.throws(() => ContractDataService.getTokenMintSignatureStellar('7', 'not-a-wallet', 1, 1), InvalidIdentifierError)
    assert.throws(() => ContractDataService.confirmBuyTokens('1', TX_HASH), InvalidIdentifierError)
    assert.throws(() => ContractDataService.getBuyTokensOrder('7'), InvalidIdentifierError)
    // Nothing reached the transport.
    assert.equal(captured.length, 0)
  })

  it('normalises a document id path without string concatenation', async () => {
    await UserServices.getKycDocumentUrl('99')

    assert.equal(captured[0].url, 'v1/private/kyc/documents/99/url')
  })
})

describe('query serialisation', () => {
  it('encodes every special character and drops empty values', () => {
    assert.equal(serializeParams({ find: NASTY }), 'find=a%26b%3Fc%2Fd%23e%20f')
    assert.equal(serializeParams({ a: 1, b: false, c: '', d: null, e: undefined }), 'a=1&b=false&c=')
    assert.equal(serializeParams({ ids: [1, 2] }), 'ids=1&ids=2')
    assert.equal(serializeParams({}), '')
    assert.equal(serializeParams(null), '')
  })
})

describe('no service builds a URL by hand', () => {
  const servicesDir = path.resolve(__dirname, '..', '..', 'src', 'services')

  function serviceFiles(dir: string): string[] {
    return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
      const absolute = path.join(dir, entry.name)
      if (entry.isDirectory()) {
        return serviceFiles(absolute)
      }
      return entry.isFile() && entry.name.endsWith('.ts') ? [absolute] : []
    })
  }

  /**
   * A query string in the URL literal, or a concatenated/interpolated URL, is
   * exactly what task 12.4 removed: it cannot encode `&`, `?`, `/`, `#` or a
   * space, and it skips the identifier guard.
   */
  const HAND_BUILT_URL = [
    { name: 'query string in the URL', pattern: /http\s*\.\s*(?:get|post|put|delete)\s*\(\s*["'`][^"'`]*\?/ },
    { name: 'string concatenation', pattern: /http\s*\.\s*(?:get|post|put|delete)\s*\(\s*["'][^"']*["']\s*\+/ },
    { name: 'template interpolation', pattern: /http\s*\.\s*(?:get|post|put|delete)\s*\(\s*`[^`]*\$\{/ },
  ]

  it('uses structured params and apiPath everywhere', () => {
    const offenders: string[] = []

    for (const file of serviceFiles(servicesDir)) {
      const source = readFileSync(file, 'utf8')
      for (const rule of HAND_BUILT_URL) {
        if (rule.pattern.test(source)) {
          offenders.push(`${path.relative(servicesDir, file)}: ${rule.name}`)
        }
      }
    }

    assert.deepEqual(offenders, [])
  })
})
