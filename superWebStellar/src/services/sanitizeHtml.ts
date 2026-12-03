/**
 * CMS HTML sanitization (OpenSpec `security-hardening` 11.3).
 *
 * The backend already runs an allowlist when CMS content is written and again
 * when it is served (`api/v1/services/html_sanitizer.py`). This is the third
 * layer: nothing reaches the DOM as markup without passing DOMPurify first.
 *
 * Rendering rule, enforced by `tests/cmsSanitization.test.ts`:
 *  - CMS content goes through <SafeHtml>, never through a raw `v-html`;
 *  - KYC text, rejection reasons and any other investor-supplied value is
 *    interpolated with `{{ }}` and never sanitized-then-rendered (there is no
 *    formatting to preserve, and text interpolation is the stronger guarantee).
 *
 * The allowlist mirrors the backend on purpose. If one changes, change both:
 * `tests/cmsSanitization.test.ts` asserts the two lists agree field by field.
 */
import DOMPurify from 'dompurify'

/** Tags CMS content may keep. Same set as the backend allowlist. */
export const CMS_ALLOWED_TAGS = [
  'a',
  'b',
  'blockquote',
  'br',
  'caption',
  'code',
  'dd',
  'del',
  'div',
  'dl',
  'dt',
  'em',
  'figcaption',
  'figure',
  'h1',
  'h2',
  'h3',
  'h4',
  'h5',
  'h6',
  'hr',
  'i',
  'img',
  'ins',
  'li',
  'ol',
  'p',
  'pre',
  's',
  'small',
  'span',
  'strong',
  'sub',
  'sup',
  'table',
  'tbody',
  'td',
  'tfoot',
  'th',
  'thead',
  'tr',
  'u',
  'ul'
]

/** Attributes CMS content may keep. There is no global attribute, and no `style`. */
export const CMS_ALLOWED_ATTR = [
  'href',
  'title',
  'src',
  'alt',
  'width',
  'height',
  'colspan',
  'rowspan',
  'scope',
  'start'
]

/**
 * `http`, `https`, `mailto`, `tel` and anything without a scheme. Protocol
 * relative (`//host`) is refused: it is an off-site load wearing a path's
 * clothes. `javascript:`, `data:` and `vbscript:` never match.
 */
export const CMS_ALLOWED_URI_REGEXP = /^(?:(?:https?|mailto|tel):|(?!\/\/)[^:]+$)/i

export const CMS_SANITIZE_CONFIG = {
  ALLOWED_TAGS: CMS_ALLOWED_TAGS,
  ALLOWED_ATTR: CMS_ALLOWED_ATTR,
  ALLOWED_URI_REGEXP: CMS_ALLOWED_URI_REGEXP,
  // `data-*`, `aria-*`, `style` and event handlers are not in ALLOWED_ATTR,
  // but keep the switches explicit so a future DOMPurify default cannot widen
  // the policy silently.
  ALLOW_DATA_ATTR: false,
  ALLOW_ARIA_ATTR: false,
  FORBID_TAGS: [
    'script',
    'style',
    'iframe',
    'frame',
    'frameset',
    'object',
    'embed',
    'applet',
    'form',
    'input',
    'button',
    'textarea',
    'select',
    'option',
    'template',
    'svg',
    'math',
    'link',
    'meta',
    'base',
    'video',
    'audio',
    'source'
  ],
  FORBID_ATTR: ['style', 'srcset', 'formaction', 'xlink:href'],
  // Dropping an unknown wrapper keeps its text (same as the backend unwrap).
  KEEP_CONTENT: true
}

type Purifier = {
  sanitize: (dirty: string, config?: Record<string, unknown>) => string
  addHook?: (name: string, hook: (node: Element) => void) => void
}

let purifier: Purifier | null | undefined
let hooksInstalled = false

/**
 * DOMPurify allows `data:` URIs on media tags (`img`, `video`, `source`) even
 * when `ALLOWED_URI_REGEXP` says otherwise; the backend allowlist does not, and
 * an inline `data:image/svg+xml` is exactly the kind of payload a CMS field
 * should never carry. Remove the attribute after sanitization.
 */
function installHooks(instance: Purifier): void {
  if (hooksInstalled || typeof instance.addHook !== 'function') {
    return
  }
  instance.addHook('afterSanitizeAttributes', (node: Element) => {
    if (!node || typeof node.getAttribute !== 'function') {
      return
    }
    for (const attribute of ['src', 'href']) {
      const value = node.getAttribute(attribute)
      if (value && /^\s*(?:data|blob|filesystem):/i.test(value)) {
        node.removeAttribute(attribute)
      }
    }
  })
  hooksInstalled = true
}

function resolvePurifier(): Purifier | null {
  if (purifier !== undefined) {
    return purifier
  }
  const candidate = DOMPurify as unknown as
    | Purifier
    | ((scope: Window) => Purifier)

  if (typeof (candidate as Purifier).sanitize === 'function') {
    purifier = candidate as Purifier
  } else if (typeof candidate === 'function' && typeof window !== 'undefined') {
    purifier = candidate(window)
  } else {
    // No DOM (server-side render, plain Node): fail closed and render nothing
    // rather than trusting the payload.
    purifier = null
  }
  if (purifier) {
    installHooks(purifier)
  }
  return purifier
}

/** Test seam: forget the resolved instance so a new DOM can be picked up. */
export function resetPurifierForTests(): void {
  purifier = undefined
}

/**
 * Return allowlisted markup for CMS content. Never throws: a missing DOM or a
 * sanitizer error yields an empty string, which renders as nothing.
 */
export function sanitizeCmsHtml(value?: string | null): string {
  if (value === undefined || value === null) {
    return ''
  }
  const dirty = String(value)
  if (!dirty.trim()) {
    return ''
  }

  const instance = resolvePurifier()
  if (!instance) {
    return ''
  }

  try {
    return instance.sanitize(dirty, CMS_SANITIZE_CONFIG)
  } catch {
    return ''
  }
}
