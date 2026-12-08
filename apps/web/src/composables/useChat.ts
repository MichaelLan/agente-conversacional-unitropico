import { computed, getCurrentScope, onScopeDispose, shallowRef } from 'vue'
import type {
  ChatRequest,
  ChatSource,
  ChatState,
  FeedbackRating,
  FeedbackReason,
  FeedbackRequest,
} from '../types/chat'
import {
  announcement,
  buildHistory,
  cancelTurn,
  failTurn,
  initialChatState,
  normalizeQuestion,
  replyLocally,
  resolveTurn,
  retryableMessageId,
  setFeedback,
  startRetry,
  startTurn,
} from '../lib/chat-state'
import {
  browserStorages,
  clearChat,
  getSessionId,
  loadChat,
  loadLogOff,
  randomUuid,
  saveChat,
  saveLogOff,
  type ChatStorages,
} from '../lib/chat-storage'
import { classifySmallTalk } from '../lib/small-talk'
import {
  COOLDOWN_DONE_ANNOUNCEMENT,
  cooldownLabel,
  secondsLeft,
  systemClock,
  type Clock,
} from '../lib/cooldown'
import { sendChat, type ChatReply } from '../services/chat'
import { sendFeedback } from '../services/feedback'
import { HTTP_MESSAGES, HttpError, isAbortError } from '../services/http'

/** Metadatos de cada envío (cabeceras `X-Chat-*`). */
export interface ChatRequestMeta {
  source: ChatSource
  session: string
  logOff: boolean
}

export type ChatRequester = (request: ChatRequest, signal: AbortSignal, meta: ChatRequestMeta) => Promise<ChatReply>
export type FeedbackSender = (request: FeedbackRequest) => Promise<void>

export interface UseChatOptions {
  request?: ChatRequester
  feedback?: FeedbackSender
  createId?: () => string
  /** Reloj inyectable para la espera tras un 429. */
  clock?: Clock
  /** Almacenamientos (por defecto los del navegador; `null` = solo memoria). */
  storages?: ChatStorages | null
}

const defaultRequester: ChatRequester = (request, signal, meta) => sendChat(request, { signal, ...meta })
const defaultFeedback: FeedbackSender = request => sendFeedback(request)

/** Ids únicos también entre recargas (la conversación restaurada conserva los suyos). */
const randomIds = (): string => `m-${randomUuid()}`

/**
 * Estado de conversación con persistencia por pestaña (ver lib/chat-storage). Una
 * única consulta en curso; `send` ignora nuevas preguntas mientras status=submitted.
 */
