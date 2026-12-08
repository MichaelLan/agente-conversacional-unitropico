import type {
  AbstainReason,
  AbstentionMessage,
  AssistantMessage,
  ChatHistoryItem,
  ChatMessage,
  ChatResult,
  ChatState,
  FeedbackState,
  SmallTalkKind,
} from '../types/chat'
import { classifySmallTalk } from './small-talk'

/** Lógica pura de la conversación: sin Vue, red ni almacenamiento. */

export const QUESTION_MAX_CHARS = 500
export const HISTORY_MAX_MESSAGES = 6
export const HISTORY_CONTENT_MAX_CHARS = 2000
/** El contador del prompt aparece a partir de este número de caracteres. */
export const QUESTION_COUNTER_FROM = 400

/** Texto que representa una abstención en el historial enviado al backend. */
export const ABSTENTION_HISTORY_TEXT =
  'No encontré información suficiente en los documentos institucionales para responder.'

/** Sin evidencia, abstención del modelo, salida inválida o motivo desconocido. */
export const ABSTENTION_GENERIC_TEXT =
  'No encontré información suficiente en los documentos institucionales para responder esta pregunta. '
  + 'Intenta reformularla con más detalle, por ejemplo indicando el programa o la convocatoria, '
  + 'o consulta directamente con Bienestar Universitario.'

/** Solo `invalid_citation`: había información, pero las citas no se pudieron verificar. */
export const ABSTENTION_UNVERIFIED_TEXT =
  'Encontré información relacionada, pero no pude verificar la respuesta con citas exactas de los documentos. '
  + 'Intenta reformular la pregunta o hacerla más específica.'

/** Las fuentes citadas cambiaron durante la respuesta. */
export const ABSTENTION_STALE_TEXT =
  'Los documentos consultados se actualizaron mientras respondía. Vuelve a enviar la pregunta.'

/** Pregunta ajena al alcance del asistente. */
export const ABSTENTION_OUT_OF_SCOPE_TEXT =
  'Solo puedo responder preguntas sobre Fomento Socioeconómico de Bienestar Universitario de Unitrópico: '
  + 'apoyos, convocatorias, requisitos, Renta Joven y la Política de Bienestar. '
  + 'Tu pregunta parece estar fuera de ese tema.'

/** Respuesta a un saludo, agradecimiento o despedida (seguida de preguntas de ejemplo). */
export const SMALL_TALK_TEXT: Readonly<Record<SmallTalkKind, string>> = {
  greeting: '¡Hola! Soy el asistente de Fomento Socioeconómico de Bienestar Universitario. '
    + 'Puedo ayudarte con apoyos, convocatorias, requisitos y Renta Joven. Prueba, por ejemplo, con:',
  thanks: '¡Con gusto! Si tienes otra duda sobre apoyos, convocatorias o requisitos, aquí estoy. Por ejemplo:',
  goodbye: '¡Hasta pronto! Cuando quieras, vuelve con tus preguntas sobre Bienestar Universitario. Por ejemplo:',
}

/** Número de preguntas de ejemplo que acompañan la respuesta a una charla breve. */
export const SMALL_TALK_EXAMPLES = 3

/** Texto visible de una abstención según su motivo; `null` o desconocido → genérico. */
export function abstentionText(reason: AbstainReason | null, smallTalk: SmallTalkKind = 'greeting'): string {
  switch (reason) {
    case 'invalid_citation':
      return ABSTENTION_UNVERIFIED_TEXT
    case 'stale_source':
      return ABSTENTION_STALE_TEXT
    case 'out_of_scope':
      return ABSTENTION_OUT_OF_SCOPE_TEXT
    case 'small_talk':
      return SMALL_TALK_TEXT[smallTalk]
    default:
      return ABSTENTION_GENERIC_TEXT
  }
}

/** La derivación (`referral`) se muestra salvo en la charla breve o si está vacía. */
export const showReferral = (reason: AbstainReason | null, referral: string): boolean =>
  reason !== 'small_talk' && referral.trim().length > 0

