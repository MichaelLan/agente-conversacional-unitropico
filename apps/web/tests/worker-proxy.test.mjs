import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import worker, {
  API_SECURITY_HEADERS, FAQ_CACHE_CONTROL, SOURCE_CACHE_CONTROL, SOURCE_CSP,
  buildUpstreamRequest, contentDisposition, decideRoute, etagMatches, parseRangeHeader, parseSourceMeta,
} from '../worker/index.js'
import { webRoot } from './support/load.mjs'

const ORIGIN = 'https://web.example'
const decide = (method, path) => decideRoute(method, new URL(path, ORIGIN))

test('allowed routes are proxied without the /api prefix', () => {
  assert.deepEqual(decide('POST', '/api/chat'), { action: 'proxy', path: '/chat' })
  assert.deepEqual(decide('GET', '/api/health'), { action: 'proxy', path: '/health' })
  assert.deepEqual(decide('get', '/api/admin/documents'), { action: 'proxy', path: '/admin/documents' })
  assert.deepEqual(decide('POST', '/api/admin/uploads?title=a&version_label=v1'),
    { action: 'proxy', path: '/admin/uploads' })
  assert.deepEqual(decide('PATCH', '/api/admin/versions/abc123'), { action: 'proxy', path: '/admin/versions/abc123' })
  assert.deepEqual(decide('DELETE', '/api/admin/versions/abc123/corrections/cor_1'), { action: 'proxy', path: '/admin/versions/abc123/corrections/cor_1' })
  assert.deepEqual(decide('POST', '/api/admin/versions/abc_1-2/publish'),
    { action: 'proxy', path: '/admin/versions/abc_1-2/publish' })
})

test('unexpected or ambiguous /api routes are not found', () => {
  for (const path of [
    '/api', '/api/', '/api/retrieval/query', '/api/docs', '/api/openapi.json', '/api/admin', '/api/admin/',
    '/api/chat/', '/api/admin//documents', '/api/admin/versions%2Fx', '/api/admin/a%5Cb', '/api/admin/a.b',
    '/api/../chat', '/api/admin/../../retrieval/query', '/apichat', '/chat', '/health', '/admin/documents',
  ]) {
    const decision = decide('POST', path)
    // Dot segments are resolved by the URL parser: /api/../chat is /chat, outside /api.
    assert.equal(decision.action, 'not_found', path)
  }
})

test('wrong methods get 405 with Allow', () => {
  assert.deepEqual(decide('GET', '/api/chat'), { action: 'method_not_allowed', allow: ['POST'] })
  assert.equal(decide('PUT', '/api/admin/versions/x').action, 'method_not_allowed')
  assert.equal(decide('OPTIONS', '/api/health').action, 'method_not_allowed')
})

test('upstream request keeps method, query, headers and body', async () => {
  const original = new Request(`${ORIGIN}/api/admin/uploads?title=T&version_label=v1`, {
    method: 'POST',
    headers: {
      'CF-Connecting-IP': '203.0.113.7',
      Authorization: 'Bearer secret',
      'Content-Type': 'application/pdf',
    },
    body: '%PDF-1.7',
  })
  const upstream = buildUpstreamRequest(original, '/admin/uploads')
  const url = new URL(upstream.url)
  assert.equal(url.pathname, '/admin/uploads')
  assert.equal(url.search, '?title=T&version_label=v1')
  assert.equal(upstream.method, 'POST')
  assert.equal(upstream.headers.get('cf-connecting-ip'), '203.0.113.7')
  assert.equal(upstream.headers.get('authorization'), 'Bearer secret')
  assert.equal(upstream.headers.get('content-type'), 'application/pdf')
  assert.equal(await upstream.text(), '%PDF-1.7')
})

test('fetch forwards through the API binding and adds security headers', async () => {
  const seen = []
  const env = {
    API: {
      async fetch(request) {
        seen.push(request)
        return new Response('{"status":"ok"}', { status: 200, headers: { 'Content-Type': 'application/json' } })
      },
    },
  }
  const response = await worker.fetch(new Request(`${ORIGIN}/api/health`, {
    headers: { 'CF-Connecting-IP': '198.51.100.1' },
  }), env)
  assert.equal(response.status, 200)
  assert.equal(await response.text(), '{"status":"ok"}')
  assert.equal(response.headers.get('content-type'), 'application/json')
  for (const [name, value] of Object.entries(API_SECURITY_HEADERS)) assert.equal(response.headers.get(name), value)
  assert.equal(seen.length, 1)
  assert.equal(new URL(seen[0].url).pathname, '/health')
  assert.equal(seen[0].headers.get('cf-connecting-ip'), '198.51.100.1')
})

