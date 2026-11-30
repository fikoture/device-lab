// Minimal service worker: makes the page installable as an app and keeps the app shell available.
// Questions and answers always go to the server (they need the model), nothing private is cached.
const SHELL = "quiz-shell-v1";
self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(["/", "/static/icon-192.png"])));
  self.skipWaiting();
});
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (url.pathname.startsWith("/api/")) return;           // never cache API calls
  e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
});
