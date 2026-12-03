import store from "@/store";
import http, { isLogoutRoute, refreshSession } from "./Http-common";

const logout_endpoint = 'v1/public/login/logout'
const logout_timeout_ms = 5000
const restore_timeout_ms = 6000

/**
 * Restore the session after a reload (task 8.1).
 *
 * The access token is memory-only, so the only way back in is the HttpOnly
 * refresh cookie. The CSRF value saved in the store is what makes that first
 * call acceptable; without it there is nothing to present and the user simply
 * lands on the login page. Resolves either way: a refused refresh clears the
 * local session and the router guard redirects.
 */
export function restoreSession(): Promise<void> {
    if (isLogoutRoute() || !store.state.csrf_token) {
        return Promise.resolve()
    }
    return refreshSession({ silent: true, timeout: restore_timeout_ms })
        .then(() => undefined)
        .catch(() => {
            store.commit('AUTH_LOGOUT')
        })
}

/**
 * Server-side logout (task 8.1): revoke the refresh family before dropping the
 * local state. The call is cookie+CSRF authenticated, so it is skipped when no
 * CSRF value is known (the server would answer 403 and leave the cookie alive
 * anyway), and a transport failure never blocks the redirect. Clearing the CSRF
 * value also stops `restoreSession` from logging the user back in on reload.
 */
export function logoutSession(): Promise<void> {
    if (!store.state.csrf_token) {
        store.commit('AUTH_LOGOUT')
        return Promise.resolve()
    }
    return http.post(logout_endpoint, null, { timeout: logout_timeout_ms })
        .catch(() => null)
        .then(() => {
            store.commit('AUTH_LOGOUT')
        })
}
