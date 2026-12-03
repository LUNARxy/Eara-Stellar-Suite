/**
 * Normalized API failures (security-hardening 12.5, client-api-contract spec).
 *
 * These tests pin the three outcomes the shared client must distinguish —
 * server error, network failure and timeout — plus the rule that no submitted
 * value is echoed back. The last block drives the real axios instance so the
 * interceptor wiring, not only the helper, is under test.
 */
import './dom'

import assert from 'node:assert/strict'
import { beforeEach, describe, it } from 'node:test'

import http from '../src/services/Http-common'
import { ApiError, isApiError, normalizeApiError } from '../src/services/apiError'

const SECRET = 'SUBMITTED-VALUE-MUST-NOT-BE-ECHOED'

function serverFailure(status: number, data: unknown, headers: Record<string, string> = {}) {
  return {
    message: `Request failed with status code ${status}`,
    code: 'ERR_BAD_REQUEST',
    config: { url: 'v1/private/example' },
    response: {
      status,
      statusText: 'Error',
      headers,
      data,
      config: { url: 'v1/private/example' },
    },
  }
}

describe('normalizeApiError: server error', () => {
  it('keeps the server message, code and request id', () => {
    const error = normalizeApiError(
      serverFailure(409, {
        error_code: 'invest_closed',
        message: 'server.El proyecto ya se ha cerrado',
        request_id: 'rid-server',
        detail: 'server.El proyecto ya se ha cerrado',
        fields: [{ field: 'wallet', reason: 'invalid' }],
      }),
    )

    assert.equal(error.kind, 'server')
    assert.equal(error.status, 409)
    assert.equal(error.message, 'server.El proyecto ya se ha cerrado')
    assert.equal(error.error_code, 'invest_closed')
    assert.equal(error.request_id, 'rid-server')
    assert.deepEqual(error.fields, ['wallet'])
    // The current views read this path; it must survive normalization.
    assert.equal((error.response as { data: { detail: string } }).data.detail, 'server.El proyecto ya se ha cerrado')
    assert.ok(isApiError(error))
    assert.ok(error instanceof ApiError)
  })

  it('falls back to detail and the request-id header', () => {
    const error = normalizeApiError(
      serverFailure(404, { detail: 'server.Invest not found' }, { 'x-request-id': 'rid-header' }),
    )

    assert.equal(error.message, 'server.Invest not found')
    assert.equal(error.request_id, 'rid-header')
    assert.deepEqual(error.fields, [])
  })

  it('never surfaces a submitted value, even if a payload carries one', () => {
    const error = normalizeApiError(
      serverFailure(422, {
        error_code: 'validation_error',
        message: 'server.Validation error',
        request_id: 'rid-validation',
        fields: [{ field: 'token', reason: 'too short' }],
        // A broken/legacy body that echoes data: the normalizer only reads
        // message/detail, so neither value reaches the UI.
        detail: { value: SECRET },
        data: [{ loc: ['body', 'token'], msg: SECRET }],
      }),
    )

    assert.equal(error.message, 'server.Validation error')
    assert.equal(error.message.indexOf(SECRET), -1)
    assert.equal(error.fields.join(',').indexOf(SECRET), -1)
  })
})

describe('normalizeApiError: transport failures', () => {
  it('distinguishes a network failure and keeps its message', () => {
    const error = normalizeApiError({ message: 'Network Error', code: 'ERR_NETWORK' })

    assert.equal(error.kind, 'network')
    assert.equal(error.status, null)
    assert.equal(error.message, 'Network Error')
    assert.equal(error.response, undefined)
  })

  it('distinguishes a timeout by code', () => {
    const error = normalizeApiError({
      message: 'timeout of 15000ms exceeded',
      code: 'ECONNABORTED',
    })

    assert.equal(error.kind, 'timeout')
    assert.equal(error.status, null)
    assert.equal(error.message, 'timeout of 15000ms exceeded')
  })

  it('distinguishes a timeout by message when the code is absent', () => {
    const error = normalizeApiError({ message: 'timeout of 2000ms exceeded' })

    assert.equal(error.kind, 'timeout')
  })

  it('does not assume a response exists', () => {
    for (const raw of [undefined, null, 'boom', {}, { message: '' }]) {
      const error = normalizeApiError(raw)
      assert.equal(error.status, null)
      assert.equal(error.kind, 'network')
      assert.ok(error.message.length > 0)
    }
  })

  it('is idempotent', () => {
    const once = normalizeApiError({ message: 'Network Error' })
    assert.equal(normalizeApiError(once), once)
  })
})

describe('the shared client rejects with the normalized error', () => {
  beforeEach(() => {
    (http.defaults as { adapter?: unknown }).adapter = undefined
  })

  it('normalizes a server error raised by the transport', async () => {
    (http.defaults as { adapter?: unknown }).adapter = async () => {
      throw serverFailure(503, {
        error_code: 'database_error',
        message: 'server.Se ha producido un error inesperado',
        request_id: 'rid-client',
        detail: 'server.Se ha producido un error inesperado',
      })
    }

    await assert.rejects(http.get('v1/private/invest/list'), (error: unknown) => {
      const normalized = error as ApiError
      assert.ok(isApiError(normalized))
      assert.equal(normalized.kind, 'server')
      assert.equal(normalized.status, 503)
      assert.equal(normalized.error_code, 'database_error')
      assert.equal(normalized.request_id, 'rid-client')
      assert.equal(normalized.message, 'server.Se ha producido un error inesperado')
      return true
    })
  })

  it('normalizes a network failure raised by the transport', async () => {
    (http.defaults as { adapter?: unknown }).adapter = async () => {
      throw Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' })
    }

    await assert.rejects(http.get('v1/private/invest/list'), (error: unknown) => {
      const normalized = error as ApiError
      assert.equal(normalized.kind, 'network')
      assert.equal(normalized.status, null)
      return true
    })
  })

  it('normalizes a timeout raised by the transport', async () => {
    (http.defaults as { adapter?: unknown }).adapter = async () => {
      throw Object.assign(new Error('timeout of 15000ms exceeded'), { code: 'ECONNABORTED' })
    }

    await assert.rejects(http.get('v1/private/invest/list'), (error: unknown) => {
      const normalized = error as ApiError
      assert.equal(normalized.kind, 'timeout')
      assert.equal(normalized.status, null)
      return true
    })
  })
})
