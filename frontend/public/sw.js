// A network error at launch gets a public retry page. Pass everything else
// straight to the browser, including API, downloads and authenticated pages.
// No cached application code, credentials, device data or background sync.
self.addEventListener('fetch', event => {
  const { request } = event
  if (request.method !== 'GET' || request.mode !== 'navigate') return
  const url = new URL(request.url)
  if (url.origin !== self.location.origin || (url.pathname !== '/' && url.pathname !== '/login')) return

  event.respondWith(fetch(request).catch(() => new Response(`<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Can’t reach TOD</title>
<style>
  html { color-scheme: light; font: 1rem/1.5 system-ui, sans-serif }
  body { min-height: 100svh; margin: 0; display: grid; place-items: center }
  main { max-width: 22rem; padding: 2rem }
  h1 { font-size: 1.55rem }
  a { display: inline-block; padding: .7rem 1.2rem; background: #3c45c3; color: white; border-radius: 2rem }
</style>
<main>
  <h1>Can’t reach TOD</h1>
  <p>Check your network connection or VPN. Live device information needs a connection to your TOD server.</p>
  <a href="/">Try again</a>
</main></html>`, {
    status: 503,
    headers: {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-store',
      'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
    },
  })))
})
