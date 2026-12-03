/**
 * KYC signed-download URL handling (task 11.5, frontend half).
 *
 * The backend returns a *relative* signed URL on purpose: an absolute one would
 * have to trust the request `Host` header, which the caller controls. The
 * client joins it with its configured API base, the same way it does for every
 * other request.
 *
 * Kept out of `ProfileDocuments.vue` so the join rule — including the trailing
 * slash on `VUE_APP_BASEURL` and an already-absolute URL — is unit-tested
 * instead of only exercised by a click.
 */

/** Join a signed relative URL with the configured API base. */
export function resolveDownloadUrl(
  relative?: string | null,
  base: string = process.env.VUE_APP_BASEURL || ''
): string {
  const path = (relative || '').trim()
  if (!path) {
    return ''
  }
  if (/^https?:\/\//i.test(path)) {
    return path
  }
  const root = (base || '').replace(/\/+$/, '')
  return root + (path.charAt(0) === '/' ? path : '/' + path)
}