test('CF-Connecting-IP reaches the API intact and 429 + Retry-After pass through', async () => {
  const body = '{"error":{"code":"rate_limited","message":"Espera."}}'
  let forwarded
  const env = {
    API: {
      async fetch(request) {
        forwarded = request
        return new Response(body, { status: 429, headers: { 'Retry-After': '60', 'Content-Type': 'application/json' } })
      },
    },
  }
  const response = await worker.fetch(new Request(`${ORIGIN}/api/chat`, {
    method: 'POST',
    headers: { 'CF-Connecting-IP': '2001:db8::1', 'Content-Type': 'application/json', 'Content-Length': '2' },
    body: '{}',
  }), env)
  assert.equal(forwarded.headers.get('cf-connecting-ip'), '2001:db8::1')
  assert.equal(await forwarded.text(), '{}')
  assert.equal(response.status, 429)
  assert.equal(response.headers.get('retry-after'), '60')
  assert.equal(await response.text(), body)
})

test('fetch never calls the API for blocked routes and hides upstream failures', async () => {
  let calls = 0
  const env = { API: { async fetch() { calls += 1; throw new Error('internal detail') } } }
  const notFound = await worker.fetch(new Request(`${ORIGIN}/api/retrieval/query`, { method: 'POST' }), env)
  assert.equal(notFound.status, 404)
  assert.equal(notFound.headers.get('x-content-type-options'), 'nosniff')
  const notAllowed = await worker.fetch(new Request(`${ORIGIN}/api/chat`), env)
  assert.equal(notAllowed.status, 405)
  assert.equal(notAllowed.headers.get('allow'), 'POST')
  const outsideApi = await worker.fetch(new Request(`${ORIGIN}/missing`), env)
  assert.equal(outsideApi.status, 404)
  assert.equal(calls, 0)
  const failed = await worker.fetch(new Request(`${ORIGIN}/api/chat`, { method: 'POST', body: '{}' }), env)
  assert.equal(calls, 1)
  assert.equal(failed.status, 502)
  assert.equal(await failed.text(), '')
  const unbound = await worker.fetch(new Request(`${ORIGIN}/api/health`), {})
  assert.equal(unbound.status, 502)
})

test('_headers declares the security headers for assets and admin', async () => {
  const text = await readFile(join(webRoot, 'public/_headers'), 'utf8')
  const blocks = new Map()
  let current = null
  for (const line of text.split('\n')) {
    if (!line.trim() || line.startsWith('#')) continue
    if (!/^\s/.test(line)) { current = line.trim(); blocks.set(current, new Map()); continue }
    const index = line.indexOf(':')
    blocks.get(current).set(line.slice(0, index).trim().toLowerCase(), line.slice(index + 1).trim())
    assert.ok(line.length <= 2000, 'Cloudflare limits each _headers line to 2000 characters')
  }
  const all = blocks.get('/*')
  assert.ok(all, 'global /* rule')
  const csp = all.get('content-security-policy')
  for (const directive of [
    "default-src 'self'", "script-src 'self'", "object-src 'none'", "base-uri 'self'",
    "form-action 'self'", "frame-ancestors 'none'",
  ]) assert.ok(csp.includes(directive), directive)
  assert.ok(!/iconify/.test(csp), 'icons are bundled: no Iconify origin')
  assert.ok(csp.includes("connect-src 'self';"), "connect-src 'self' only")
  assert.ok(!/script-src[^;]*'unsafe-(inline|eval)'/.test(csp), 'no unsafe script sources')
  assert.equal(all.get('x-content-type-options'), 'nosniff')
  assert.equal(all.get('referrer-policy'), 'strict-origin-when-cross-origin')
  assert.match(all.get('permissions-policy'), /camera=\(\).*geolocation=\(\).*microphone=\(\)/)
  for (const path of ['/admin', '/admin/*']) {
    assert.match(blocks.get(path)?.get('x-robots-tag') ?? '', /noindex/, path)
    assert.equal(blocks.get(path)?.get('cache-control'), 'no-store', path)
  }
})

