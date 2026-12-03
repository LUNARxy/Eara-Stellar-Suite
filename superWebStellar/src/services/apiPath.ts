/**
 * Path building and identifier validation for the shared API client (task 12.4).
 *
 * Every URL in `src/services` is built through these helpers instead of string
 * concatenation, for two reasons:
 *
 *  - Query strings never become text. They are handed to axios as a structured
 *    `params` object, which percent-encodes `&`, `?`, `/`, `#` and spaces, so a
 *    search value cannot break the query or inject a second parameter.
 *  - Path segments are validated against their expected format *before* the
 *    request is built. A value that does not match is refused locally instead
 *    of producing `v1/private/invest/by_id/../../users` or splitting a path.
 *
 * This module is deliberately dependency-free (no axios, no store) so the rules
 * can be unit-tested in plain Node.
 */

export type IdentifierKind = 'id' | 'uuid' | 'slug' | 'hash' | 'numeric' | 'wallet'

/**
 * Formats accepted per identifier kind:
 *  - `id`       positive/zero integer (`invest_id`, `user_id`, `document_id`)
 *  - `uuid`     order id (`invest_order.id` is a UUID string)
 *  - `slug`     lower-case project slug: alphanumerics separated by `-` or `_`
 *  - `hash`     32-byte Stellar transaction hash in hex
 *  - `numeric`  integer or decimal amount (`refund_value`, `profit`)
 *  - `wallet`   Stellar account address (StrKey, ed25519 public key)
 */
const PATTERNS: Record<IdentifierKind, RegExp> = {
    id: /^\d{1,20}$/,
    uuid: /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/,
    slug: /^[a-z0-9](?:[a-z0-9_-]{0,98}[a-z0-9])?$/,
    hash: /^[0-9a-fA-F]{64}$/,
    numeric: /^-?\d{1,20}(?:\.\d{1,18})?$/,
    wallet: /^G[A-Z2-7]{55}$/,
}

/** Thrown when a value does not match the format expected for its kind. */
export class InvalidPathSegmentError extends Error {
    /** Name of the offending parameter, never its value. */
    readonly field: string

    constructor(field: string, message?: string) {
        super(message || `Invalid path segment: ${field}`)
        this.name = 'InvalidPathSegmentError'
        this.field = field
    }
}

/** Thrown when an identifier does not match its kind's format. */
export class InvalidIdentifierError extends InvalidPathSegmentError {
    readonly kind: IdentifierKind

    constructor(kind: IdentifierKind, field: string) {
        super(field, `Invalid ${kind} identifier: ${field}`)
        this.name = 'InvalidIdentifierError'
        this.kind = kind
    }
}

/** True when `value` matches the format expected for `kind`. */
export function isValidIdentifier(value: unknown, kind: IdentifierKind): boolean {
    if (value === null || value === undefined) {
        return false
    }
    return PATTERNS[kind].test(String(value))
}

/** Validate `value` against `kind` and return it percent-encoded. */
export function identifierSegment(value: unknown, kind: IdentifierKind, field: string = kind): string {
    if (!isValidIdentifier(value, kind)) {
        throw new InvalidIdentifierError(kind, field)
    }
    return encodeURIComponent(String(value))
}

/** Path segment for a numeric identifier (`investId`, `userId`, `documentId`). */
export function idSegment(value: unknown, field = 'id'): string {
    return identifierSegment(value, 'id', field)
}

/** Path segment for an order id (UUID string). */
export function uuidSegment(value: unknown, field = 'order_id'): string {
    return identifierSegment(value, 'uuid', field)
}

/** Path segment for a project slug. */
export function slugSegment(value: unknown, field = 'slug'): string {
    return identifierSegment(value, 'slug', field)
}

/** Path segment for a Stellar transaction hash. */
export function hashSegment(value: unknown, field = 'tx_hash'): string {
    return identifierSegment(value, 'hash', field)
}

/** Path segment for an amount that travels in the path. */
export function numberSegment(value: unknown, field = 'number'): string {
    return identifierSegment(value, 'numeric', field)
}

/** Path segment for a Stellar account address. */
export function walletSegment(value: unknown, field = 'wallet'): string {
    return identifierSegment(value, 'wallet', field)
}

/**
 * Path segment for free text that is not an identifier (a document name, for
 * instance). There is no format to enforce beyond "non-empty, no control
 * characters", but the value is still percent-encoded so `/`, `?`, `#` and `&`
 * stay inside the segment instead of reshaping the URL.
 */
export function textSegment(value: unknown, field = 'text'): string {
    const text = value === null || value === undefined ? '' : String(value)
    if (!text.trim()) {
        throw new InvalidPathSegmentError(field, `Empty path segment: ${field}`)
    }
    // Control characters would be silently stripped by the browser and turn
    // one segment into another, so they are refused rather than encoded.
    if (hasControlCharacter(text)) {
        throw new InvalidPathSegmentError(field, `Control character in path segment: ${field}`)
    }
    return encodeURIComponent(text)
}

/** True when `text` contains C0/C1 control characters or DEL. */
function hasControlCharacter(text: string): boolean {
    for (const character of text) {
        const code = character.codePointAt(0) as number
        if (code < 0x20 || code === 0x7f) {
            return true
        }
    }
    return false
}

/** Join already-encoded segments into a relative API path. */
export function apiPath(...segments: Array<string | number>): string {
    const path = segments
        .filter((segment) => segment !== '' && segment !== null && segment !== undefined)
        .map((segment) => String(segment))
        .join('/')
    return path.replace(/\/{2,}/g, '/')
}

/**
 * Serialise a structured `params` object for the query string.
 *
 * Used as the shared client's `paramsSerializer` so encoding is deterministic
 * and identical in both frontends: `encodeURIComponent` for every key and
 * value, which turns a space into `%20` (rather than the `+` axios defaults to)
 * and keeps `&`, `?`, `/`, `#` inside the value. `null`/`undefined` are
 * dropped; arrays repeat the key (`id=1&id=2`).
 */
export function serializeParams(params: Record<string, unknown> | undefined | null): string {
    if (!params) {
        return ''
    }
    const pairs: string[] = []
    for (const [key, value] of Object.entries(params)) {
        if (value === null || value === undefined) {
            continue
        }
        const values = Array.isArray(value) ? value : [value]
        for (const item of values) {
            if (item === null || item === undefined) {
                continue
            }
            pairs.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(item))}`)
        }
    }
    return pairs.join('&')
}
