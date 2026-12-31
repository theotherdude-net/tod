/// <reference types="node" />
// @vitest-environment node
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { expect, it, vi } from 'vitest'

const origin = 'https://tod.example.test'
const text = (file: string) => readFileSync(file, 'utf8')

it('installs locally from a stable root address with regular, maskable and Apple icons', () => {
  const html = text('index.html')
  expect(html).toContain('rel="manifest" href="/app.webmanifest"')
  expect(html).toContain('rel="apple-touch-icon" href="/apple-touch-icon.png"')
  expect(html).toContain('viewport-fit=cover')
  expect(html).toContain('name="theme-color"')
  expect(html).toContain('name="color-scheme" content="light"')
  expect(html).not.toContain('dns-prefetch')
  const manifest = JSON.parse(text('public/app.webmanifest'))
  expect(manifest).toMatchObject({
    name: 'The Other Dude', short_name: 'TOD', id: '/', scope: '/', start_url: '/', display: 'standalone',
  })
  expect(manifest.theme_color).toMatch(/^#[a-f0-9]{6}$/i)
  expect(manifest.background_color).toMatch(/^#[a-f0-9]{6}$/i)
  expect(manifest.theme_color).toBe('#f5f5f7')
  expect(manifest.background_color).toBe(manifest.theme_color)
  const sizes = []
  for (const icon of [...manifest.icons, { src: '/apple-touch-icon.png', sizes: '180x180', purpose: 'apple' }]) {
    expect(icon.src).toMatch(/^\/[a-z0-9-]+\.png$/)
    const bytes = readFileSync('public' + icon.src)
    expect(bytes.subarray(1, 4).toString()).toBe('PNG')
    expect(bytes.readUInt32BE(16) + 'x' + bytes.readUInt32BE(20)).toBe(icon.sizes)
    sizes.push(icon.sizes + '/' + (icon.purpose ?? 'any'))
  }
  expect(sizes).toEqual(expect.arrayContaining(['192x192/any', '512x512/any', '512x512/maskable']))
})

type Event = {
  request: { method: string; mode: string; url: string }
  respondWith: (response: Promise<Response>) => void
}

function worker() {
  let onFetch: (event: Event) => void
  const fetch = vi.fn()
  const self = {
    location: { origin },
    addEventListener: (type: string, fn: typeof onFetch) => {
      if (type === 'fetch') onFetch = fn
    },
  }
  // Exercise the shipped worker with no storage, API or network available.
  runInNewContext(text('public/sw.js'), { self, fetch, URL, Response })
  function navigate(path: string, method = 'GET', mode = 'navigate') {
    const request = { method, mode, url: new URL(path, origin).href }
    const respondWith = vi.fn()
    onFetch({ request, respondWith })
    return { request, respondWith }
  }
  return { fetch, navigate }
}

it('never handles API, stream, socket, asset, non-navigation or external requests', () => {
  const { fetch, navigate } = worker()
  for (const path of ['/api/auth/me', '/api/auth/phone/finish', '/api/events', '/ws/ssh', '/assets/app.js',
    '/map', '/settings', '/reset-password?token=example', 'https://elsewhere.example.test/']) {
    expect(navigate(path).respondWith).not.toHaveBeenCalled()
  }
  expect(navigate('/', 'POST').respondWith).not.toHaveBeenCalled()
  expect(navigate('/login', 'GET', 'cors').respondWith).not.toHaveBeenCalled()
  expect(fetch).not.toHaveBeenCalled()
})

it('preserves HTTP errors and serves a public retry screen only on network failure', async () => {
  const { fetch, navigate } = worker()
  const error = new Response('Unavailable', { status: 502 })
  fetch.mockResolvedValueOnce(error)
  const result = navigate('/')
  expect(fetch).toHaveBeenCalledWith(result.request)
  expect(await result.respondWith.mock.calls[0][0]).toBe(error)
  for (const path of ['/', '/login', '/login?phone=1']) {
    fetch.mockRejectedValueOnce(new Error('offline'))
    const r = await navigate(path).respondWith.mock.calls[0][0] as Response
    expect(r.status).toBe(503)
    expect(r.headers.get('cache-control')).toBe('no-store')
    const body = await r.text()
    expect(body).toContain('Try again')
    expect(body).toContain('connection')
    expect(body).toContain('color-scheme: light;')
    expect(body).not.toMatch(/<script|phone=1|https?:\//i)
  }
})