export function useChat(
  {
    request = defaultRequester,
    feedback = defaultFeedback,
    createId = randomIds,
    clock = systemClock,
    storages = browserStorages(),
  }: UseChatOptions = {},
) {
  const tabStorage = storages?.session ?? null
  const preferences = storages?.local ?? null
  const state = shallowRef<ChatState>(loadChat(tabStorage) ?? initialChatState())
  const session = getSessionId(tabStorage)
  const logOff = shallowRef(loadLogOff(preferences))
  let controller: AbortController | null = null

  /** Toda transición pasa por aquí para persistir la conversación. */
  function commit(next: ChatState): void {
    state.value = next
    saveChat(tabStorage, next)
  }
  /** Segundos de espera restantes tras un 429 (0 = sin espera). */
  const cooldown = shallowRef(0)
  /** Texto para una región aria-live: solo al iniciar y al terminar la espera. */
  const cooldownAnnouncement = shallowRef('')
  let cooldownUntil = 0
  let cooldownTimer: unknown = null

  function stopCooldownTimer(): void {
    if (cooldownTimer !== null) clock.clearInterval(cooldownTimer)
    cooldownTimer = null
  }

  function tickCooldown(): void {
    const left = secondsLeft(cooldownUntil, clock.now())
    cooldown.value = left
    if (left === 0) {
      stopCooldownTimer()
      cooldownAnnouncement.value = COOLDOWN_DONE_ANNOUNCEMENT
    }
  }

  function startCooldown(seconds: number): void {
    stopCooldownTimer()
    cooldownUntil = clock.now() + seconds * 1000
    cooldown.value = secondsLeft(cooldownUntil, clock.now())
    if (cooldown.value === 0) return
    cooldownAnnouncement.value = `${cooldownLabel(cooldown.value)}.`
    cooldownTimer = clock.setInterval(tickCooldown, 1000)
  }

  if (getCurrentScope()) onScopeDispose(stopCooldownTimer)

  async function run(next: ChatState, source: ChatSource): Promise<void> {
    const question = next.pending
    if (question === null) return
    const own = new AbortController()
    controller = own
    commit(next)
    // El historial excluye la pregunta en curso porque aún no tiene respuesta.
    const history = buildHistory(next.messages)
    try {
      const reply = await request({ question, history }, own.signal, { source, session, logOff: logOff.value })
      if (controller !== own) return
      commit(resolveTurn(state.value, createId(), reply.result, reply.interactionId))
    } catch (error) {
      if (controller !== own) return
      if (error instanceof HttpError && error.kind === 'rate_limited' && error.retryAfterSeconds !== null) {
        startCooldown(error.retryAfterSeconds)
      }
      commit(isAbortError(error)
        ? cancelTurn(state.value, createId())
        : failTurn(state.value, createId(),
          error instanceof HttpError ? error.message : HTTP_MESSAGES.invalid_response))
    } finally {
      if (controller === own) controller = null
    }
  }

  /**
   * Punto de entrada único: prompt manual (`typed`), sugerencias y preguntas
   * frecuentes. Un saludo/agradecimiento escrito se responde localmente, sin API.
   */
  /** ¿`send` aceptaría este texto ahora? (no durante una consulta ni la espera tras un 429). */
  function canSend(text: string): boolean {
    return normalizeQuestion(text) !== null && state.value.status !== 'submitted' && cooldown.value === 0
  }

  function send(text: string, source: ChatSource = 'typed'): Promise<boolean> {
    const question = normalizeQuestion(text)
    if (question === null || state.value.status === 'submitted' || cooldown.value > 0) return Promise.resolve(false)
    const smallTalk = source === 'typed' ? classifySmallTalk(question) : null
    if (smallTalk !== null) {
      commit(replyLocally(state.value, createId(), createId(), question, smallTalk))
      return Promise.resolve(true)
    }
    return run(startTurn(state.value, createId(), question), source).then(() => true)
  }

  function retry(): Promise<boolean> {
    if (cooldown.value > 0) return Promise.resolve(false)
    const next = startRetry(state.value)
    if (next === null) return Promise.resolve(false)
    return run(next, 'retry').then(() => true)
  }

  /** Último envío de valoración por mensaje: respuestas antiguas se ignoran. */
  const ratingSeq = new Map<string, number>()

  /**
   * Valora una respuesta o abstención con id de interacción. Actualización
   * optimista; si el envío falla, vuelve a la valoración anterior con status `error`.
   */
  async function rate(messageId: string, rating: FeedbackRating, reason: FeedbackReason | null = null): Promise<boolean> {
    const message = state.value.messages.find(item => item.id === messageId)
    if (message?.role !== 'assistant' || (message.kind !== 'answer' && message.kind !== 'abstention')
      || message.interactionId === null) return false
    const previous = message.feedback?.status === 'sent' ? message.feedback : null
    const chosenReason = rating === -1 ? reason : null
    const seq = (ratingSeq.get(messageId) ?? 0) + 1
    ratingSeq.set(messageId, seq)
    commit(setFeedback(state.value, messageId, { rating, reason: chosenReason, status: 'sending' }))
    try {
      await feedback({ interaction_id: message.interactionId, rating, reason: chosenReason })
      if (ratingSeq.get(messageId) !== seq) return false
      commit(setFeedback(state.value, messageId, { status: 'sent' }))
      return true
    } catch {
      if (ratingSeq.get(messageId) !== seq) return false
      commit(setFeedback(state.value, messageId, {
        rating: previous?.rating ?? null, reason: previous?.reason ?? null, status: 'error',
      }))
      return false
    }
  }

  function setLogOff(value: boolean): void {
    logOff.value = value
    saveLogOff(preferences, value)
  }

  function abort(): void {
    controller?.abort()
  }

  /** Nueva conversación: descarta la consulta en curso y los mensajes. */
  function reset(): void {
    const current = controller
    controller = null
    current?.abort()
    ratingSeq.clear()
    state.value = initialChatState()
    clearChat(tabStorage)
  }

  return {
    messages: computed(() => state.value.messages),
    status: computed(() => state.value.status),
    cooldown: computed(() => cooldown.value),
    cooldownAnnouncement: computed(() => cooldownAnnouncement.value),
    retryableId: computed(() => retryableMessageId(state.value)),
    announcement: computed(() => announcement(state.value)),
    logOff: computed(() => logOff.value),
    send,
    canSend,
    retry,
    abort,
    reset,
    rate,
    setLogOff,
  }
}

export type UseChat = ReturnType<typeof useChat>
