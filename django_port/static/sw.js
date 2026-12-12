/* Service Worker for Stanford Vocabulary (Django).
 * Caches only static shell assets (icons and manifest). Never caches HTML pages,
 * API responses, user data, audio, or answer keys (SPEC §12).
 */
const CACHE_NAME = "stanford-vocab-shell-v3";
const SHELL_ASSETS = [
  "/static/icon.svg",
  "/static/icon-192.png",
  "/static/icon-512.png",
  "/static/apple-icon.png",
  "/manifest.webmanifest",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) =>
        Promise.all(
          SHELL_ASSETS.map((asset) =>
            fetch(asset, { cache: "no-cache" })
              .then((response) => {
                if (response && response.ok) {
                  return cache.put(asset, response);
                }
                return undefined;
              })
              .catch(() => undefined),
          ),
        ),
      )
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith("stanford-vocab-shell-") && key !== CACHE_NAME)
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "CLEAR_USER_CACHE") {
    const port = event.ports && event.ports[0];
    event.waitUntil(
      caches.keys()
        .then((keys) => Promise.all(keys
          .filter((key) => key.startsWith("stanford-vocab-") && key !== CACHE_NAME)
          .map((key) => caches.delete(key))))
        .catch(() => undefined)
        .then(() => {
          if (port) {
            port.postMessage({ type: "CLEAR_USER_CACHE_DONE" });
          }
        }),
    );
  }
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (request.mode === "navigate" && !url.pathname.startsWith("/api/")) {
    event.respondWith(fetch(request).catch(offlinePage));
    return;
  }
  if (!SHELL_ASSETS.includes(url.pathname)) return;

  event.respondWith(
    caches.match(request, { cacheName: CACHE_NAME }).then((cached) => cached || fetch(request)),
  );
});

// Generated locally. No page, request URL or account information is stored.
function offlinePage() {
  return new Response(`<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#111111"><title>Нет сети · Stanford Vocabulary</title>
<style>
body{margin:0;background:#f7f7f5;color:#111;display:grid;place-items:center;min-height:100dvh;font:16px/1.5 system-ui,sans-serif}
main{width:min(440px,92%);background:white;border:1px solid #ddd;border-radius:22px;overflow:hidden}
header{display:flex;align-items:center;gap:12px;background:#111;color:white;padding:22px;font-weight:600}
img{border-radius:10px}a{background:#ffb703;color:#111;border-radius:11px;padding:9px}
section{padding:clamp(20px,5vw,36px)}h1{margin:0;font-size:28px}p{color:#555;margin:10px 0 26px}
a{display:block;text-align:center;text-decoration:none;font-weight:600;padding:14px}
</style><main><header><img src="/static/icon.svg" width="36" height="36" alt=""> Stanford Vocabulary</header><section>
<h1>Нет подключения</h1><p>Проверьте Wi-Fi или мобильный интернет и попробуйте открыть страницу ещё раз.</p>
<a href="">Повторить попытку</a></section></main></html>`,
    { status: 503, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } });
}
