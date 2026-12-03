/**
 * PWA service-worker registration.
 *
 * This used to be an inline `<script>` in `public/index.html`. Task 11.3 moved
 * it into the bundle because the Content Security Policy forbids inline script
 * (`script-src 'self'`). Behaviour is unchanged: register `sw.js` if the
 * browser supports it, and ignore failures (offline support is optional).
 */
export function registerServiceWorker(): void {
  if (typeof navigator === 'undefined' || !('serviceWorker' in navigator)) {
    return
  }
  navigator.serviceWorker.register('sw.js').catch(() => {
    // No service worker: the app still works online.
  })
}
