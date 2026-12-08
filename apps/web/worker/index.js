// Worker de la web (unitropico-web). Los Static Assets (dist/) sirven `/` y
// `/admin/` sin pasar por aquí; este script solo corre para `/api/*`
// (`run_worker_first`) y para rutas sin asset. Reenvía a la API por el service
// binding `API` las rutas que la UI usa y responde 404/405 a todo lo demás.
// Dos rutas tienen tratamiento propio: `/api/faq` (caché de borde de 5 min) y
// `/api/sources/{version_id}` (PDF de una versión publicada leído de R2).
// JavaScript plano sin dependencias: wrangler lo empaqueta tal cual y node:test
// lo importa sin runtime de Cloudflare.

/**
 * @typedef {{ fetch(request: Request): Promise<Response> }} Fetcher
 * @typedef {{ offset?: number, length?: number, suffix?: number }} R2Range
 * @typedef {{ size: number, httpEtag: string, range?: R2Range, body?: ReadableStream | null }} R2ObjectLike
 * @typedef {{ get(key: string, options?: { range?: R2Range }): Promise<R2ObjectLike | null>, head(key: string): Promise<R2ObjectLike | null> }} R2BucketLike
 * @typedef {{ API?: Fetcher, DOCUMENTS?: R2BucketLike }} Env
 * @typedef {{ waitUntil(promise: Promise<unknown>): void }} ExecutionContextLike
 * @typedef {{ match(request: Request): Promise<Response | undefined>, put(request: Request, response: Response): Promise<void> }} EdgeCache
 * @typedef {{ action: 'proxy', path: string }
 *   | { action: 'faq', path: string }
 *   | { action: 'source', versionId: string }
 *   | { action: 'method_not_allowed', allow: readonly string[] }
 *   | { action: 'not_found' }} RouteDecision
 */

const ADMIN_PATH = /^\/api\/admin(\/[A-Za-z0-9_-]+)+$/
const SOURCE_PATH = /^\/api\/sources\/([A-Za-z0-9_-]{1,64})$/

/**
 * Rutas expuestas: [patrón exacto o RegExp, métodos permitidos].
 * `/retrieval/query` no se expone: es diagnóstico interno y la UI no lo usa.
 * @type {ReadonlyArray<readonly [string | RegExp, readonly string[]]>}
 */
const ROUTES = [
  ['/api/chat', ['POST']],
  ['/api/health', ['GET', 'HEAD']],
  ['/api/faq', ['GET', 'HEAD']],
  ['/api/feedback', ['POST']],
  [SOURCE_PATH, ['GET', 'HEAD']],
  [ADMIN_PATH, ['GET', 'POST', 'PATCH', 'DELETE']],
]

/** Caché de borde de `/api/faq` (por colo): los cambios del admin tardan ≤ 5 min. */
export const FAQ_CACHE_CONTROL = 'public, max-age=300'
/** El PDF es de una versión publicada, pero una retirada debe surtir efecto pronto: caché privada de 1 h. */
export const SOURCE_CACHE_CONTROL = 'private, max-age=3600'
/**
 * CSP del PDF: el visor integrado del navegador no necesita nada del origen.
 * Verificar en Chrome, Firefox y Safari tras desplegar (spec §4.1).
 */
export const SOURCE_CSP = "default-src 'none'; object-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"

/**
 * Cabeceras añadidas a toda respuesta generada o reenviada por el Worker
 * (`_headers` no se aplica a respuestas del Worker).
 * @type {Readonly<Record<string, string>>}
 */
export const API_SECURITY_HEADERS = {
  'Cache-Control': 'no-store',
  'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'Strict-Transport-Security': 'max-age=31536000',
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'X-Robots-Tag': 'noindex, nofollow',
}

/**
 * Decide qué hacer con una petición. Pura: solo mira método y URL.
 * Rechaza rutas ambiguas (`//`, barras codificadas, barra final) para no
 * depender de cómo normalice la API.
 * @param {string} method
 * @param {URL} url
 * @returns {RouteDecision}
 */
