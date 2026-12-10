import axios, { AxiosRequestConfig, InternalAxiosRequestConfig } from "axios";
import store from "../store";
import { serializeParams } from "./apiPath";
import { normalizeApiError } from "./apiError";

/*
 * The one API client for this frontend (task 12.4).
 *
 * Every request in `src/services` goes through `http` below, which applies the
 * base URL, the bearer/CSRF headers and the 401-refresh replay. Two rules keep
 * URLs from being assembled by hand:
 *
 *  - Query values are passed as a structured `params` object, never concatenated
 *    into the URL, so axios percent-encodes `&`, `?`, `/`, `#` and spaces.
 *  - Dynamic path segments go through `src/services/apiPath.ts`, which validates
 *    the identifier format and percent-encodes the value.
 *
 * Diagnostics use `src/services/logger.ts` (redacting); `console.*` of
 * signatures, keys, tokens or payloads is rejected by `no-sensitive-logging`.
 */

const access_token_refresh = 'v1/public/login/access_token_refresh'
const logout_endpoint = 'v1/public/login/logout'

/*
 * Base for uploaded files (`upload_files/...`). The backend stores them under
 * its own origin and returns a *relative* path, so the client supplies the
 * origin. This used `VUE_APP_WHITE_LABEL_URL`, which is the white-label site,
 * not the storage origin: in development that is the remote
 * `public.desa.lunarxy.com`, so an image uploaded to the local API resolved to
 * a host that never had it (`NS_ERROR_DOM_NETWORK_ERR`).
 *
 * First non-empty value wins:
 *   VUE_APP_ASSETS_URL        static/CDN origin, or `/` when uploads share the SPA origin
 *   VUE_APP_BASEURL           the API origin, where the backend writes them
 *   VUE_APP_WHITE_LABEL_URL   legacy fallback
 *
 * Every call site concatenates `PUBLIC_URL + <relative API path>`, so the value
 * keeps a single trailing slash.
 */
function uploadBaseUrl(): string {
    const base =
        process.env.VUE_APP_ASSETS_URL ||
        process.env.VUE_APP_BASEURL ||
        process.env.VUE_APP_WHITE_LABEL_URL ||
        '/'
    return base.endsWith('/') ? base : base + '/'
}

export const PUBLIC_URL = uploadBaseUrl();
const baseURL= process.env.VUE_APP_BASEURL;
const headers = {
    "Content-type": "application/json"
}

// Cookie-authenticated endpoints (task 8.1/8.4): they carry no bearer token and
// must echo `X-CSRF-Token`. Every other request is authenticated by the access
// token held in memory.
const session_endpoints = [access_token_refresh, logout_endpoint]
const mutating_methods = ['post', 'put', 'patch', 'delete']
const csrf_cookie_name = 'eara_csrf'

// Private flags carried on the request config. `mergeConfig` copies unknown
// keys, so they survive the replay in the response interceptor.
type SessionConfig = AxiosRequestConfig & {
    _sessionRetried?: boolean
    _skipSessionRedirect?: boolean
}

const http = axios.create({
    baseURL: baseURL,
    headers: headers,
    // One serializer for every request (task 12.4): `encodeURIComponent` for
    // keys and values, so a space is `%20` and `&`, `?`, `/`, `#` stay inside
    // the value they belong to.
    paramsSerializer: { serialize: serializeParams },
    // The refresh token is an HttpOnly cookie, so every call has to send
    // credentials (task 8.1). CORS only approves the configured origins.
    withCredentials: true
})

export function isSessionEndpoint(url?: string): boolean {
    return !!url && session_endpoints.indexOf(url) !== -1
}

/** CSRF value to echo in `X-CSRF-Token`; it is not a credential (task 8.4). */
export function csrfToken(): string {
    if (store.state.csrf_token) {
        return store.state.csrf_token
    }
    // Fallback for a value the server sets as a readable cookie.
    const match = document.cookie.match(new RegExp('(?:^|; )' + csrf_cookie_name + '=([^;]*)'))
    return match ? decodeURIComponent(match[1]) : ''
}

export function redirectToLogin(): void {
    if (process.env.VUE_APP_WHITE_LABEL_IS_DEVELOPMENT !== "true"){
        window.location.href = "/Logout";
    } else {
        window.location.href = '/earastellaradmin/Logout';
    }
}

