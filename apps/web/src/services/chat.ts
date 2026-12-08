import {
  ABSTAIN_REASONS,
  type AbstainReason,
  type ChatRequest,
  type ChatResult,
  type ChatSource,
  type Citation,
} from '../types/chat'
import {
  HISTORY_CONTENT_MAX_CHARS,
  HISTORY_MAX_MESSAGES,
  countChars,
  normalizeQuestion,
} from '../lib/chat-state'
import { parseRetryAfter } from '../lib/cooldown'
import { HTTP_MESSAGES, HttpError, requestJson, type RequestOptions } from './http'

export const CHAT_ENDPOINT = '/api/chat'

type Json = Record<string, unknown>

const isRecord = (value: unknown): value is Json =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const nonblank = (value: unknown): value is string =>
  typeof value === 'string' && value.trim().length > 0

const nullableString = (value: unknown): value is string | null =>
  value === null || typeof value === 'string'

const page = (value: unknown): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= 1

/** Exactamente estas claves: el backend prohíbe campos extra y aquí también. */
function hasExactKeys(value: Json, keys: readonly string[]): boolean {
  const own = Object.keys(value)
  return own.length === keys.length && keys.every(key => Object.hasOwn(value, key))
}

const CITATION_KEYS = [
  'chunk_id', 'document_id', 'document_title', 'version_id', 'version_label',
  'section', 'page_start', 'page_end', 'quote',
] as const

function isCitation(value: unknown): value is Citation {
  return isRecord(value)
    && hasExactKeys(value, CITATION_KEYS)
    && nonblank(value.chunk_id) && nonblank(value.document_id)
    && nonblank(value.document_title) && nonblank(value.version_id)
    && nonblank(value.quote)
    && nullableString(value.version_label) && nullableString(value.section)
    && page(value.page_start) && page(value.page_end)
    && value.page_end >= value.page_start
}

const isReason = (value: unknown): value is AbstainReason =>
  typeof value === 'string' && (ABSTAIN_REASONS as readonly string[]).includes(value)

const RESULT_KEYS = ['status', 'answer', 'reason', 'citations', 'referral'] as const
const RESULT_KEYS_WITHOUT_REASON = ['status', 'answer', 'citations', 'referral'] as const

/**
 * Motivo de abstención tolerante: un motivo conocido se conserva; uno ausente,
 * nulo o desconocido (texto) se normaliza a `null` y la UI usa el texto genérico.
 */
const abstainReason = (value: unknown): AbstainReason | null | undefined =>
  isReason(value) ? value : value === undefined || value === null || typeof value === 'string' ? null : undefined

/**
 * Valida estrictamente el cuerpo según el status HTTP (contrato v1).
 * Devuelve `null` si cualquier invariante no se cumple.
 */
export function parseChatResponse(status: number, body: unknown): ChatResult | null {
  if (!isRecord(body)) return null
  if (status === 502 || status === 503) {
    return hasExactKeys(body, ['status', 'referral'])
      && body.status === 'unavailable' && nonblank(body.referral)
      ? { status: 'unavailable', referral: body.referral }
      : null
  }
  const keysOk = hasExactKeys(body, RESULT_KEYS)
    || (body.status === 'abstained' && hasExactKeys(body, RESULT_KEYS_WITHOUT_REASON))
  if (status !== 200 || !keysOk || !Array.isArray(body.citations)) {
    return null
  }
  const { answer, reason, citations, referral } = body
  if (body.status === 'answered') {
    return nonblank(answer) && reason === null && nullableString(referral)
      && citations.length > 0 && citations.every(isCitation)
      ? { status: 'answered', answer, reason: null, citations, referral }
      : null
  }
  if (body.status === 'abstained') {
    const normalized = abstainReason(reason)
    return answer === null && citations.length === 0 && normalized !== undefined && nonblank(referral)
      ? { status: 'abstained', answer: null, reason: normalized, citations: [], referral }
      : null
  }
  return null
}

/** Longitud máxima del mensaje del servidor que se muestra en un 429. */
export const RATE_LIMIT_MESSAGE_MAX_CHARS = 300

/**
 * 429 de la API (`{"error":{"code":"rate_limited","message":...}}`): usa el
 * mensaje del servidor si es texto razonable; si no, el texto fijo.
 */
export function rateLimitMessage(body: unknown): string {
  const error = isRecord(body) ? body.error : undefined
  const message = isRecord(error) && error.code === 'rate_limited' ? error.message : undefined
  return nonblank(message) && countChars(message.trim()) <= RATE_LIMIT_MESSAGE_MAX_CHARS
    ? message.trim()
    : HTTP_MESSAGES.rate_limited
}

function isValidRequest(request: ChatRequest): boolean {
  return normalizeQuestion(request.question) === request.question
    && request.history.length <= HISTORY_MAX_MESSAGES
    && request.history.every(item =>
      (item.role === 'user' || item.role === 'assistant')
      && nonblank(item.content) && countChars(item.content) <= HISTORY_CONTENT_MAX_CHARS)
}

const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const INTERACTION_ID = /^[0-9a-f]{32}$/

/** `X-Interaction-Id` válido (32 hex en minúscula) o null. */
export function parseInteractionId(value: string | null | undefined): string | null {
  const text = typeof value === 'string' ? value.trim() : ''
  return INTERACTION_ID.test(text) ? text : null
}

export interface ChatSendOptions extends RequestOptions {
  /** UUID v4 de la pestaña (`X-Chat-Session`); otro valor no se envía. */
  session?: string | null | undefined
  /** Origen de la pregunta (`X-Chat-Source`); por defecto no se envía (la API asume `typed`). */
  source?: ChatSource | undefined
  /** Exclusión del registro de preguntas (`X-Chat-Log: off`). */
  logOff?: boolean | undefined
}

export interface ChatReply {
  result: ChatResult
  interactionId: string | null
}

/** Cabeceras de metadatos del contrato v1.1 (el cuerpo v1 no cambia). */
export function chatHeaders({ session, source, logOff }: ChatSendOptions): Record<string, string> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (typeof session === 'string' && UUID_V4.test(session)) headers['X-Chat-Session'] = session
  if (source) headers['X-Chat-Source'] = source
  if (logOff) headers['X-Chat-Log'] = 'off'
  return headers
}

/**
 * POST /api/chat. Resuelve con `answered`, `abstained` o `unavailable` y el
 * `X-Interaction-Id` validado; lanza `HttpError` (mensaje saneado;
 * `rate_limited` en 429, reintentable) o `RequestAbortedError`.
 */
export async function sendChat(request: ChatRequest, options: ChatSendOptions = {}): Promise<ChatReply> {
  if (!isValidRequest(request)) throw new HttpError('invalid_request')
  const { signal, fetcher, timeoutMs } = options
  const { status, body, retryAfter, headers } = await requestJson(CHAT_ENDPOINT, {
    signal, fetcher, timeoutMs,
    method: 'POST',
    headers: chatHeaders(options),
    body: JSON.stringify(request),
  })
  if (status === 429) throw new HttpError('rate_limited', rateLimitMessage(body), parseRetryAfter(retryAfter))
  const result = parseChatResponse(status, body)
  if (result === null) throw new HttpError('invalid_response')
  return { result, interactionId: parseInteractionId(headers?.get('X-Interaction-Id')) }
}
