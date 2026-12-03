/**
 * Validation for links that leave the application.
 *
 * CMS news, team LinkedIn URLs, document URLs and scan links all arrive from
 * the API, so a value such as `javascript:alert(1)` must never reach `href`.
 * Only absolute `http:`/`https:` URLs are allowed; everything else is refused
 * (the template hides the link).
 */

/** `rel` required on every `target="_blank"` link. */
export const SAFE_EXTERNAL_REL = 'noopener noreferrer'

/** Return the URL when it is absolute http(s), otherwise `null`. */
export function safeExternalUrl(value: unknown): string | null {
  if (typeof value !== 'string') {
    return null
  }
  const candidate = value.trim()
  if (!candidate) {
    return null
  }

  let parsed: URL
  try {
    parsed = new URL(candidate)
  } catch {
    // Relative and malformed values are refused: this helper is only for links
    // that leave the app, and a relative path cannot be proven to do that.
    return null
  }

  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return null
  }
  return candidate
}
