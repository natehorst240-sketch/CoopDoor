// Minimal service worker: makes the dashboard installable and shows a short
// offline notice. Nothing is cached: door status and commands must be live.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

const OFFLINE = `<!DOCTYPE html><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Coop door</title><body style="font-family:system-ui;padding:24px">
<h1>Coop door</h1><p>Can't reach the coop server. Check your connection and try again.</p>
<button onclick="location.reload()">Retry</button></body>`;

self.addEventListener("fetch", (e) => {
  if (e.request.mode !== "navigate") return; // API, WebSocket, scripts: straight to network
  e.respondWith(fetch(e.request).catch(() =>
    new Response(OFFLINE, {headers: {"Content-Type": "text/html; charset=utf-8"}})));
});