test('wrangler config serves dist/ and runs the Worker first only for /api/*', async () => {
  const raw = await readFile(join(webRoot, 'wrangler.jsonc'), 'utf8')
  const config = JSON.parse(raw.replace(/^\s*\/\/.*$/gm, ''))
  assert.equal(config.name, 'unitropico-web')
  assert.equal(config.main, 'worker/index.js')
  assert.equal(config.assets.directory, './dist')
  assert.deepEqual(config.assets.run_worker_first, ['/api/*'])
  assert.deepEqual(config.services.map(s => s.binding), ['API'])
  assert.deepEqual(config.r2_buckets, [{ binding: 'DOCUMENTS', bucket_name: 'unitropico-documents' }])
  assert.equal(config.observability.enabled, true)
  assert.deepEqual(config.routes, [{ pattern: 'unitropico.michaellan.dev', custom_domain: true }])
  assert.equal(config.workers_dev, true)
})

test('new routes: faq, feedback and sources with method allow-lists', () => {
  assert.deepEqual(decide('GET', '/api/faq'), { action: 'faq', path: '/faq' })
  assert.deepEqual(decide('HEAD', '/api/faq?x=1'), { action: 'faq', path: '/faq' })
  assert.deepEqual(decide('POST', '/api/feedback'), { action: 'proxy', path: '/feedback' })
  assert.deepEqual(decide('GET', '/api/sources/ver_1-A'), { action: 'source', versionId: 'ver_1-A' })
  assert.deepEqual(decide('HEAD', '/api/sources/abc'), { action: 'source', versionId: 'abc' })
  assert.deepEqual(decide('POST', '/api/faq'), { action: 'method_not_allowed', allow: ['GET', 'HEAD'] })
  assert.deepEqual(decide('GET', '/api/feedback'), { action: 'method_not_allowed', allow: ['POST'] })
  assert.equal(decide('DELETE', '/api/sources/abc').action, 'method_not_allowed')
  for (const path of ['/api/sources', '/api/sources/', '/api/sources/a/b', '/api/sources/a.pdf', '/api/sources/%2e%2e',
    '/api/sources/..%2Fx', `/api/sources/${'a'.repeat(65)}`, '/api/sources/a%5Cb', '/api/faq/', '/api/feedback/x',
    '/api/public/sources/abc']) {
    assert.equal(decide('GET', path).action, 'not_found', path)
  }
})

function fakeCache() {
  const store = new Map()
  const puts = []
  return {
    store, puts,
    async match(request) { const hit = store.get(request.url); return hit ? hit.clone() : undefined },
    async put(request, response) { puts.push(request.url); store.set(request.url, response) },
  }
}

const faqBody = '{"source":"usage"}'

test('/api/faq: edge cache miss → upstream + put on 200, hit → no upstream; Cache-Control override', async (t) => {
  const cache = fakeCache()
  globalThis.caches = { default: cache }
  t.after(() => { delete globalThis.caches })
  const seen = []
  const env = { API: { async fetch(request) {
    seen.push(request)
    return new Response(faqBody, { status: 200, headers: { 'Content-Type': 'application/json',
      'Cache-Control': 'public, max-age=300, stale-while-revalidate=86400', ETag: '"abc"' } })
  } } }
  const waits = []
  const ctx = { waitUntil: promise => waits.push(promise) }
  const first = await worker.fetch(new Request(`${ORIGIN}/api/faq?utm=x`), env, ctx)
  await Promise.all(waits)
  assert.equal(first.status, 200)
  assert.equal(await first.text(), faqBody)
  assert.equal(first.headers.get('cache-control'), FAQ_CACHE_CONTROL)
  assert.equal(first.headers.get('etag'), '"abc"')
  assert.equal(first.headers.get('x-content-type-options'), 'nosniff')
  assert.equal(first.headers.get('strict-transport-security'), 'max-age=31536000')
  assert.equal(new URL(seen[0].url).pathname, '/faq')
  assert.equal(new URL(seen[0].url).search, '', 'clave canónica sin query')
  assert.deepEqual(cache.puts, [`${ORIGIN}/api/faq`])
  assert.equal(cache.store.get(`${ORIGIN}/api/faq`).headers.get('cache-control'), FAQ_CACHE_CONTROL)

  const second = await worker.fetch(new Request(`${ORIGIN}/api/faq`), env, ctx)
  assert.equal(await second.text(), faqBody)
  assert.equal(second.headers.get('cache-control'), FAQ_CACHE_CONTROL)
  assert.equal(seen.length, 1, 'served from the edge cache')

  const head = await worker.fetch(new Request(`${ORIGIN}/api/faq`, { method: 'HEAD' }), env, ctx)
  assert.equal(head.status, 200)
  assert.equal(await head.text(), '')

  const notModified = await worker.fetch(new Request(`${ORIGIN}/api/faq`, { headers: { 'If-None-Match': '"abc"' } }), env, ctx)
  assert.equal(notModified.status, 304)
  assert.equal(notModified.headers.get('etag'), '"abc"')
  assert.equal(notModified.headers.get('cache-control'), FAQ_CACHE_CONTROL)
  assert.equal(await notModified.text(), '')
  const stale = await worker.fetch(new Request(`${ORIGIN}/api/faq`, { headers: { 'If-None-Match': '"zzz"' } }), env, ctx)
  assert.equal(stale.status, 200)
  assert.equal(seen.length, 1)
})