/** Anuncio breve (aria-live) de una abstención según su motivo. */
export function abstentionAnnouncement(reason: AbstainReason | null): string {
  switch (reason) {
    case 'invalid_citation':
      return 'El asistente no pudo verificar la respuesta con citas.'
    case 'stale_source':
      return 'Las fuentes cambiaron; vuelve a enviar la pregunta.'
    case 'out_of_scope':
      return 'La pregunta está fuera del alcance del asistente.'
    case 'small_talk':
      return 'El asistente te saludó y sugirió preguntas de ejemplo.'
    default:
      return 'El asistente no encontró información suficiente.'
  }
}

/** Cuenta code points (no unidades UTF-16), como el backend. */
export function countChars(text: string): number {
  return Array.from(text).length
}

function truncateChars(text: string, max: number): string {
  const chars = Array.from(text)
  return chars.length > max ? chars.slice(0, max).join('') : text
}

/** Pregunta recortada si cumple 1..500 code points; si no, `null`. */
export function normalizeQuestion(text: string): string | null {
  const trimmed = text.trim()
  const length = countChars(trimmed)
  return length > 0 && length <= QUESTION_MAX_CHARS ? trimmed : null
}

function historyContent(message: AssistantMessage): string | null {
  if (message.kind === 'answer') return message.text
  // La charla breve no aporta contexto a las preguntas siguientes.
  if (message.kind === 'abstention') return message.reason === 'small_talk' ? null : ABSTENTION_HISTORY_TEXT
  return null
}

/**
 * Historial acotado: solo turnos completados (pregunta seguida de respuesta o
 * abstención), últimos 6 mensajes, contenido recortado a 2000 code points.
 */
export function buildHistory(messages: readonly ChatMessage[]): ChatHistoryItem[] {
  const turns: ChatHistoryItem[] = []
  for (let index = 0; index < messages.length - 1; index += 1) {
    const question = messages[index]
    const reply = messages[index + 1]
    if (question?.role !== 'user' || reply?.role !== 'assistant') continue
    const answer = historyContent(reply)
    const content = question.text.trim()
    if (answer === null || !content || !answer.trim()) continue
    turns.push(
      { role: 'user', content: truncateChars(content, HISTORY_CONTENT_MAX_CHARS) },
      { role: 'assistant', content: truncateChars(answer.trim(), HISTORY_CONTENT_MAX_CHARS) },
    )
  }
  return turns.slice(-HISTORY_MAX_MESSAGES)
}

/**
 * Mapea una respuesta validada del contrato a un mensaje del asistente.
 * `question` (la pregunta en curso) solo sirve para ajustar el texto de `small_talk`.
 */
export function resultToMessage(
  id: string,
  result: ChatResult,
  interactionId: string | null = null,
  question: string | null = null,
): AssistantMessage {
  switch (result.status) {
    case 'answered':
      return {
        id, role: 'assistant', kind: 'answer', text: result.answer,
        citations: result.citations, referral: result.referral, interactionId,
      }
    case 'abstained': {
      const message: AbstentionMessage = {
        id, role: 'assistant', kind: 'abstention', reason: result.reason, referral: result.referral, interactionId,
      }
      if (result.reason === 'small_talk') message.smallTalk = classifySmallTalk(question ?? '') ?? 'greeting'
      return message
    }
    case 'unavailable':
      return { id, role: 'assistant', kind: 'unavailable', referral: result.referral, interactionId }
  }
}

export const initialChatState = (): ChatState => ({
  messages: [], status: 'ready', pending: null, failed: null,
})

const isRetryable = (message: ChatMessage | undefined): boolean =>
  message?.role === 'assistant'
  && (message.kind === 'error' || message.kind === 'unavailable' || message.kind === 'cancelled'
    || (message.kind === 'abstention' && message.reason === 'stale_source'))

/** Añade la pregunta del estudiante y pasa a `submitted`. */
export function startTurn(state: ChatState, id: string, question: string): ChatState {
  return {
    messages: [...state.messages, { id, role: 'user', text: question }],
    status: 'submitted', pending: question, failed: null,
  }
}

