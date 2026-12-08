const SHELL_CACHE = "north-pole-collector-shell-v11";
const scope = new URL(self.registration.scope);
const shellPaths = new Set([scope.pathname, new URL("index.html", scope).pathname]);
const shellFiles = new Map([
  [scope.href, "text/html"],
  [new URL("styles.css?v=1.4.1", scope).href, "text/css"],
  [new URL("app.js?v=1.4.1", scope).href, "javascript"],
]);

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const entries = await Promise.all(Array.from(shellFiles, async ([url, contentType]) => {
      const response = await fetch(url, {cache: "reload", redirect: "error"});
      if (!response.ok || !response.headers.get("content-type")?.includes(contentType)) {
        throw new Error("Collector shell unavailable");
      }
      return [url, response];
    }));
    const cache = await caches.open(SHELL_CACHE);
    await Promise.all(entries.map(([url, response]) => cache.put(url, response)));
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const names = await caches.keys();
    await Promise.all(names.filter((name) => name.startsWith("north-pole-collector-shell-") && name !== SHELL_CACHE)
      .map((name) => caches.delete(name)));
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin) return;
  // Only the generic, versioned UI is cached. Login and live data always go to the server.
  const key = request.mode === "navigate" && shellPaths.has(url.pathname) ? scope.href : url.href;
  if (!shellFiles.has(key)) return;
  event.respondWith(caches.open(SHELL_CACHE).then(async (cache) => await cache.match(key) || fetch(request)));
});
