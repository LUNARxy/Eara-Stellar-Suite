/**
 * Upload-origin resolution for project images (`PUBLIC_URL`).
 *
 * The backend returns `upload_files/...` as a *relative* path, so a broken
 * image is almost always a wrong base here rather than a wrong path in the
 * database. The rule these tests pin: the first non-empty configured origin
 * wins, and the value ends with a single slash so `PUBLIC_URL + relative`
 * never doubles or drops one.
 *
 * Regression this covers: development used to resolve to
 * `https://public.desa.lunarxy.com/`, the white-label host, which never had the
 * file the local API had just stored.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { uploadBaseUrl } from '../src/services/assets'

describe('uploadBaseUrl', () => {
  it('prefers the assets origin over the API origin', () => {
    assert.equal(
      uploadBaseUrl({
        assetsUrl: 'https://assets.example.com',
        apiUrl: 'https://api.example.com/',
        whiteLabelUrl: 'https://public.example.com/'
      }),
      'https://assets.example.com/'
    )
  })

  it('falls back to the API origin when the assets origin is empty', () => {
    assert.equal(
      uploadBaseUrl({
        assetsUrl: '',
        apiUrl: 'http://127.0.0.1:8123/',
        whiteLabelUrl: 'https://public.example.com/'
      }),
      'http://127.0.0.1:8123/'
    )
  })

  it('keeps the white-label origin only as a last resort', () => {
    assert.equal(
      uploadBaseUrl({ whiteLabelUrl: 'https://public.example.com' }),
      'https://public.example.com/'
    )
  })

  it('keeps uploads on the SPA origin when nothing is configured', () => {
    assert.equal(uploadBaseUrl({}), '/')
  })

  it('produces exactly one trailing slash', () => {
    assert.equal(uploadBaseUrl({ assetsUrl: 'https://assets.example.com' }), 'https://assets.example.com/')
    assert.equal(uploadBaseUrl({ assetsUrl: 'https://assets.example.com/' }), 'https://assets.example.com/')
  })

  it('joins a relative path into a loadable URL', () => {
    const base = uploadBaseUrl({ apiUrl: 'http://127.0.0.1:8123' })
    assert.equal(
      base + 'upload_files/earastellar/invest_project/slug/file.png',
      'http://127.0.0.1:8123/upload_files/earastellar/invest_project/slug/file.png'
    )
  })
})
