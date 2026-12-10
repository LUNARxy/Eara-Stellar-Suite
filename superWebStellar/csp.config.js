/**
 * Content Security Policy for the SPA (OpenSpec `security-hardening` 11.3).
 *
 * Kept in its own module (rather than inline in `vue.config.js`) so
 * `tests/csp.test.ts` can assert the policy without invoking the Vue CLI build.
 *
 * Delivery: `vue.config.js` puts the result in `process.env.VUE_APP_CSP`, which
 * Vue CLI exposes to `public/index.html` as a template parameter, and the
 * template emits it as `<meta http-equiv="Content-Security-Policy">`. A meta
 * policy is the only delivery point this repository owns — there is no vhost
 * for the built app here. `docker/proxy/nginx.conf` carries the equivalent
 * header, including `frame-ancestors`, which a meta policy cannot express.
 *
 * Rules:
 *  - `script-src` never gets `'unsafe-inline'` or `'unsafe-eval'` in a
 *    production build. The inline bootstraps that used to live in
 *    `public/index.html` moved to `src/main.ts` precisely so this can hold.
 *  - `style-src-attr 'none'`: style attributes *parsed from markup* are blocked.
 *    Static `style="..."` attributes in Vue templates and `:style` bindings are
 *    applied through the CSSOM, which `style-src-attr` does not govern, so the
 *    UI keeps working. The surface it does govern is markup rendered through
 *    `v-html`; localized strings are kept free of `style=` and a static gate
 *    (`tests/cspStyleSurface.test.ts`) fails if one comes back. See
 *    `docs/content-sanitization.md`.
 *  - Development additionally needs `'unsafe-eval'` (Vue CLI's eval source
 *    maps) and inline `<style>` (vue-style-loader) plus the HMR websocket;
 *    those are added only when NODE_ENV is not production.
 */

function originOf(url) {
  try {
    return new URL(url).origin
  } catch (error) {
    return null
  }
}

function buildCsp(env) {
  const source = env || process.env
  const isDev = source.NODE_ENV !== 'production'

  const scriptSrc = ["'self'"]
  if (isDev) scriptSrc.push("'unsafe-eval'")

  const styleElem = ["'self'"]
  if (isDev) styleElem.push("'unsafe-inline'")

  const imgSrc = ["'self'", 'data:', 'blob:']
  for (const origin of [
    originOf(source.VUE_APP_ASSETS_URL || ''),
    originOf(source.VUE_APP_BASEURL || ''),
    originOf(source.VUE_APP_WHITE_LABEL_URL || '')
  ]) {
    if (origin) imgSrc.push(origin)
  }

  const connectSrc = ["'self'"]
  for (const origin of [
    originOf(source.VUE_APP_BASEURL || ''),
    originOf(source.VUE_APP_STELLAR_HORIZON_URL || ''),
    originOf(source.VUE_APP_STELLAR_RPC_URL || '')
  ]) {
    if (origin) connectSrc.push(origin)
  }
  if (isDev) connectSrc.push('ws:', 'wss:')

  const directives = [
    "default-src 'self'",
    `script-src ${scriptSrc.join(' ')}`,
    "style-src 'self'",
    `style-src-elem ${styleElem.join(' ')}`,
    "style-src-attr 'none'",
    `img-src ${imgSrc.join(' ')}`,
    "font-src 'self' data:",
    `connect-src ${connectSrc.join(' ')}`,
    "media-src 'self'",
    "object-src 'none'",
    "frame-src 'none'",
    "worker-src 'self' blob:",
    "manifest-src 'self'",
    "base-uri 'self'",
    "form-action 'self'"
  ]

  return directives.join('; ')
}

module.exports = { buildCsp }
