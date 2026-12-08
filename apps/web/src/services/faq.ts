import type { FaqCategory, FaqQuestion } from '../data/faq'
import type { PrivacyInfo } from '../data/privacy'
import { HttpError, requestJson, type RequestOptions } from './http'

export const FAQ_ENDPOINT = '/api/faq'
export const FAQ_TIMEOUT_MS = 5_000

export type FaqSource = 'usage' | 'mixed' | 'seed'

/** `GET /faq` (spec §3.3 + objeto `privacy`). Claves extra se toleran. */
export interface FaqPayload {
  generated_at: string
  source: FaqSource
  categories: FaqCategory[]
  suggestions: FaqQuestion[]
  /** null si la API no lo envía o es inválido (la UI usa los valores por defecto). */
  privacy: PrivacyInfo | null
}

type Json = Record<string, unknown>
const isRecord = (value: unknown): value is Json =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
const nonblank = (value: unknown): value is string => typeof value === 'string' && value.trim().length > 0

const QUESTION_MAX = 200

function parseQuestion(value: unknown): FaqQuestion | null {
  if (!isRecord(value) || !nonblank(value.id) || !nonblank(value.text)) return null
  const text = value.text.trim()
  return Array.from(text).length <= QUESTION_MAX ? { id: value.id, text } : null
}

function parseQuestions(value: unknown): FaqQuestion[] | null {
  if (!Array.isArray(value)) return null
  const questions = value.map(parseQuestion)
  return questions.every((question): question is FaqQuestion => question !== null) ? questions : null
}

function parseCategory(value: unknown): FaqCategory | null {
  if (!isRecord(value) || !nonblank(value.id)) return null
  const questions = parseQuestions(value.questions)
  if (questions === null) return null
  // Categoría desconocida sin etiqueta: se muestra con una genérica.
  const label = nonblank(value.label) ? value.label.trim() : 'Otras preguntas'
  return { id: value.id, label, questions }
}

const EMAIL = /^[^\s@<>()[\]\\,;:"]+@[^\s@<>()[\]\\,;:"]+\.[a-z]{2,}$/i

const emptyToNull = (value: unknown): string | null =>
  typeof value === 'string' && value.trim() ? value.trim() : null

/** Objeto `privacy`; campos opcionales vacíos o inválidos → null. */
export function parsePrivacy(value: unknown): PrivacyInfo | null {
  if (!isRecord(value) || !nonblank(value.controller)) return null
  const days = value.retention_days
  if (typeof days !== 'number' || !Number.isSafeInteger(days) || days < 1 || days > 3650) return null
  const email = emptyToNull(value.contact_email)
  const url = emptyToNull(value.policy_url)
  let policyUrl: string | null = null
  if (url !== null) {
    try {
      policyUrl = new URL(url).protocol === 'https:' ? url : null
    } catch {
      policyUrl = null
    }
  }
  return {
    controller: value.controller.trim(),
    contact_email: email !== null && EMAIL.test(email) ? email : null,
    policy_url: policyUrl,
    retention_days: days,
  }
}

/** Valida el cuerpo de `GET /faq`; null si no cumple el contrato. */
export function parseFaqPayload(body: unknown): FaqPayload | null {
  if (!isRecord(body) || typeof body.generated_at !== 'string') return null
  if (body.source !== 'usage' && body.source !== 'mixed' && body.source !== 'seed') return null
  if (!Array.isArray(body.categories)) return null
  const categories = body.categories.map(parseCategory)
  if (!categories.every((category): category is FaqCategory => category !== null)) return null
  const suggestions = parseQuestions(body.suggestions)
  if (suggestions === null) return null
  // Una lista válida pero vacía es legítima (p. ej. todas ocultas): la UI muestra un estado vacío.
  const nonEmpty = categories.filter(category => category.questions.length > 0)
  return {
    generated_at: body.generated_at,
    source: body.source,
    categories: nonEmpty,
    suggestions,
    privacy: parsePrivacy(body.privacy),
  }
}

/** GET /api/faq (timeout 5 s). Lanza `HttpError` ante cualquier fallo. */
export async function fetchFaq(options: RequestOptions = {}): Promise<FaqPayload> {
  const { status, body } = await requestJson(FAQ_ENDPOINT, { timeoutMs: FAQ_TIMEOUT_MS, ...options })
  const payload = status === 200 ? parseFaqPayload(body) : null
  if (payload === null) throw new HttpError('invalid_response')
  return payload
}