/** The /Logout route is terminal: redirecting there again would loop. */
export function isLogoutRoute(): boolean {
    return /\/logout\/?$/i.test(window.location.pathname)
}

let refresh_in_flight: Promise<string> | null = null

interface RefreshOptions {
    /** Do not redirect on failure; the caller clears the local session. */
    silent?: boolean
    /** Bounded so a dead API cannot stall the first paint at boot. */
    timeout?: number
}

/**
 * Rotate the refresh cookie, once, no matter how many requests got a 401 at the
 * same time. The server revokes the whole family when an already-rotated token
 * is presented again, so two parallel refreshes would log the user out.
 */
export function refreshSession(options: RefreshOptions = {}): Promise<string> {
    if (!refresh_in_flight) {
        const config: SessionConfig = {
            _skipSessionRedirect: !!options.silent,
            timeout: options.timeout || 15000
        }
        refresh_in_flight = http.get(access_token_refresh, config)
            .then(response => {
                store.commit('AUTH_SUCCESS', response.data)
                return response.data.access_token as string
            })
            .finally(() => {
                refresh_in_flight = null
            })
    }
    return refresh_in_flight
}

http.interceptors.request.use(
    function (config: InternalAxiosRequestConfig) {
        if (!config) {
            config = {data: undefined, headers: undefined};
        }
        if (!config.headers) {
            config.headers = new axios.AxiosHeaders();
        }
        // Configura el tipo de contenido como form-urlencoded para que no vaya como json
        config.headers.set('Content-Type', 'application/x-www-form-urlencoded');

        if (isSessionEndpoint(config.url)) {
            // Cookie-authenticated: never a bearer, always the CSRF value.
            const csrf = csrfToken()
            if (csrf) {
                config.headers.set('X-CSRF-Token', csrf)
            }
        } else {
            if (store.state.token) {
                config.headers.set('Authorization', 'Bearer ' + store.state.token)
            }
            // Cookie-authenticated mutations would need it too; sending it on
            // bearer mutations is harmless and keeps the rule in one place.
            const method = (config.method || '').toLowerCase()
            if (mutating_methods.indexOf(method) !== -1) {
                const csrf = csrfToken()
                if (csrf) {
                    config.headers.set('X-CSRF-Token', csrf)
                }
            }
        }
        config.headers['white-label-access-key'] = 'earastellar';
        return config;
    }, function (error) {
        // Do something with request error
        return Promise.reject(error);
    });

http.interceptors.response.use(
    (response) => {
        // Any status code that lie within the range of 2xx cause this function to trigger
        // Do something with response data
        return response
    },
    (err) => {
        // Any status codes that falls outside the range of 2xx cause this function to trigger
        // Do something with response error
        if (err.response === undefined){
            return Promise.reject(normalizeApiError(err))
        }
        const status = err.response.status
        const original = err.response.config as SessionConfig
        if (!original) {
            return Promise.reject(normalizeApiError(err))
        }
        // Refresh and logout are cookie-authenticated, so a 401 means the
        // session is gone and a 403 means the CSRF value was refused (task
        // 8.4). Neither is fixed by refreshing: go back to the login page,
        // unless we are already on the logout route (that would loop).
        if (isSessionEndpoint(original.url)) {
            if ((status === 401 || status === 403) &&
                original.url !== logout_endpoint &&
                !original._skipSessionRedirect &&
                !isLogoutRoute()) {
                redirectToLogin()
            }
            return Promise.reject(normalizeApiError(err))
        }
        if (status !== 401) {
            return Promise.reject(normalizeApiError(err))
        }
        // A fresh access token was still refused: the session itself is over.
        if (original._sessionRetried) {
            redirectToLogin()
            return Promise.reject(normalizeApiError(err))
        }
        // Access token expired (or missing after a reload): refresh once and
        // replay the original request. The replay re-enters the request
        // interceptor, which stamps the new bearer from the store, and carries
        // `_sessionRetried` so a second 401 cannot loop.
        original._sessionRetried = true
        // A failed refresh already redirected from its own response handler;
        // here the original request only has to reject.
        return refreshSession().then(() => http(original))
    }
)

export default http
