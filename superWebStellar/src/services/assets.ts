/**
 * Storage origin for uploaded files (`upload_files/...`).
 *
 * Project cover/top images, galleries, news and team avatars are uploaded
 * through the API, which stores them under `public/upload_files/...` and
 * returns a *relative* path. The client therefore has to supply the origin.
 *
 * This used to be `VUE_APP_WHITE_LABEL_URL`, which is the white-label site, not
 * the storage origin: in development that is the remote
 * `public.desa.lunarxy.com`, so an image uploaded to the local API resolved to
 * a host that never had it and the card rendered a broken image.
 *
 * First non-empty value wins:
 *   VUE_APP_ASSETS_URL        static/CDN origin, or `/` when uploads share the SPA origin
 *   VUE_APP_BASEURL           the API origin, where the backend writes them
 *   VUE_APP_WHITE_LABEL_URL   legacy fallback
 *
 * Every call site concatenates `PUBLIC_URL + <relative API path>`, so the value
 * keeps a single trailing slash.
 *
 * The `VUE_APP_*` reads stay literal member expressions so Vue CLI's
 * DefinePlugin can inline them at build time; they are wrapped in `currentEnv`
 * only so the join rule can be unit-tested without a webpack build.
 */

export interface AssetEnv {
  /** Static/CDN origin; `/` means "same origin as the SPA". */
  assetsUrl?: string
  /** API origin. */
  apiUrl?: string
  /** Legacy fallback (white-label site). */
  whiteLabelUrl?: string
}

function currentEnv(): AssetEnv {
  return {
    assetsUrl: process.env.VUE_APP_ASSETS_URL,
    apiUrl: process.env.VUE_APP_BASEURL,
    whiteLabelUrl: process.env.VUE_APP_WHITE_LABEL_URL
  }
}

/** Origin for `upload_files/...`, always with a single trailing slash. */
export function uploadBaseUrl(env: AssetEnv = currentEnv()): string {
  const base = env.assetsUrl || env.apiUrl || env.whiteLabelUrl || '/'
  return base.endsWith('/') ? base : base + '/'
}

export const PUBLIC_URL = uploadBaseUrl()