export function decideRoute(method, url) {
  const pathname = url.pathname
  if (/\/\/|%2f|%5c|\\/i.test(pathname)) return { action: 'not_found' }
  for (const [pattern, methods] of ROUTES) {
    const matches = typeof pattern === 'string' ? pathname === pattern : pattern.test(pathname)
    if (!matches) continue
    if (!methods.includes(method.toUpperCase())) return { action: 'method_not_allowed', allow: methods }
    const path = pathname.slice('/api'.length)
    if (pattern === '/api/faq') return { action: 'faq', path }
    const source = SOURCE_PATH.exec(pathname)
    if (source?.[1]) return { action: 'source', versionId: source[1] }
    return { action: 'proxy', path }
  }
  return { action: 'not_found' }
}

/**
 * Construye la petición para la API: misma URL sin el prefijo `/api` (query
 * incluida), y mismo método, cabeceras (p. ej. `Authorization`,
 * `CF-Connecting-IP`, `X-Chat-Session`, `X-Chat-Source`, `X-Chat-Log`) y cuerpo.
 * @param {Request} request
 * @param {string} path ruta ya sin `/api`
 * @returns {Request}
 */
export function buildUpstreamRequest(request, path) {
  const url = new URL(request.url)
  url.pathname = path
  return new Request(url, request)
}

/**
 * Copia la respuesta con las cabeceras de seguridad de la API. `overrides`
 * sustituye valores concretos (p. ej. `Cache-Control` de `/api/faq` o la CSP del PDF).
 * Las cabeceras de la respuesta original que no son de seguridad se conservan
 * (p. ej. `X-Interaction-Id`, `Retry-After`, `ETag`).
 * @param {Response} response
 * @param {Record<string, string>} [overrides]
 * @returns {Response}
 */
export function withSecurityHeaders(response, overrides = {}) {
  const secured = new Response(response.body, response)
  for (const [name, value] of Object.entries({ ...API_SECURITY_HEADERS, ...overrides })) {
    secured.headers.set(name, value)
  }
  return secured
}

/**
 * @param {number} status
 * @param {Record<string, string>} [extra]
 * @returns {Response}
 */
function emptyResponse(status, extra = {}) {
  return withSecurityHeaders(new Response(null, { status, headers: extra }))
}

/** @returns {EdgeCache | null} */
function edgeCache() {
  const storage = /** @type {{ caches?: { default?: EdgeCache } }} */ (globalThis).caches
  return storage?.default ?? null
}

/**
 * `GET|HEAD /api/faq`: caché de borde por URL canónica (sin query) durante 300 s.
 * Solo se guardan respuestas 200; la cabecera `Cache-Control` sale fija.
 * @param {Request} request
 * @param {Fetcher} api
 * @param {ExecutionContextLike | undefined} ctx
 * @returns {Promise<Response>}
 */
async function serveFaq(request, api, ctx) {
  const url = new URL(request.url)
  const key = new Request(`${url.origin}/api/faq`, { method: 'GET' })
  const cache = edgeCache()
  const head = request.method.toUpperCase() === 'HEAD'
  const cached = cache ? await cache.match(key) : undefined
  if (cached) {
    const etag = cached.headers.get('ETag')
    if (etag && etagMatches(request.headers.get('If-None-Match'), etag)) {
      return withSecurityHeaders(new Response(null, { status: 304, headers: { ETag: etag } }), { 'Cache-Control': FAQ_CACHE_CONTROL })
    }
    return withoutBody(withSecurityHeaders(cached, { 'Cache-Control': FAQ_CACHE_CONTROL }), head)
  }
  const upstream = await api.fetch(buildUpstreamRequest(new Request(key, { headers: request.headers }), '/faq'))
  if (upstream.status === 200 && cache) {
    const stored = new Response(upstream.clone().body, upstream)
    stored.headers.set('Cache-Control', FAQ_CACHE_CONTROL)
    const put = cache.put(key, stored).catch(() => undefined)
    if (ctx) ctx.waitUntil(put)
    else await put
  }
  // Solo 200/304 son cacheables; cualquier error sale con `no-store`.
  const cacheable = upstream.status === 200 || upstream.status === 304
  return withoutBody(withSecurityHeaders(upstream, cacheable ? { 'Cache-Control': FAQ_CACHE_CONTROL } : {}), head)
}

