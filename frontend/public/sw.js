// Travel Buddy service worker: makes the app installable and keeps your last trips readable offline
// (hills often have no signal). App shell = cache-first; trip API = network-first with cached fallback.
const VERSION = 'tb-v5'
const SHELL = ['/', '/manifest.webmanifest', '/icon-192.png', '/icon-512.png']

self.addEventListener('install', e => {
  e.waitUntil(caches.open(VERSION).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()))
})

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== VERSION).map(k => caches.delete(k)))).then(() => self.clients.claim()))
})

self.addEventListener('fetch', e => {
  const req = e.request
  if (req.method !== 'GET') return
  const url = new URL(req.url)
  if (url.origin !== location.origin) return
  // trip data: fresh when online, last copy when offline
  if (url.pathname.startsWith('/api/trip') || url.pathname === '/api/trips') {
    e.respondWith(
      fetch(req).then(res => {
        if (res.ok) { const copy = res.clone(); caches.open(VERSION).then(c => c.put(req, copy)) }
        return res
      }).catch(() => caches.match(req).then(r => r || new Response(JSON.stringify({ detail: 'offline' }), { status: 503, headers: { 'Content-Type': 'application/json' } })))
    )
    return
  }
  if (url.pathname.startsWith('/api/')) return
  // hashed assets never change: cache-first
  if (url.pathname.startsWith('/assets/')) {
    e.respondWith(caches.match(req).then(r => r || fetch(req).then(res => { const copy = res.clone(); caches.open(VERSION).then(c => c.put(req, copy)); return res })))
    return
  }
  // navigation: network-first so new builds show up, shell when offline
  if (req.mode === 'navigate') {
    e.respondWith(fetch(req, { cache: 'no-cache' }).then(res => { const copy = res.clone(); caches.open(VERSION).then(c => c.put('/', copy)); return res }).catch(() => caches.match('/')))
  }
})