test('/api/faq: non-200 is passed through and never cached; works without Cache API', async (t) => {
  const cache = fakeCache()
  globalThis.caches = { default: cache }
  t.after(() => { delete globalThis.caches })
  const env = { API: { async fetch() { return new Response('{"error":{"code":"storage_unavailable"}}', { status: 503 }) } } }
  const response = await worker.fetch(new Request(`${ORIGIN}/api/faq`), env, { waitUntil() {} })
  assert.equal(response.status, 503)
  assert.equal(response.headers.get('cache-control'), 'no-store')
  assert.equal(cache.puts.length, 0)
  delete globalThis.caches
  const ok = await worker.fetch(new Request(`${ORIGIN}/api/faq`), { API: { async fetch() { return new Response(faqBody) } } })
  assert.equal(await ok.text(), faqBody)
})

test('/api/feedback is proxied and X-Interaction-Id / X-Chat-* headers pass through', async () => {
  let forwarded
  const env = { API: { async fetch(request) {
    forwarded = request
    if (new URL(request.url).pathname === '/feedback') return new Response(null, { status: 204 })
    return new Response('{}', { status: 200, headers: { 'X-Interaction-Id': '0123456789abcdef0123456789abcdef' } })
  } } }
  const feedback = await worker.fetch(new Request(`${ORIGIN}/api/feedback`, { method: 'POST', body: '{"rating":1}' }), env)
  assert.equal(feedback.status, 204)
  assert.equal(await forwarded.text(), '{"rating":1}')
  const chat = await worker.fetch(new Request(`${ORIGIN}/api/chat`, { method: 'POST', body: '{}', headers: {
    'X-Chat-Session': '3f2b8c1e-9a4d-4b6f-8e2a-1c3d5e7f9a0b', 'X-Chat-Source': 'faq', 'X-Chat-Log': 'off' } }), env)
  assert.equal(chat.headers.get('x-interaction-id'), '0123456789abcdef0123456789abcdef')
  assert.equal(chat.headers.get('cache-control'), 'no-store')
  assert.equal(forwarded.headers.get('x-chat-session'), '3f2b8c1e-9a4d-4b6f-8e2a-1c3d5e7f9a0b')
  assert.equal(forwarded.headers.get('x-chat-source'), 'faq')
  assert.equal(forwarded.headers.get('x-chat-log'), 'off')
})

const SHA = 'a'.repeat(64)
const meta = { version_id: 'ver_1', r2_key: 'documents/d1/ver_1/source.pdf', filename: 'Convocatoria alimentación 2026-1.pdf', bytes: 8, sha256: SHA, title: 'Convocatoria' }

function sourceEnv({ status = 200, body = meta, object = 'pdf', throws = false } = {}) {
  const lookups = []
  const gets = []
  const heads = []
  return {
    lookups, gets, heads,
    API: { async fetch(request) {
      lookups.push(request)
      if (throws) throw new Error('binding down')
      return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
    } },
    DOCUMENTS: { async get(key, options) {
      gets.push({ key, options })
      if (object === null) return null
      const { range } = options ?? {}
      const bytes = '%PDF-1.7'
      if (range) return { size: 8, httpEtag: '"r2"', range, body: new Response(bytes.slice(range.offset, range.offset + range.length)).body }
      return { size: 8, httpEtag: '"r2"', body: new Response(bytes).body }
    }, async head(key) {
      heads.push(key)
      return object === null ? null : { size: 8, httpEtag: '"r2"' }
    } },
  }
}

