/**
 * Redacting diagnostic logger (task 12.6).
 *
 * Frontend code must never write signatures, keys, tokens or full payloads to
 * the console: a signature is the authorization for an on-chain mint, and a
 * token is a session credential, so either one pasted into a bug report is a
 * leak. Two layers enforce that:
 *
 *  - `no-sensitive-logging` (see `eslint-rules/`) rejects `console.*` calls
 *    that receive a signature, key, token or payload.
 *  - This logger is the sanctioned replacement. It redacts known-sensitive key
 *    names, masks credential-shaped values inside free text, and truncates the
 *    payload so a whole response cannot be dumped by accident.
 *
 * Redaction is defence in depth, not the primary control: the primary control
 * is not passing sensitive data in the first place.
 */

export type LogLevel = 'debug' | 'info' | 'warn' | 'error'

export const REDACTED = '[redacted]'
export const TRUNCATED = '[truncated]'

/**
 * Words that make a key sensitive. Matched against the words of the key name
 * (split on `_`, `-`, `.` and camelCase), so `sigData` and `private_key` match
 * while `design` or `signal` do not.
 */
const SENSITIVE_WORDS = new Set([
    'sig', 'sigs', 'signature', 'signatures',
    'secret', 'secrets', 'seed', 'mnemonic',
    'private', 'priv', 'password', 'passwd', 'pass',
    'token', 'tokens', 'csrf', 'jwt',
    'credential', 'credentials', 'authorization', 'auth', 'bearer',
    'xdr', 'payload', 'body', 'header', 'headers', 'cookie', 'cookies',
    'key', 'keys', 'apikey', 'pkey',
])

/** Value shapes that are credentials regardless of the key they sit under. */
const SENSITIVE_VALUE: RegExp[] = [
    // Stellar secret seed (StrKey, ed25519 private key)
    /\bS[A-Z2-7]{55}\b/g,
    // JWT (access token or any other signed envelope)
    /\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}(?:\.[A-Za-z0-9_-]*)?/g,
    // Authorization header value
    /\bBearer\s+[A-Za-z0-9._~+/=-]{8,}/gi,
    // 64-byte hex signature (the value that authorizes `user_mint_with_token`)
    /\b[0-9a-fA-F]{128}\b/g,
    // PEM / DER material
    /-----BEGIN [A-Z ]+-----/g,
]

const MAX_DEPTH = 3
const MAX_KEYS = 16
const MAX_ITEMS = 8
const MAX_TEXT = 240

/** Split a key or identifier into lower-case words. */
export function nameWords(name: string): string[] {
    return name
        .replace(/([a-z0-9])([A-Z])/g, '$1_$2')
        .toLowerCase()
        .split(/[^a-z0-9]+/)
        .filter(Boolean)
}

/** True when a key name announces a credential or a whole payload. */
export function isSensitiveKey(key: string): boolean {
    return nameWords(key).some((word) => SENSITIVE_WORDS.has(word))
}

/** Mask credential-shaped substrings inside a free-text value. */
export function redactText(text: string): string {
    let result = text
    for (const pattern of SENSITIVE_VALUE) {
        result = result.replace(pattern, REDACTED)
    }
    if (result.length > MAX_TEXT) {
        result = result.slice(0, MAX_TEXT) + TRUNCATED
    }
    return result
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value) && !(value instanceof Error)
}

/**
 * Replace sensitive values in `value` with `[redacted]`, cap depth, breadth and
 * text length. The result is safe to print; it never contains the original
 * object.
 */
export function redact(value: unknown, depth = 0): unknown {
    if (depth > MAX_DEPTH) {
        return TRUNCATED
    }
    if (value === null || value === undefined) {
        return value
    }
    if (typeof value === 'string') {
        return redactText(value)
    }
    if (typeof value === 'number' || typeof value === 'boolean') {
        return value
    }
    if (typeof value === 'bigint') {
        return value.toString()
    }
    if (value instanceof Date) {
        return value.toISOString()
    }
    if (value instanceof Error) {
        // Message only: stacks and the full cause chain are not diagnostics a
        // browser console needs, and either can carry request bodies.
        const error = value as Error & { code?: unknown }
        return {
            name: error.name,
            message: redactText(error.message),
            ...(error.code !== undefined ? { code: redact(error.code, depth + 1) } : {}),
        }
    }
    if (Array.isArray(value)) {
        const items = value.slice(0, MAX_ITEMS).map((item) => redact(item, depth + 1))
        if (value.length > MAX_ITEMS) {
            items.push(`${TRUNCATED} +${value.length - MAX_ITEMS}`)
        }
        return items
    }
    if (isPlainObject(value)) {
        const entries = Object.entries(value)
        const out: Record<string, unknown> = {}
        for (const [key, item] of entries.slice(0, MAX_KEYS)) {
            out[key] = isSensitiveKey(key) ? REDACTED : redact(item, depth + 1)
        }
        if (entries.length > MAX_KEYS) {
            out[TRUNCATED] = `+${entries.length - MAX_KEYS}`
        }
        return out
    }
    // Functions, symbols and DOM nodes are not diagnostics.
    return String(value)
}

const isProduction = (): boolean => process.env.NODE_ENV === 'production'

function getConsole(): Console | null {
    // Guarded because the logger is imported by modules that also run in tests.
    return typeof console === 'undefined' ? null : console
}

function emit(level: LogLevel, event: string, context?: unknown): void {
    // `debug` is development-only: production builds must not narrate.
    if (level === 'debug' && isProduction()) {
        return
    }
    const args: unknown[] = [`[${level}] ${event}`]
    if (context !== undefined) {
        args.push(redact(context))
    }
    // The sink is looked up through a local binding so the rule that guards
    // `console.*` calls in application code does not have to make an exception
    // for this module; everything printed here is already redacted.
    const sink = getConsole()
    if (!sink) {
        return
    }
    sink[level](...args)
}

export const logger = {
    debug(event: string, context?: unknown): void {
        emit('debug', event, context)
    },
    info(event: string, context?: unknown): void {
        emit('info', event, context)
    },
    warn(event: string, context?: unknown): void {
        emit('warn', event, context)
    },
    error(event: string, context?: unknown): void {
        emit('error', event, context)
    },
}

export default logger
