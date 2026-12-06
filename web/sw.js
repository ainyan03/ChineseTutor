// 静的ファイルのみキャッシュ（API と音声はキャッシュしない）
const C = 'ct-v12', FILES = ['/', '/index.html', '/style.css', '/app.js', '/manifest.webmanifest'];
// 新しい版はすぐ有効化し（skipWaiting / clients.claim）、ページ側は controllerchange で再読み込みする
self.addEventListener('install', (e) => e.waitUntil(caches.open(C).then((c) => c.addAll(FILES)).then(() => self.skipWaiting())));
self.addEventListener('activate', (e) => e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== C).map((k) => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener('fetch', (e) => {
  const u = new URL(e.request.url);
  if (u.pathname.startsWith('/api/') || u.pathname === '/ca.crt' || e.request.method !== 'GET' || u.origin !== location.origin) return;
  // 同一オリジンの 200 応答だけをキャッシュする（エラー応答・206 等で正常なキャッシュを上書きしない）
  e.respondWith(fetch(e.request).then((r) => {
    if (r.status === 200 && r.type === 'basic') { const cp = r.clone(); caches.open(C).then((c) => c.put(e.request, cp)).catch(() => {}); }
    return r;
  }).catch(() => caches.match(e.request)));
});
