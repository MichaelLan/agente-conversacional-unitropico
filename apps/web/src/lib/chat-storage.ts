import {
  ABSTAIN_REASONS,
  FEEDBACK_REASONS,
  type AssistantMessage,
  type ChatMessage,
  type ChatState,
  type Citation,
  type FeedbackState,
} from '../types/chat'
import { failTurn, initialChatState } from './chat-state'

/**
 * Persistencia del chat en el navegador (ARQUITECTURA §6: «sessionStorage»).
 *
 * - Conversación: `sessionStorage` (`unitropico.chat.v1`), por pestaña; se borra
 *   al cerrarla. Últimos 40 mensajes; nunca se guarda una consulta en curso.
 * - Id de sesión: UUID v4 por pestaña (`unitropico.session.v1`, `sessionStorage`),
 *   enviado como `X-Chat-Session`. Sin cookies.
 * - Preferencia «No guardar mis preguntas»: `localStorage`
 *   (`unitropico.log-off.v1`), porque es una preferencia del usuario y debe
 *   sobrevivir a nuevas pestañas.
 *
 * Este es el único módulo de `src/` que toca web storage (hay un test estático).
 */

export const CHAT_STORAGE_KEY = 'unitropico.chat.v1'
export const SESSION_STORAGE_KEY = 'unitropico.session.v1'
export const LOG_OFF_STORAGE_KEY = 'unitropico.log-off.v1'
export const STORED_MESSAGES_MAX = 40

/** Texto del aviso cuando se recarga la página con una consulta en curso. */
export const INTERRUPTED_TEXT = 'La consulta se interrumpió al recargar la página. Puedes reintentarla.'

export type StorageLike = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>

export interface ChatStorages {
  /** Por pestaña: conversación e id de sesión. */
  session: StorageLike | null
  /** Persistente: preferencia de exclusión del registro. */
  local: StorageLike | null
}

/** Acceso defensivo: Safari privado o políticas del navegador pueden lanzar. */
function probe(get: () => Storage): StorageLike | null {
  try {
    const storage = get()
    const key = '__unitropico_probe__'
    storage.setItem(key, '1')
    storage.removeItem(key)
    return storage
  } catch {
    return null
  }
}

/** Almacenamientos reales del navegador; null donde no existan (tests, SSR). */
export function browserStorages(): ChatStorages {
  if (typeof window === 'undefined') return { session: null, local: null }
  return { session: probe(() => window.sessionStorage), local: probe(() => window.localStorage) }
}

type Json = Record<string, unknown>
const isRecord = (value: unknown): value is Json =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
const isString = (value: unknown): value is string => typeof value === 'string'
const nullableString = (value: unknown): value is string | null => value === null || isString(value)
const nonblank = (value: unknown): value is string => isString(value) && value.trim().length > 0
const isPage = (value: unknown): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= 1
const isInteractionId = (value: unknown): value is string | null =>
  value === null || (isString(value) && /^[0-9a-f]{32}$/.test(value))

function isCitation(value: unknown): value is Citation {
  return isRecord(value)
    && nonblank(value.chunk_id) && nonblank(value.document_id) && nonblank(value.document_title)
    && nonblank(value.version_id) && nonblank(value.quote)
    && nullableString(value.version_label) && nullableString(value.section)
    && isPage(value.page_start) && isPage(value.page_end) && value.page_end >= value.page_start
}

function readFeedback(value: unknown): FeedbackState | undefined {
  if (!isRecord(value)) return undefined
  const rating = value.rating === 1 || value.rating === -1 ? value.rating : null
  const reason = rating === -1 && isString(value.reason)
    && (FEEDBACK_REASONS as readonly string[]).includes(value.reason)
    ? value.reason as FeedbackState['reason']
    : null
  const status = value.status === 'sent' || value.status === 'error' ? value.status : 'idle'
  // Un envío en curso al recargar no se sabe si llegó: se descarta.
  if (value.status === 'sending' || rating === null) return { rating: null, reason: null, status: 'idle' }
  return { rating, reason, status }
}

/** Valida y reconstruye un mensaje guardado; null si no cumple el esquema. */
function readMessage(value: unknown): ChatMessage | null {
  if (!isRecord(value) || !nonblank(value.id)) return null
  const id = value.id
  if (value.role === 'user') return nonblank(value.text) ? { id, role: 'user', text: value.text } : null
  if (value.role !== 'assistant') return null
  const interactionId = value.interactionId === undefined ? null : value.interactionId
  if (!isInteractionId(interactionId)) return null
  let message: AssistantMessage
  switch (value.kind) {
    case 'answer':
      if (!nonblank(value.text) || !nullableString(value.referral) || !Array.isArray(value.citations)
        || value.citations.length === 0 || !value.citations.every(isCitation)) return null
      message = {
        id, role: 'assistant', kind: 'answer', text: value.text,
        citations: value.citations, referral: value.referral, interactionId,
      }
      break
    case 'abstention': {
      const reason = isString(value.reason) && (ABSTAIN_REASONS as readonly string[]).includes(value.reason)
        ? value.reason as (typeof ABSTAIN_REASONS)[number]
        : null
      if (!isString(value.referral)) return null
      message = { id, role: 'assistant', kind: 'abstention', reason, referral: value.referral, interactionId }
      if (value.smallTalk === 'greeting' || value.smallTalk === 'thanks' || value.smallTalk === 'goodbye') {
        message.smallTalk = value.smallTalk
      }
      break
    }
    case 'unavailable':
      if (!nonblank(value.referral)) return null
      return { id, role: 'assistant', kind: 'unavailable', referral: value.referral, interactionId }
    case 'error':
      return nonblank(value.text) ? { id, role: 'assistant', kind: 'error', text: value.text } : null
    case 'cancelled':
      return { id, role: 'assistant', kind: 'cancelled' }
    default:
      return null
  }
  const feedback = readFeedback(value.feedback)
  if (feedback && interactionId !== null) message.feedback = feedback
  return message
}

