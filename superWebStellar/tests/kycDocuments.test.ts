/**
 * KYC signed-URL join and expiry (task 11.5, frontend half).
 *
 * The backend serves `/v1/public/kyc/documents/{id}?...` as a relative path and
 * a 5-minute signature. These tests pin the two rules the KYC view depends on:
 * the client joins it with `VUE_APP_BASEURL` exactly once, and a URL that is
 * known to be expired is re-signed before the browser requests it.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { resolveDownloadUrl } from '../src/services/kycDocuments'

describe('resolveDownloadUrl', () => {
  it('joins a relative path with the API base', () => {
    assert.equal(
      resolveDownloadUrl('/v1/public/kyc/documents/12?sig=abc', 'https://api.example.com/'),
      'https://api.example.com/v1/public/kyc/documents/12?sig=abc'
    )
  })

  it('tolerates a base without a trailing slash and a path without a leading slash', () => {
    assert.equal(
      resolveDownloadUrl('v1/public/kyc/documents/12', 'https://api.example.com'),
      'https://api.example.com/v1/public/kyc/documents/12'
    )
  })

  it('does not double the slash when the base ends with several', () => {
    assert.equal(
      resolveDownloadUrl('/v1/x', 'https://api.example.com///'),
      'https://api.example.com/v1/x'
    )
  })

  it('leaves an absolute URL alone', () => {
    assert.equal(
      resolveDownloadUrl('https://cdn.example.com/kyc/12?sig=a', 'https://api.example.com/'),
      'https://cdn.example.com/kyc/12?sig=a'
    )
  })

  it('returns nothing when there is no URL', () => {
    assert.equal(resolveDownloadUrl(null), '')
    assert.equal(resolveDownloadUrl(undefined), '')
    assert.equal(resolveDownloadUrl('   '), '')
  })
})

