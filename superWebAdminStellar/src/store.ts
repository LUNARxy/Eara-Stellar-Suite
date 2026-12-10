import { createStore } from 'vuex'
import createPersistedState from "vuex-persistedstate";

const PERSIST_KEY = 'earastellar_admin'

// Task 8.1: older builds kept `token` and `token_refresh` in localStorage. The
// access token now lives in memory only and the refresh token is an HttpOnly
// cookie, so the leftover copy is purged once instead of being rehydrated.
try {
  const raw = window.localStorage.getItem(PERSIST_KEY)
  if (raw) {
    const persisted = JSON.parse(raw)
    if (persisted && (persisted.token || persisted.token_refresh)) {
      delete persisted.token
      delete persisted.token_refresh
      window.localStorage.setItem(PERSIST_KEY, JSON.stringify(persisted))
    }
  }
} catch (e) {
  window.localStorage.removeItem(PERSIST_KEY)
}

export default createStore({
  plugins: [createPersistedState({
    key: PERSIST_KEY,
    // Only the CSRF value and the UI locale survive a reload. The CSRF value
    // is not a credential, and it is what lets the first refresh after a
    // reload be accepted. The access token is memory-only and the refresh
    // token never reaches script (task 8.1).
    paths: ['csrf_token', 'locale']
  })],
  state: {
    token: '',
    csrf_token: '',
    current_wallet: '',
    expiration: 0,
    locale: '',
  },
  mutations: {
    AUTH_SUCCESS(state, data) {
      state.token = data.access_token
      state.csrf_token = data.csrf_token || ''
      state.expiration = data.expiration
    },
    AUTH_LOGOUT(state) {
      state.token = ''
      state.csrf_token = ''
      state.expiration = 0
    },
    ADDRESS_CHANGED(state, data) {
      state.current_wallet = data
    },
    LOCALE(state, locale) {
      state.locale = locale
    },

  },
  getters: {
    isLoggedIn: state => !!state.token && state.expiration > Date.UTC(new Date().getUTCFullYear(),new Date().getUTCMonth(), new Date().getUTCDate(), new Date().getUTCHours(), new Date().getUTCMinutes(), new Date().getUTCSeconds(), new Date().getUTCMilliseconds()),
    getCurrentWallet: state => state.current_wallet,
    getLocale: state => state.locale,
  },
  actions: {
  },
  modules: {
  }
})
