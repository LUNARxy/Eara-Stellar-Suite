/**
 * Explicit language door for the demo recording.
 *
 * `?lang=en` pins the UI language of the current page load **without** touching
 * the persisted preference: the value is read from the URL, never written to the
 * store nor to localStorage. Without the parameter — or with a value that is not
 * a supported locale — the app keeps its normal behaviour: the persisted locale,
 * then the browser language, resolved exactly as before in `main.ts`.
 *
 * The door is deliberately read-only and one-shot: closing or reloading the page
 * without the query string is all it takes to be back on the normal path.
 */
export const LOCALE_OVERRIDE_PARAM = 'lang'

/**
 * Locale codes the app ships a message catalogue for.
 *
 * Mirrors `Locales` in `src/locales/locales.ts`. It is repeated here because that
 * module imports the JSON catalogues, and the store (which reads this helper)
 * must stay importable from the `node --test` harness, which has no bundler.
 */
export const SUPPORTED_LOCALES = ['en', 'es']

/**
 * Locale requested by a `?lang=<code>` query string.
 *
 * Returns `''` when the parameter is absent, empty, repeated with an unsupported
 * value, or when the string cannot be parsed. Only a known locale code is ever
 * returned, so the caller cannot be steered to an undeclared message catalogue.
 */
export function readLocaleOverride(search: string, supported: string[] = SUPPORTED_LOCALES): string {
  if (!search) {
    return ''
  }
  let requested: string | null = null
  try {
    requested = new URLSearchParams(search).get(LOCALE_OVERRIDE_PARAM)
  } catch (error) {
    return ''
  }
  const candidate = (requested || '').trim().toLowerCase()
  return supported.includes(candidate) ? candidate : ''
}

/** Same as {@link readLocaleOverride}, for the current document's URL. */
export function currentLocaleOverride(supported: string[] = SUPPORTED_LOCALES): string {
  if (typeof window === 'undefined' || !window.location) {
    return ''
  }
  return readLocaleOverride(window.location.search, supported)
}
