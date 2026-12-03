/**
 * `no-sensitive-logging` — reject console output of secrets and payloads
 * (security-hardening task 12.6, client-api-contract spec: "Sensitive values
 * are never written to the console").
 *
 * The rule reports a `console.<method>(...)` call when any argument looks like a
 * signature, key, token, credential or whole payload:
 *
 *  - an identifier or property path named like one (`sigData`, `signature`,
 *    `response.data`, `access_token`, `privateKey`, `payload`, `request.body`);
 *  - a literal shaped like a credential (JWT, Stellar secret seed, `Bearer …`,
 *    128-hex signature, PEM block);
 *  - an inline object/array literal (a hand-rolled payload dump).
 *
 * The sanctioned alternative is `src/services/logger.ts`, which redacts before
 * printing. The rule only targets `console.*`; `logger.*` calls are allowed
 * because redaction happens inside the logger itself.
 *
 * Kept as a local rules directory (`eslint-rules/`) rather than a dependency:
 * the rule is app-specific and adding a package for it would add supply-chain
 * surface for a ten-line policy.
 */

'use strict'

/**
 * Words that make a name sensitive. Matched against the words of the name (split
 * on `_`, `-`, `.` and camelCase), so `sigData` and `private_key` match while
 * `design` or `signal` do not. Kept in sync with `SENSITIVE_WORDS` in
 * `src/services/logger.ts`.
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

/** Property names whose presence at the end of a member chain means "payload". */
const PAYLOAD_PROPERTY = /^(data|payload|body|headers?|config|request|response|result|params|args)$/i

const SENSITIVE_LITERAL = [
    /^eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}/, // JWT
    /^S[A-Z2-7]{55}$/, // Stellar secret seed
    /Bearer\s+[A-Za-z0-9._~+/=-]{8,}/i, // Authorization value
    /^[0-9a-fA-F]{128}$/, // 64-byte hex signature
    /-----BEGIN [A-Z ]+-----/, // PEM
]

const CONSOLE_METHODS = ['log', 'debug', 'info', 'warn', 'error', 'trace', 'dir', 'table']

/** Split a name into lower-case words (`sigData` → `['sig','data']`). */
function nameWords(name) {
    return name
        .replace(/([a-z0-9])([A-Z])/g, '$1_$2')
        .toLowerCase()
        .split(/[^a-z0-9]+/)
        .filter(Boolean)
}

function isSensitiveName(name) {
    return nameWords(name).some((word) => SENSITIVE_WORDS.has(word))
}

/** Name of the member/property a node ends with, or '' when there is none. */
function terminalName(node) {
    if (!node) {
        return ''
    }
    if (node.type === 'Identifier') {
        return node.name
    }
    if (node.type === 'MemberExpression' && !node.computed && node.property.type === 'Identifier') {
        return node.property.name
    }
    return ''
}

/** Flatten `a.b.c` into `['a','b','c']`. Returns null for computed/dynamic. */
function memberPath(node) {
    const parts = []
    let current = node
    while (current && current.type === 'MemberExpression') {
        if (current.computed || current.property.type !== 'Identifier') {
            return null
        }
        parts.unshift(current.property.name)
        current = current.object
    }
    if (current && current.type === 'Identifier') {
        parts.unshift(current.name)
    }
    return parts
}

function isConsoleCall(node) {
    if (node.callee.type !== 'MemberExpression') {
        return false
    }
    const path = memberPath(node.callee)
    if (!path || path.length !== 2) {
        return false
    }
    const [object, method] = path
    return object === 'console' && CONSOLE_METHODS.indexOf(method) !== -1
}

function argumentLooksSensitive(argument) {
    if (!argument) {
        return false
    }
    switch (argument.type) {
        case 'Identifier':
            return isSensitiveName(argument.name) || PAYLOAD_PROPERTY.test(argument.name)
        case 'MemberExpression': {
            const path = memberPath(argument)
            if (!path) {
                return true // computed access: cannot be proven safe
            }
            // A secret-looking name anywhere in the chain is enough
            // (`req.headers.authorization`), but a payload name only counts as
            // the terminal property: `response.data` is a dump, while
            // `err.response.status` is a scalar diagnostic.
            if (path.some((part) => isSensitiveName(part))) {
                return true
            }
            return PAYLOAD_PROPERTY.test(path[path.length - 1])
        }
        case 'TemplateLiteral':
            return argument.expressions.some((expression) => argumentLooksSensitive(expression))
        case 'ObjectExpression':
        case 'ArrayExpression':
            return true // inline payload dump
        case 'Literal':
            return typeof argument.value === 'string'
                && SENSITIVE_LITERAL.some((pattern) => pattern.test(argument.value))
        default:
            return false
    }
}

module.exports = {
    meta: {
        type: 'problem',
        docs: {
            description: 'disallow console output of signatures, keys, tokens and full payloads',
        },
        schema: [],
        messages: {
            sensitiveLog:
                'Do not log {{what}} to the console. Use the redacting logger (`src/services/logger.ts`) and log the event, not the value.',
        },
    },

    create(context) {
        return {
            CallExpression(node) {
                if (!isConsoleCall(node)) {
                    return
                }
                for (const argument of node.arguments) {
                    if (!argumentLooksSensitive(argument)) {
                        continue
                    }
                    context.report({
                        node,
                        messageId: 'sensitiveLog',
                        data: {
                            what: argument.type === 'Literal' || argument.type === 'TemplateLiteral'
                                ? 'a credential-shaped value'
                                : 'a signature, key, token or full payload',
                        },
                    })
                    return
                }
            },
        }
    },
}