/** Últimos `STORED_MESSAGES_MAX` mensajes, empezando siempre por una pregunta. */
function capMessages(messages: readonly ChatMessage[]): ChatMessage[] {
  const tail = messages.slice(-STORED_MESSAGES_MAX)
  const firstUser = tail.findIndex(message => message.role === 'user')
  return firstUser === -1 ? [] : tail.slice(firstUser)
}

/**
 * Conversación guardada, o null si no hay o está corrupta. Una consulta que
 * seguía en curso al recargar se restaura como fallo reintentable.
 */
export function loadChat(storage: StorageLike | null): ChatState | null {
  if (!storage) return null
  let raw: unknown
  try {
    const text = storage.getItem(CHAT_STORAGE_KEY)
    if (text === null) return null
    raw = JSON.parse(text)
  } catch {
    return null
  }
  if (!isRecord(raw) || raw.v !== 1 || !Array.isArray(raw.messages)) return null
  const messages: ChatMessage[] = []
  for (const item of raw.messages) {
    const message = readMessage(item)
    if (message === null) return null
    messages.push(message)
  }
  const ids = new Set(messages.map(message => message.id))
  if (ids.size !== messages.length) return null
  const capped = capMessages(messages)
  const pending = nonblank(raw.pending) ? raw.pending : null
  const failed = nonblank(raw.failed) ? raw.failed : null
  const base: ChatState = { ...initialChatState(), messages: capped }
  if (pending !== null && capped.at(-1)?.role === 'user') {
    return failTurn({ ...base, status: 'submitted', pending }, `restored-${capped.length}`, INTERRUPTED_TEXT)
  }
  const last = capped.at(-1)
  const retryable = failed !== null && last?.role === 'assistant'
    && (last.kind === 'error' || last.kind === 'unavailable' || last.kind === 'cancelled')
  return {
    ...base,
    status: retryable && last.kind !== 'cancelled' ? 'error' : 'ready',
    failed: retryable ? failed : null,
  }
}

/** Guarda la conversación (best effort: si el almacenamiento falla, se ignora). */
export function saveChat(storage: StorageLike | null, state: ChatState): void {
  if (!storage) return
  try {
    if (state.messages.length === 0) {
      storage.removeItem(CHAT_STORAGE_KEY)
      return
    }
    const snapshot = {
      v: 1,
      messages: capMessages(state.messages),
      pending: state.status === 'submitted' ? state.pending : null,
      failed: state.failed,
    }
    storage.setItem(CHAT_STORAGE_KEY, JSON.stringify(snapshot))
  } catch {
    // Cuota llena o almacenamiento bloqueado: el chat sigue en memoria.
  }
}

export function clearChat(storage: StorageLike | null): void {
  try {
    storage?.removeItem(CHAT_STORAGE_KEY)
  } catch {
    // Ignorado: no hay nada que limpiar si el almacenamiento no está disponible.
  }
}

const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

/** UUID v4 aleatorio (crypto.randomUUID; respaldo con getRandomValues). */
export function randomUuid(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = ((bytes[6] ?? 0) & 0x0f) | 0x40
  bytes[8] = ((bytes[8] ?? 0) & 0x3f) | 0x80
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

/** Id de sesión de la pestaña; se crea si falta o no es un UUID v4. */
export function getSessionId(storage: StorageLike | null, create: () => string = randomUuid): string {
  try {
    const stored = storage?.getItem(SESSION_STORAGE_KEY) ?? null
    if (stored !== null && UUID_V4.test(stored)) return stored
  } catch {
    // Se genera uno nuevo.
  }
  const id = create()
  try {
    storage?.setItem(SESSION_STORAGE_KEY, id)
  } catch {
    // Sin almacenamiento: el id vale para esta carga de la página.
  }
  return id
}

export function loadLogOff(storage: StorageLike | null): boolean {
  try {
    return storage?.getItem(LOG_OFF_STORAGE_KEY) === '1'
  } catch {
    return false
  }
}

export function saveLogOff(storage: StorageLike | null, value: boolean): void {
  try {
    if (value) storage?.setItem(LOG_OFF_STORAGE_KEY, '1')
    else storage?.removeItem(LOG_OFF_STORAGE_KEY)
  } catch {
    // Preferencia solo en memoria.
  }
}
