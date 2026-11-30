/* Alexandria service worker: makes the installed app (iOS/Android home screen) start instantly
   and open even when the server is unreachable. `vite build` (pwa/plugin.ts) fills in the build
   version and the list of bundle files; the dev server registers no worker.

   - The app shell (index.html + the hashed bundle) is precached per build. Navigations go to the
     network first, so a new deploy is picked up on the next launch, and fall back to the shell.
   - Hashed /assets/ files are immutable: served from the cache.
   - Fonts, icons and the manifest: cache first, refreshed in the background; fonts and the
     manifest are fetched at install so the first offline start looks right.
   - /api/ is never touched: books, covers, auth and uploads always go to the server. Books the
     operator opened are kept for offline reading by the app itself, in IndexedDB
     (src/stores/offline.ts), not here. */

const VERSION = '__BUILD_VERSION__'
const PRECACHE = /** @type {string[]} */ (__PRECACHE_URLS__)
const STATIC_URLS = /** @type {string[]} */ (__STATIC_URLS__)
const SHELL = `alexandria-shell-${VERSION}`
const STATIC = 'alexandria-static'
const NAV_TIMEOUT_MS = 4000

self.addEventListener('install', (event) => {
  event.waitUntil(
    Promise.all([
      caches
        .open(SHELL)
        .then((cache) => cache.addAll(['/', ...PRECACHE].map((url) => new Request(url, { cache: 'reload' })))),
      // Best effort: a missing font must not stop the new build from installing.
      caches
        .open(STATIC)
        .then((cache) => Promise.allSettled(STATIC_URLS.map((url) => cache.add(new Request(url, { cache: 'reload' }))))),
    ]).then(() => self.skipWaiting()),
  )
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith('alexandria-shell-') && k !== SHELL).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  )
})

self.addEventListener('fetch', (event) => {
  const { request } = event
  if (request.method !== 'GET') return
  const url = new URL(request.url)
  if (url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return

  if (request.mode === 'navigate') {
    event.respondWith(navigate(request))
  } else if (url.pathname.startsWith('/assets/')) {
    event.respondWith(cacheFirst(request))
  } else if (/^\/(fonts|icons)\/|^\/(favicon\.svg|manifest\.webmanifest)$/.test(url.pathname)) {
    event.respondWith(staleWhileRevalidate(request))
  }
})

/** Network first (bounded wait), then the precached shell: every route is the same SPA page. */
async function navigate(request) {
  const network = fetch(request)
  try {
    const response = await Promise.race([
      network,
      new Promise((_, reject) => setTimeout(() => reject(new Error('timeout')), NAV_TIMEOUT_MS)),
    ])
    if (response.ok) {
      const copy = response.clone()
      caches.open(SHELL).then((cache) => cache.put('/', copy))
      return response
    }
    return (await caches.match('/', { cacheName: SHELL })) ?? response
  } catch {
    const cached = await caches.match('/', { cacheName: SHELL })
    if (cached) {
      network.catch(() => {}) // the late answer (or failure) is not needed any more
      return cached
    }
    return network
  }
}

async function cacheFirst(request) {
  const cached = await caches.match(request)
  if (cached) return cached
  const response = await fetch(request)
  if (response.ok) {
    const copy = response.clone()
    caches.open(SHELL).then((cache) => cache.put(request, copy))
  }
  return response
}

async function staleWhileRevalidate(request) {
  const cache = await caches.open(STATIC)
  const cached = await cache.match(request)
  const refresh = fetch(request)
    .then((response) => {
      if (response.ok) cache.put(request, response.clone())
      return response
    })
    .catch(() => undefined)
  if (cached) return cached
  return (await refresh) ?? fetch(request)
}