test('/api/sources: published version streams the PDF from R2 with PDF headers', async () => {
  const env = sourceEnv()
  const response = await worker.fetch(new Request(`${ORIGIN}/api/sources/ver_1`), env)
  assert.equal(response.status, 200)
  assert.equal(await response.text(), '%PDF-1.7')
  assert.equal(new URL(env.lookups[0].url).pathname, '/public/sources/ver_1')
  assert.equal(env.gets[0].key, meta.r2_key)
  assert.equal(response.headers.get('content-type'), 'application/pdf')
  assert.match(response.headers.get('content-disposition'), /^inline; filename="Convocatoria alimentacion 2026-1\.pdf"; filename\*=UTF-8''/)
  assert.equal(response.headers.get('cache-control'), 'private, max-age=3600')
  assert.equal(SOURCE_CACHE_CONTROL, 'private, max-age=3600')
  assert.equal(response.headers.get('content-security-policy'), SOURCE_CSP)
  assert.equal(response.headers.get('etag'), `"${SHA}"`)
  assert.equal(response.headers.get('content-length'), '8')
  assert.equal(response.headers.get('accept-ranges'), 'bytes')
  assert.equal(response.headers.get('x-content-type-options'), 'nosniff')
  assert.equal(response.headers.get('strict-transport-security'), 'max-age=31536000')
  const headEnv = sourceEnv()
  const head = await worker.fetch(new Request(`${ORIGIN}/api/sources/ver_1`, { method: 'HEAD' }), headEnv)
  assert.equal(head.status, 200)
  assert.equal(await head.text(), '')
  assert.equal(head.headers.get('content-length'), '8')
  assert.equal(headEnv.gets.length, 0, 'HEAD no lee el cuerpo')
  assert.deepEqual(headEnv.heads, [meta.r2_key])
})

test('/api/sources: Range → 206, If-None-Match → 304 sin tocar R2, If-Match → 412, 416', async () => {
  const partial = await worker.fetch(new Request(`${ORIGIN}/api/sources/ver_1`, { headers: { Range: 'bytes=0-3' } }), sourceEnv())
  assert.equal(partial.status, 206)
  assert.equal(partial.headers.get('content-range'), 'bytes 0-3/8')
  assert.equal(partial.headers.get('content-length'), '4')
  assert.equal(await partial.text(), '%PDF')
  const suffix = await worker.fetch(new Request(`${ORIGIN}/api/sources/ver_1`, { headers: { Range: 'bytes=-3' } }), sourceEnv())
  assert.equal(suffix.headers.get('content-range'), 'bytes 5-7/8')
  assert.equal(await suffix.text(), '1.7')
  const env304 = sourceEnv()
  const cached = await worker.fetch(new Request(`${ORIGIN}/api/sources/ver_1`, { headers: { 'If-None-Match': `W/"${SHA}", "x"` } }), env304)
  assert.equal(cached.status, 304)
  assert.equal(cached.headers.get('etag'), `"${SHA}"`)
  assert.equal(env304.gets.length + env304.heads.length, 0)
  const other = await worker.fetch(new Request(`${ORIGIN}/api/sources/ver_1`, { headers: { 'If-None-Match': '"r2"' } }), sourceEnv())
  assert.equal(other.status, 200)
  const failed = await worker.fetch(new Request(`${ORIGIN}/api/sources/ver_1`, { headers: { 'If-Match': '"nope"' } }), sourceEnv())
  assert.equal(failed.status, 412)
  const okMatch = await worker.fetch(new Request(`${ORIGIN}/api/sources/ver_1`, { headers: { 'If-Match': `"${SHA}"` } }), sourceEnv())
  assert.equal(okMatch.status, 200)
  const unsat = await worker.fetch(new Request(`${ORIGIN}/api/sources/ver_1`, { headers: { Range: 'bytes=20-30' } }), sourceEnv())
  assert.equal(unsat.status, 416)
  assert.equal(unsat.headers.get('content-range'), 'bytes */8')
  const ignored = await worker.fetch(new Request(`${ORIGIN}/api/sources/ver_1`, { headers: { Range: 'bytes=0-3', 'If-Range': '"other"' } }), sourceEnv())
  assert.equal(ignored.status, 200)
})

