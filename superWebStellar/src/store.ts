import { createStore } from 'vuex'
import createPersistedState from "vuex-persistedstate";
// Relative import on purpose: store.ts is loaded by the `node --test` harness,
// which has no webpack `@/` alias (only `tests/alias.ts` installs one, and not
// every suite imports it).
import { currentLocaleOverride } from "./services/localeOverride";

const PERSIST_KEY = 'earastellar'

// Demo door (`?lang=en`): pins the UI language for this page load. It is kept
// out of the store state on purpose — committing `LOCALE` would persist it
// through the plugin below and the override would survive the demo. Empty
// unless the URL asks for a supported locale, so the normal path is unchanged.
const LOCALE_OVERRIDE = currentLocaleOverride()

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
    // Only non-credential values survive a reload: the CSRF value (echoed in
    // `X-CSRF-Token`, needed to bootstrap the first refresh) and the UI locale.
    // `token` is memory-only; the refresh token never reaches script.
    paths: ['csrf_token', 'locale']
  })],
  state: {
    token: '',
    csrf_token: '',
    user_id: '',
    expiration: 0,
    url_img_profile: '',
    current_wallet: '',
    locale: '',
    kyc_valid: false,
    blockchain_op_progress: {
      op: '',
      progress: true,
      title: "",
      step: 0,
      message: "blockchainDialog.confirmTransaction"
    },
  },
  mutations: {
    AUTH_SUCCESS(state, data) {
      state.token = data.access_token
      state.csrf_token = data.csrf_token || ''
      state.user_id = data.user_id
      state.expiration = data.expiration
      state.url_img_profile = data.file_profile
    },
    AUTH_LOGOUT(state) {
      state.token = ''
      state.csrf_token = ''
      state.user_id = ''
      state.expiration = 0
      state.url_img_profile = ''
    },
    UPDATE_IMG_PROFILE(state, file_profile) {
      state.url_img_profile = file_profile
    },
    ADDRESS_CHANGED(state, data) {
      state.current_wallet = data
    },
    LOCALE(state, locale) {
      state.locale = locale
    },
    BLOCKCHAIN_OP_PROGRESS(state, data) {
      state.blockchain_op_progress = data
    },
    KYC_VALID(state, data) {
      state.kyc_valid = data
    }

  },
  getters: {
    isLoggedIn: state => !!state.token && state.expiration > Date.UTC(new Date().getUTCFullYear(), new Date().getUTCMonth(), new Date().getUTCDate(), new Date().getUTCHours(), new Date().getUTCMinutes(), new Date().getUTCSeconds(), new Date().getUTCMilliseconds()),
    getKYCValid: state => state.kyc_valid,
    getUrlImgProfile: state => state.url_img_profile,
    getCurrentWallet: state => state.current_wallet,
    getLocale: state => LOCALE_OVERRIDE || state.locale,
    getBlockchainOpProgress: state => state.blockchain_op_progress,
    getUserId: state => state.user_id,
  },
  actions: {
  },
  modules: {
  }
})