/** Reintento: retira el aviso de fallo y reenvía la misma pregunta sin duplicarla. */
export function startRetry(state: ChatState): ChatState | null {
  if (state.status === 'submitted' || state.failed === null) return null
  const messages = isRetryable(state.messages.at(-1)) ? state.messages.slice(0, -1) : state.messages
  if (messages.at(-1)?.role !== 'user') return null
  return { messages, status: 'submitted', pending: state.failed, failed: null }
}

/**
 * Charla breve detectada en el navegador: pregunta + respuesta local
 * (`small_talk`, sin id de interacción ni llamada a la API).
 */
export function replyLocally(
  state: ChatState, userId: string, replyId: string, question: string, kind: SmallTalkKind,
): ChatState {
  return {
    messages: [
      ...state.messages,
      { id: userId, role: 'user', text: question },
      {
        id: replyId, role: 'assistant', kind: 'abstention', reason: 'small_talk',
        referral: '', interactionId: null, smallTalk: kind,
      },
    ],
    status: 'ready', pending: null, failed: null,
  }
}

/**
 * Resultado del backend: `unavailable` y la abstención `stale_source` (las fuentes
 * cambiaron) dejan la pregunta disponible para «Reintentar».
 */
export function resolveTurn(
  state: ChatState, id: string, result: ChatResult, interactionId: string | null = null,
): ChatState {
  const message = resultToMessage(id, result, interactionId, state.pending)
  const retryable = message.kind === 'unavailable'
    || (message.kind === 'abstention' && message.reason === 'stale_source')
  const failed = retryable ? state.pending : null
  return {
    messages: [...state.messages, message],
    status: failed === null ? 'ready' : 'error',
    pending: null, failed,
  }
}

/** Error de red, timeout o contrato inválido (mensaje ya saneado). */
export function failTurn(state: ChatState, id: string, text: string): ChatState {
  return {
    messages: [...state.messages, { id, role: 'assistant', kind: 'error', text }],
    status: 'error', pending: null, failed: state.pending,
  }
}

/** Cancelación del estudiante: no es un error, pero puede reintentarse. */
export function cancelTurn(state: ChatState, id: string): ChatState {
  return {
    messages: [...state.messages, { id, role: 'assistant', kind: 'cancelled' }],
    status: 'ready', pending: null, failed: state.pending,
  }
}

/** Id del último mensaje que admite «Reintentar», si existe. */
export function retryableMessageId(state: ChatState): string | null {
  const last = state.messages.at(-1)
  return state.failed !== null && state.status !== 'submitted' && isRetryable(last) && last
    ? last.id
    : null
}

/** Texto breve para la región aria-live. */
export function announcement(state: ChatState): string {
  if (state.status === 'submitted') return 'Consultando los documentos institucionales…'
  const last = state.messages.at(-1)
  if (last?.role !== 'assistant') return ''
  switch (last.kind) {
    case 'answer': return 'El asistente respondió.'
    case 'abstention': return abstentionAnnouncement(last.reason)
    case 'unavailable': return 'El asistente no está disponible en este momento.'
    case 'error': return 'No se pudo completar la consulta.'
    case 'cancelled': return 'Consulta cancelada.'
  }
}

export const IDLE_FEEDBACK: FeedbackState = { rating: null, reason: null, status: 'idle' }

/**
 * Actualiza la valoración de una respuesta o abstención (pura). Ignora mensajes
 * inexistentes, de otro tipo o sin id de interacción.
 */
export function setFeedback(state: ChatState, messageId: string, patch: Partial<FeedbackState>): ChatState {
  let changed = false
  const messages = state.messages.map(message => {
    if (message.id !== messageId || message.role !== 'assistant') return message
    if ((message.kind !== 'answer' && message.kind !== 'abstention') || message.interactionId === null) return message
    changed = true
    return { ...message, feedback: { ...IDLE_FEEDBACK, ...message.feedback, ...patch } }
  })
  return changed ? { ...state, messages } : state
}