test('range and etag helpers', () => {
  assert.deepEqual(parseRangeHeader('bytes=2-', 10), { start: 2, end: 9 })
  assert.deepEqual(parseRangeHeader('bytes=2-100', 10), { start: 2, end: 9 })
  assert.deepEqual(parseRangeHeader('bytes=-4', 10), { start: 6, end: 9 })
  assert.deepEqual(parseRangeHeader('bytes=-40', 10), { start: 0, end: 9 })
  assert.equal(parseRangeHeader('bytes=10-', 10), 'unsatisfiable')
  assert.equal(parseRangeHeader('bytes=5-2', 10), 'unsatisfiable')
  assert.equal(parseRangeHeader('bytes=0-1,3-4', 10), null)
  assert.equal(parseRangeHeader('items=0-1', 10), null)
  assert.equal(parseRangeHeader(null, 10), null)
  assert.equal(etagMatches('*', '"a"'), true)
  assert.equal(etagMatches('W/"a", "b"', '"a"'), true)
  assert.equal(etagMatches('"b"', '"a"'), false)
  assert.equal(etagMatches(null, '"a"'), false)
})

test('/api/sources: API 404 → 404, missing object → 404, API failure → 502', async () => {
  assert.equal((await worker.fetch(new Request(`${ORIGIN}/api/sources/nope`), sourceEnv({ status: 404, body: { error: {} } }))).status, 404)
  const missing = sourceEnv({ object: null })
  const notFound = await worker.fetch(new Request(`${ORIGIN}/api/sources/ver_1`), missing)
  assert.equal(notFound.status, 404)
  assert.equal(notFound.headers.get('cache-control'), 'no-store')
  for (const env of [sourceEnv({ throws: true }), sourceEnv({ status: 500 }), sourceEnv({ body: { r2_key: '' } })]) {
    const failed = await worker.fetch(new Request(`${ORIGIN}/api/sources/ver_1`), env)
    assert.equal(failed.status, 502)
    assert.equal(await failed.text(), '')
  }
  const noBucket = sourceEnv()
  delete noBucket.DOCUMENTS
  assert.equal((await worker.fetch(new Request(`${ORIGIN}/api/sources/ver_1`), noBucket)).status, 502)
  const traversal = sourceEnv()
  assert.equal((await worker.fetch(new Request(`${ORIGIN}/api/sources/..%2Fsecret`), traversal)).status, 404)
  assert.equal(traversal.lookups.length, 0)
})

test('source helpers: metadata validation and safe Content-Disposition', () => {
  assert.deepEqual(parseSourceMeta(meta), { r2_key: meta.r2_key, filename: meta.filename, sha256: SHA })
  assert.deepEqual(parseSourceMeta({ r2_key: 'k', sha256: 'zz' }), { r2_key: 'k', filename: 'documento.pdf', sha256: null })
  for (const bad of [null, 'x', {}, { r2_key: 3 }]) assert.equal(parseSourceMeta(bad), null)
  assert.equal(contentDisposition('a"b;\\c.pdf'), `inline; filename="abc.pdf"; filename*=UTF-8''a%22b%3B%5Cc.pdf`)
  assert.match(contentDisposition('ñññ'), /^inline; filename="nnn"/)
  assert.match(contentDisposition("a'(b)*.pdf"), /filename\*=UTF-8''a%27%28b%29%2A\.pdf$/)
})

test('robots.txt and sitemap.xml exist with the expected rules', async () => {
  const robots = await readFile(join(webRoot, 'public/robots.txt'), 'utf8')
  assert.match(robots, /^User-agent: \*$/m)
  assert.match(robots, /^Disallow: \/admin\/$/m)
  assert.match(robots, /^Disallow: \/api\/$/m)
  assert.match(robots, /^Sitemap: https:\/\/unitropico\.michaellan\.dev\/sitemap\.xml$/m)
  const sitemap = await readFile(join(webRoot, 'public/sitemap.xml'), 'utf8')
  assert.match(sitemap, /<loc>https:\/\/unitropico\.michaellan\.dev\/<\/loc>/)
  assert.equal((sitemap.match(/<loc>/g) ?? []).length, 1)
})
