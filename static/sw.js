const CACHE_NAME = 'ludo-india-v1';
const PRECACHE_URLS = [
    '/css/style.css',
    '/manifest.json',
    '/icons/icon-192.png',
    '/icons/icon-512.png'
];

self.addEventListener('install', (event) => {
    event.waitUntil(
        caches.open(CACHE_NAME)
            .then((cache) => cache.addAll(PRECACHE_URLS))
            .then(() => self.skipWaiting())
    );
});

self.addEventListener('activate', (event) => {
    event.waitUntil(
        caches.keys().then((keys) =>
            Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
        ).then(() => self.clients.claim())
    );
});

self.addEventListener('fetch', (event) => {
    const req = event.request;
    if (req.method !== 'GET') return;
    const url = new URL(req.url);

    // Never intercept WebSocket, API endpoints, or third-party auth
    if (url.origin !== self.location.origin || url.pathname.startsWith('/api/') || url.pathname === '/ws') {
        return;
    }

    event.respondWith(
        fetch(req)
            .then((resp) => {
                if (resp && resp.status === 200 && url.pathname !== '/') {
                    const clone = resp.clone();
                    caches.open(CACHE_NAME).then((cache) => cache.put(req, clone));
                }
                return resp;
            })
            .catch(() => caches.match(req))
    );
});
