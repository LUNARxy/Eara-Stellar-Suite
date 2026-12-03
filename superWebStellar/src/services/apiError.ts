/**
 * One normalized failure for every API call (task 12.5).
 *
 * The shared axios instance rejects with an `ApiError` built here, so callers
 * never have to guess what they received:
 *
 *  - `kind: 'server'`   the API answered with an error status. `message` is the
 *                       server's own safe message (`data.message`, then
 *                       `data.detail`); `error_code` and `request_id` come from
 *                       the envelope.
 *  - `kind: 'timeout'`  axios aborted the request (`ECONNABORTED`/`ETIMEDOUT` or
 *                       its "timeout of …ms exceeded" message). There is no
 *                       response.
 *  - `kind: 'network'`  the request never reached the server. There is no
 *                       response.
 *
 * The original message is preserved when it exists. Nothing from the response
 * body except `message`/`detail` is surfaced, so a validation payload cannot
 * echo the submitted value through the UI.
 *
 * `response` and `config` are carried over unchanged: the existing views read
 * `error.response.data.detail` and the session interceptor reads
 * `error.response.config`, and both must keep working.
 */

export type ApiFailureKind = 'server' | 'network' | 'timeout'

export interface ApiErrorResponse {
  status: number
  statusText?: string
  data?: unknown
  headers?: unknown
  config?: unknown
}

export interface NormalizedApiError extends Error {
  /** Marker for callers that need to tell a normalized failure from a raw one. */
  readonly isApiError: true
  readonly kind: ApiFailureKind
  /** HTTP status, or `null` when no response arrived. */
  readonly status: number | null
  readonly error_code: string | null
  readonly request_id: string | null
  /** Names of the fields a validation failure rejected. Never their values. */
  readonly fields: readonly string[]
  /** Original axios response, kept for the current UI contract. */
  readonly response?: ApiErrorResponse
  readonly config?: unknown
  readonly code?: string
}

/** Stable defaults when the transport offers no message of its own. */
const NETWORK_MESSAGE = 'Network request failed'
const TIMEOUT_MESSAGE = 'Request timed out'
const MAX_MESSAGE_LENGTH = 300
const TIMEOUT_CODES = ['ECONNABORTED', 'ETIMEDOUT', 'ESOCKETTIMEDOUT']

export class ApiError extends Error implements NormalizedApiError {
  readonly isApiError = true as const
  readonly kind: ApiFailureKind
  readonly status: number | null
  readonly error_code: string | null
  readonly request_id: string | null
  readonly fields: readonly string[]
  readonly response?: ApiErrorResponse
  readonly config?: unknown
  readonly code?: string

  constructor(
    kind: ApiFailureKind,
    message: string,
    details: {
      status?: number | null
      error_code?: string | null
      request_id?: string | null
      fields?: readonly string[]
      response?: ApiErrorResponse
      config?: unknown
      code?: string
    } = {},
  ) {
    super(message)
    this.name = 'ApiError'
    this.kind = kind
    this.status = details.status === undefined ? null : details.status
    this.error_code = details.error_code || null
    this.request_id = details.request_id || null
    this.fields = details.fields || []
    this.response = details.response
    this.config = details.config
    this.code = details.code
  }
}

/** True when `value` already came out of `normalizeApiError`. */
export function isApiError(value: unknown): value is ApiError {
  return !!value && typeof value === 'object' && (value as { isApiError?: unknown }).isApiError === true
}

function ownString(value: unknown): string | null {
  if (typeof value !== 'string') {
    return null
  }
  return value
}

function oneLine(value: unknown): string | null {
  const raw = ownString(value)
  if (raw === null) {
    return null
  }
  const text = raw.trim().replace(/\s+/g, ' ')
  return text ? text.slice(0, MAX_MESSAGE_LENGTH) : null
}

/** `data.message`, then `data.detail`, then the transport's own message. */
function serverMessage(data: unknown, transportMessage: string | null, statusText: string | null): string | null {
  if (data && typeof data === 'object') {
    const body = data as Record<string, unknown>
    const message = oneLine(body.message)
    if (message) {
      return message
    }
    const detail = oneLine(body.detail)
    if (detail) {
      return detail
    }
  }
  return oneLine(transportMessage) || oneLine(statusText)
}

function headerValue(headers: unknown, name: string): string | null {
  if (!headers || typeof headers !== 'object') {
    return null
  }
  const record = headers as Record<string, unknown>
  const wanted = name.toLowerCase()
  for (const key of Object.keys(record)) {
    if (key.toLowerCase() === wanted) {
      const value = record[key]
      return typeof value === 'string' && value.trim() ? value.trim() : null
    }
  }
  return null
}

/** Field names from `fields` (objects `{field}` or plain strings). */
function fieldNames(value: unknown): string[] {
  if (!Array.isArray(value)) {
    return []
  }
  const names: string[] = []
  for (const entry of value) {
    const name =
      typeof entry === 'string'
        ? entry
        : entry && typeof entry === 'object'
          ? ownString((entry as Record<string, unknown>).field)
          : null
    if (name && names.indexOf(name) === -1) {
      names.push(name)
    }
  }
  return names
}

function stringField(value: unknown): string | null {
  const text = oneLine(value)
  return text
}

function timeoutCode(code: string | null, message: string | null): boolean {
  if (code && TIMEOUT_CODES.indexOf(code) !== -1) {
    return true
  }
  return !!message && /timeout of \d+ms exceeded/i.test(message)
}

type LooseFailure = {
  message?: unknown
  code?: unknown
  response?: {
    status?: unknown
    statusText?: unknown
    data?: unknown
    headers?: unknown
    config?: unknown
  }
  config?: unknown
}

/**
 * Turn anything a transport rejected with into the one normalized shape.
 * Idempotent: an already-normalized error is returned untouched.
 */
export function normalizeApiError(error: unknown): ApiError {
  if (isApiError(error)) {
    return error
  }

  const source = (error && typeof error === 'object' ? error : {}) as LooseFailure
  const transportMessage = ownString(source.message)
  const code = ownString(source.code)
  const rawResponse = source.response && typeof source.response === 'object' ? source.response : undefined

  if (rawResponse && typeof rawResponse.status === 'number') {
    const status = rawResponse.status
    const data = rawResponse.data
    const body = data && typeof data === 'object' ? (data as Record<string, unknown>) : {}
    const requestId = stringField(body.request_id) || headerValue(rawResponse.headers, 'x-request-id')
    const response: ApiErrorResponse = {
      status,
      statusText: ownString(rawResponse.statusText) || undefined,
      data: rawResponse.data,
      headers: rawResponse.headers,
      config: rawResponse.config,
    }
    return new ApiError('server', serverMessage(data, transportMessage, response.statusText || null) || 'Request failed with status ' + status, {
      status,
      error_code: stringField(body.error_code),
      request_id: requestId,
      fields: fieldNames(body.fields),
      response,
      config: source.config !== undefined ? source.config : rawResponse.config,
      code: code || undefined,
    })
  }

  if (timeoutCode(code, transportMessage)) {
    return new ApiError('timeout', oneLine(transportMessage) || TIMEOUT_MESSAGE, { code: code || undefined })
  }

  return new ApiError('network', oneLine(transportMessage) || NETWORK_MESSAGE, { code: code || undefined })
}
