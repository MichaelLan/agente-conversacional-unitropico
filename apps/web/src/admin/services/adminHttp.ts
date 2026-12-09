import { HttpError, requestJson, type Fetcher } from '../../services/http'
import { AdminApiError, FIXED_MESSAGES, REQUEST_TIMEOUT_MS, errorFrom, type AdminApiOptions } from './adminApi'

type Method = 'GET' | 'POST' | 'PATCH' | 'DELETE'

/** Fetcher que además lee texto (respuestas `text/plain`, p. ej. la exportación JSONL). */
export type TextFetcher = (
  input: string,
  init: RequestInit,
) => Promise<Pick<Response, 'status' | 'json' | 'text'>>

export interface AdminCallInit {
  method?: Method
  /** Cuerpo JSON (se serializa aquí). */
  json?: unknown
  ok?: readonly number[]
  timeoutMs?: number
}

/**
 * Llamadas autenticadas al API admin con el mismo saneado de errores que
 * `adminApi.ts`. `json` valida y normaliza la respuesta con `parse` (null =
 * contrato inválido); `empty` espera 204 sin cuerpo.
 */
export function createAdminCaller({ getToken, fetcher, signal }: AdminApiOptions) {
  function bearer(): string {
    const token = getToken()
    if (token === null || token === '') {
      throw new AdminApiError('unauthorized', 'Ingresa el token de administración.', 401)
    }
    return `Bearer ${token}`
  }

  async function json<T>(path: string, init: AdminCallInit, parse: (value: unknown) => T | null): Promise<T> {
    const headers: Record<string, string> = { Authorization: bearer() }
    if (init.json !== undefined) headers['Content-Type'] = 'application/json'
    let response
    try {
      response = await requestJson(path, {
        method: init.method ?? 'GET',
        headers,
        body: init.json === undefined ? undefined : JSON.stringify(init.json),
        timeoutMs: init.timeoutMs ?? REQUEST_TIMEOUT_MS,
        fetcher,
        signal,
      })
    } catch (error) {
      throw transportError(error)
    }
    if (!(init.ok ?? [200]).includes(response.status)) throw errorFrom(response.status, response.body)
    const parsed = parse(response.body)
    if (parsed === null) throw new AdminApiError('invalid_response', FIXED_MESSAGES.invalid_response, response.status)
    return parsed
  }

  async function empty(path: string, method: Method = 'DELETE', timeoutMs = REQUEST_TIMEOUT_MS): Promise<void> {
    const authorization = bearer()
    const timeout = AbortSignal.timeout(timeoutMs)
    const combined = signal ? AbortSignal.any([signal, timeout]) : timeout
    const send: Fetcher = fetcher ?? ((input, init) => fetch(input, init))
    let response: Awaited<ReturnType<Fetcher>>
    try {
      response = await send(path, { method, headers: { Accept: 'application/json', Authorization: authorization }, signal: combined })
    } catch {
      throw timeout.aborted
        ? new AdminApiError('timeout', FIXED_MESSAGES.timeout)
        : new AdminApiError('network', FIXED_MESSAGES.network)
    }
    if (response.status === 204) return
    let body: unknown
    try {
      body = await response.json()
    } catch {
      body = null
    }
    throw errorFrom(response.status, body)
  }

  /** GET de texto plano (200) con el mismo saneado de errores; los errores siguen siendo JSON. */
  async function text(path: string, textFetcher?: TextFetcher, timeoutMs = REQUEST_TIMEOUT_MS): Promise<string> {
    const authorization = bearer()
    const timeout = AbortSignal.timeout(timeoutMs)
    const combined = signal ? AbortSignal.any([signal, timeout]) : timeout
    const send: TextFetcher = textFetcher ?? ((input, init) => fetch(input, init))
    let response: Awaited<ReturnType<TextFetcher>>
    try {
      response = await send(path, { method: 'GET', headers: { Accept: 'text/plain, application/json', Authorization: authorization }, signal: combined })
    } catch {
      throw timeout.aborted
        ? new AdminApiError('timeout', FIXED_MESSAGES.timeout)
        : new AdminApiError('network', FIXED_MESSAGES.network)
    }
    if (response.status === 200) {
      try {
        return await response.text()
      } catch {
        throw new AdminApiError('invalid_response', FIXED_MESSAGES.invalid_response, 200)
      }
    }
    let body: unknown
    try {
      body = await response.json()
    } catch {
      body = null
    }
    throw errorFrom(response.status, body)
  }

  return { json, empty, text }
}

export type AdminCaller = ReturnType<typeof createAdminCaller>

function transportError(error: unknown): unknown {
  if (error instanceof HttpError) {
    if (error.kind === 'timeout') return new AdminApiError('timeout', FIXED_MESSAGES.timeout)
    if (error.kind === 'network') return new AdminApiError('network', FIXED_MESSAGES.network)
    return new AdminApiError('invalid_response', FIXED_MESSAGES.invalid_response)
  }
  return error
}

/* ---------- Ayudas de validación compartidas por los clientes nuevos ---------- */

export type Json = Record<string, unknown>

export const isRecord = (value: unknown): value is Json =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
export const isStr = (value: unknown): value is string => typeof value === 'string'
export const isInt = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value)
export const isNum = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)

/** Entero ≥ 0, o undefined si no lo es. */
export const count = (value: unknown): number | undefined => (isInt(value) && value >= 0 ? value : undefined)
/** Texto o null; undefined si el valor no es ninguno de los dos (o falta). */
export const optStr = (value: unknown): string | null | undefined =>
  value === null || value === undefined ? null : isStr(value) ? value : undefined
export const optNum = (value: unknown): number | null | undefined =>
  value === null || value === undefined ? null : isNum(value) ? value : undefined
/** Acepta boolean o 0/1 (filas de D1). */
export const flag = (value: unknown): boolean | undefined =>
  typeof value === 'boolean' ? value : value === 0 || value === 1 ? value === 1 : undefined

/** Lista de textos: array o texto JSON con un array (columna D1 sin decodificar). */
export function strList(value: unknown): string[] | undefined {
  let list = value
  if (value === null || value === undefined) return []
  if (isStr(value)) {
    try {
      list = JSON.parse(value) as unknown
    } catch {
      return undefined
    }
  }
  return Array.isArray(list) && list.every(isStr) ? [...list] : undefined
}

/** Aplica `parse` a cada elemento; null si alguno es inválido. */
export function parseList<T>(value: unknown, parse: (item: unknown) => T | null): T[] | null {
  if (!Array.isArray(value)) return null
  const out: T[] = []
  for (const item of value) {
    const parsed = parse(item)
    if (parsed === null) return null
    out.push(parsed)
  }
  return out
}

export const hasUndefined = (record: Record<string, unknown>): boolean =>
  Object.values(record).some(value => value === undefined)
