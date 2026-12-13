const CACHE_NAME = 'rail-madad-shell-v14';
const APP_SHELL = ['/', '/static/styles.css', '/static/auth.css', '/static/offline-queue.js', '/static/app.js'];
const APP_SHELL_SET = new Set(APP_SHELL);
const SYNC_TAG = 'rail-madad-sync-complaints';

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(APP_SHELL)));
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(
    keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key))
  )));
  self.clients.claim();
});

function isCacheablePublicAsset(request, url, response) {
  if (!response || !response.ok || response.type !== 'basic') return false;
  const cacheControl = (response.headers.get('cache-control') || '').toLowerCase();
  if (cacheControl.includes('no-store') || cacheControl.includes('private')) return false;
  if (response.headers.has('set-cookie')) return false;
  if (request.mode === 'navigate' && url.pathname === '/') return true;
  return APP_SHELL_SET.has(url.pathname);
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  const url = new URL(request.url);
  // Private/authenticated API calls, uploads, and attachment downloads must never enter shared SW cache.
  if (request.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/')) {
    return;
  }

  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request).then((response) => {
        if (isCacheablePublicAsset(request, url, response)) {
          const copy = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put('/', copy));
        }
        return response;
      }).catch(() => caches.match('/'))
    );
    return;
  }

  if (!APP_SHELL_SET.has(url.pathname)) {
    return;
  }

  event.respondWith(
    fetch(request).then((response) => {
      if (isCacheablePublicAsset(request, url, response)) {
        const copy = response.clone();
        caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
      }
      return response;
    }).catch(() => caches.match(request))
  );
});

self.addEventListener('sync', (event) => {
  if (event.tag !== SYNC_TAG) return;
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
      clients.forEach((client) => client.postMessage({ type: 'RAIL_MADAD_SYNC_QUEUE', source: 'background-sync' }));
    })
  );
});