/**
 * ¿Coincide algún valor de `If-None-Match` / `If-Match` con el ETag? Comparación
 * débil (ignora `W/`); `*` coincide con cualquiera.
 * @param {string | null} header
 * @param {string} etag
 * @returns {boolean}
 */
export function etagMatches(header, etag) {
  if (!header) return false
  const strip = (/** @type {string} */ value) => value.trim().replace(/^W\//, '')
  const target = strip(etag)
  return header.split(',').some(part => strip(part) === '*' || strip(part) === target)
}

/**
 * @param {Response} response
 * @param {boolean} head
 * @returns {Response}
 */
function withoutBody(response, head) {
  return head ? new Response(null, response) : response
}

/**
 * Metadatos públicos de una versión publicada (`GET /public/sources/{id}` de la API).
 * @param {unknown} value
 * @returns {{ r2_key: string, filename: string, sha256: string | null } | null}
 */
export function parseSourceMeta(value) {
  if (typeof value !== 'object' || value === null) return null
  const meta = /** @type {Record<string, unknown>} */ (value)
  if (typeof meta.r2_key !== 'string' || !meta.r2_key) return null
  const filename = typeof meta.filename === 'string' && meta.filename.trim() ? meta.filename.trim() : 'documento.pdf'
  const sha256 = typeof meta.sha256 === 'string' && /^[0-9a-f]{64}$/i.test(meta.sha256) ? meta.sha256.toLowerCase() : null
  return { r2_key: meta.r2_key, filename, sha256 }
}

/**
 * `Content-Disposition` inline con nombre ASCII seguro y `filename*` UTF-8.
 * @param {string} filename
 * @returns {string}
 */
export function contentDisposition(filename) {
  const ascii = filename.normalize('NFKD').replace(/[^\x20-\x7e]/g, '').replace(/["\\;]/g, '').trim() || 'documento.pdf'
  // RFC 5987: encodeURIComponent deja sin escapar `'()*`, que no son attr-char.
  const encoded = encodeURIComponent(filename).replace(/['()*]/g, char => `%${char.charCodeAt(0).toString(16).toUpperCase()}`)
  return `inline; filename="${ascii}"; filename*=UTF-8''${encoded}`
}

/**
 * Rango pedido (`Range: bytes=…`) resuelto contra el tamaño del objeto.
 * Una sola especificación válida → `{ start, end }` (inclusivos); sintaxis no
 * soportada o varias especificaciones → `null` (se sirve completo); fuera del
 * objeto → `'unsatisfiable'` (416).
 * @param {string | null} header
 * @param {number} size
 * @returns {{ start: number, end: number } | 'unsatisfiable' | null}
 */
export function parseRangeHeader(header, size) {
  const match = header ? /^bytes=(\d*)-(\d*)$/.exec(header.trim()) : null
  if (!match || (match[1] === '' && match[2] === '')) return null
  if (match[1] === '') {
    const suffix = Number(match[2])
    if (suffix === 0 || size === 0) return 'unsatisfiable'
    return { start: Math.max(0, size - suffix), end: size - 1 }
  }
  const start = Number(match[1])
  const end = match[2] === '' ? size - 1 : Math.min(Number(match[2]), size - 1)
  if (start >= size || (match[2] !== '' && Number(match[2]) < start)) return 'unsatisfiable'
  return { start, end }
}

/**
 * `GET|HEAD /api/sources/{version_id}`: la API confirma que la versión está
 * publicada y da su clave R2 y su sha256; el PDF se transmite desde `DOCUMENTS`.
 * Las precondiciones (`If-None-Match` → 304, `If-Match` → 412) se evalúan aquí
 * contra el ETag `"sha256"`; `HEAD` usa `head()` de R2 (sin leer el cuerpo);
 * `Range` se resuelve con el tamaño real (`416` si no es satisfacible).
 * @param {Request} request
 * @param {Env} env
 * @param {string} versionId
 * @returns {Promise<Response>}
 */
async function serveSource(request, env, versionId) {
  if (!env.API || !env.DOCUMENTS) return emptyResponse(502)
  const lookup = await env.API.fetch(new Request(`https://api.internal/public/sources/${versionId}`, {
    headers: { Accept: 'application/json' },
  }))
  if (lookup.status === 404) return emptyResponse(404)
  if (lookup.status !== 200) return emptyResponse(502)
  const meta = parseSourceMeta(await lookup.json().catch(() => null))
  if (!meta) return emptyResponse(502)
  const documents = env.DOCUMENTS
  const overrides = { 'Cache-Control': SOURCE_CACHE_CONTROL, 'Content-Security-Policy': SOURCE_CSP }
  const baseHeaders = {
    'Content-Type': 'application/pdf',
    'Content-Disposition': contentDisposition(meta.filename),
    'Accept-Ranges': 'bytes',
  }
  const sha = meta.sha256 ? `"${meta.sha256}"` : null
  const ifMatch = request.headers.get('If-Match')
  if (sha && ifMatch && !etagMatches(ifMatch, sha)) {
    return withSecurityHeaders(new Response(null, { status: 412, headers: { ETag: sha } }), overrides)
  }
  if (sha && etagMatches(request.headers.get('If-None-Match'), sha)) {
    return withSecurityHeaders(new Response(null, { status: 304, headers: { ...baseHeaders, ETag: sha } }), overrides)
  }
  const head = request.method.toUpperCase() === 'HEAD'
  const rangeHeader = head ? null : request.headers.get('Range')
  // `If-Range` con otro validador: se ignora `Range` y se sirve completo.
  const ifRange = request.headers.get('If-Range')
  const wantsRange = rangeHeader !== null && (!ifRange || (sha !== null && ifRange.trim() === sha))
  const info = await documents.head(meta.r2_key)
  if (!info) return emptyResponse(404)
  const headers = { ...baseHeaders, ETag: sha ?? info.httpEtag }
  if (head) {
    return withSecurityHeaders(new Response(null, { status: 200, headers: { ...headers, 'Content-Length': String(info.size) } }), overrides)
  }
  const range = wantsRange ? parseRangeHeader(rangeHeader, info.size) : null
  if (range === 'unsatisfiable') {
    return withSecurityHeaders(new Response(null, { status: 416, headers: { ...headers, 'Content-Range': `bytes */${info.size}` } }), overrides)
  }
  const object = await documents.get(meta.r2_key, range ? { range: { offset: range.start, length: range.end - range.start + 1 } } : undefined)
  if (!object?.body) return emptyResponse(404)
  if (range && !(range.start === 0 && range.end === info.size - 1)) {
    return withSecurityHeaders(new Response(object.body, {
      status: 206,
      headers: {
        ...headers,
        'Content-Range': `bytes ${range.start}-${range.end}/${info.size}`,
        'Content-Length': String(range.end - range.start + 1),
      },
    }), overrides)
  }
  return withSecurityHeaders(new Response(object.body, {
    status: 200,
    headers: { ...headers, 'Content-Length': String(info.size) },
  }), overrides)
}

export default {
  /**
   * @param {Request} request
   * @param {Env} env
   * @param {ExecutionContextLike} [ctx]
   * @returns {Promise<Response>}
   */
  async fetch(request, env, ctx) {
    const decision = decideRoute(request.method, new URL(request.url))
    if (decision.action === 'not_found') return emptyResponse(404)
    if (decision.action === 'method_not_allowed') {
      return emptyResponse(405, { Allow: decision.allow.join(', ') })
    }
    if (!env.API) return emptyResponse(502)
    try {
      if (decision.action === 'source') return await serveSource(request, env, decision.versionId)
      if (decision.action === 'faq') return await serveFaq(request, env.API, ctx)
      return withSecurityHeaders(await env.API.fetch(buildUpstreamRequest(request, decision.path)))
    } catch {
      // Sin detalles internos: la UI muestra su aviso genérico con «Reintentar».
      return emptyResponse(502)
    }
  },
}
