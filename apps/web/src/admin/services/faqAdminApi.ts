import { requestJson } from '../../services/http'
import { ADMIN_BASE, AdminApiError, FIXED_MESSAGES, REQUEST_TIMEOUT_MS, type AdminApiOptions } from './adminApi'
import { count, createAdminCaller, flag, hasUndefined, isRecord, isStr, optNum, optStr, parseList, strList } from './adminHttp'
import { RECOMPUTE_TIMEOUT_MS, parseRecompute } from './insightsApi'
import { FAQ_SOURCES, FAQ_STATUSES, type FaqCreate, type FaqEntry, type FaqPatch, type FaqStatus, type PublicFaq, type PublicFaqQuestion } from '../faq-types'
import type { MaintenanceRun, PrivacySettings } from '../insights-types'

export function parseFaqEntry(value: unknown): FaqEntry | null {
  if (!isRecord(value) || !isStr(value.id) || !isStr(value.question)) return null
  if (!(FAQ_SOURCES as readonly unknown[]).includes(value.source)) return null
  if (!(FAQ_STATUSES as readonly unknown[]).includes(value.status)) return null
  const entry = {
    id: value.id,
    source: value.source as FaqEntry['source'],
    signature: optStr(value.signature),
    question: value.question,
    auto_question: optStr(value.auto_question),
    edited: flag(value.edited ?? false),
    category: isStr(value.category) ? value.category : 'otros',
    status: value.status as FaqStatus,
    pinned: flag(value.pinned ?? false),
    position: optNum(value.position),
    ask_count: count(value.ask_count ?? 0),
    distinct_clients: count(value.distinct_clients ?? 0),
    answered_rate: optNum(value.answered_rate),
    up_votes: count(value.up_votes ?? 0),
    down_votes: count(value.down_votes ?? 0),
    clicks: count(value.clicks ?? 0),
    last_asked_at: optStr(value.last_asked_at),
    stats_at: optStr(value.stats_at),
    created_at: optStr(value.created_at),
    updated_at: optStr(value.updated_at),
    reviewed_at: optStr(value.reviewed_at),
    aliases: strList(value.aliases),
  }
  return hasUndefined(entry) ? null : entry as FaqEntry
}

export interface FaqList {
  entries: FaqEntry[]
  /** `auto` (por defecto) publica sola las preguntas que cumplen el umbral; `review` exige aprobarlas. */
  publishMode: 'auto' | 'review'
}

export function parseFaqList(value: unknown): FaqList | null {
  if (!isRecord(value)) return null
  const entries = parseList(value.entries, parseFaqEntry)
  return entries === null ? null : { entries, publishMode: value.publish_mode === 'review' ? 'review' : 'auto' }
}

/** Las mutaciones devuelven la entrada; se acepta también `{entry: …}`. */
const parseFaqResult = (value: unknown): FaqEntry | null =>
  parseFaqEntry(isRecord(value) && isRecord(value.entry) ? value.entry : value)

function parsePublicQuestion(value: unknown): PublicFaqQuestion | null {
  return isRecord(value) && isStr(value.id) && isStr(value.text) ? { id: value.id, text: value.text } : null
}

export function parsePrivacy(value: unknown): PrivacySettings | null {
  if (!isRecord(value)) return null
  const blank = (text: string | null | undefined): string | null | undefined =>
    text === undefined ? undefined : text === null || text.trim() === '' ? null : text.trim()
  const privacy = {
    controller: blank(optStr(value.controller)),
    contact_email: blank(optStr(value.contact_email)),
    policy_url: blank(optStr(value.policy_url)),
    retention_days: optNum(value.retention_days),
  }
  return hasUndefined(privacy) ? null : privacy as PrivacySettings
}

export function parsePublicFaq(value: unknown): PublicFaq | null {
  if (!isRecord(value)) return null
  const categories = parseList(value.categories, item => {
    if (!isRecord(item) || !isStr(item.id) || !isStr(item.label)) return null
    const questions = parseList(item.questions, parsePublicQuestion)
    return questions === null ? null : { id: item.id, label: item.label, questions }
  })
  const suggestions = value.suggestions === undefined ? [] : parseList(value.suggestions, parsePublicQuestion)
  const generatedAt = optStr(value.generated_at)
  if (categories === null || suggestions === null || generatedAt === undefined) return null
  return {
    generated_at: generatedAt,
    source: isStr(value.source) ? value.source : 'seed',
    categories,
    suggestions,
    privacy: parsePrivacy(value.privacy),
  }
}

export interface FaqAdminApi {
  list(status?: FaqStatus | 'all'): Promise<FaqList>
  create(input: FaqCreate): Promise<FaqEntry>
  patch(id: string, patch: FaqPatch): Promise<FaqEntry>
  remove(id: string): Promise<void>
  merge(id: string, into: string): Promise<FaqEntry>
  recompute(): Promise<MaintenanceRun>
  /** `GET /api/faq` público (sin token): lista publicada y ajustes de privacidad. */
  publicFaq(): Promise<PublicFaq>
}

export function createFaqAdminApi(options: AdminApiOptions): FaqAdminApi {
  const call = createAdminCaller(options)
  const path = (id: string, suffix = ''): string => `${ADMIN_BASE}/faq/${encodeURIComponent(id)}${suffix}`
  return {
    list: (status = 'all') => call.json(`${ADMIN_BASE}/faq?status=${status}`, {}, parseFaqList),
    create: input => call.json(`${ADMIN_BASE}/faq`, { method: 'POST', json: input, ok: [200, 201] }, parseFaqResult),
    patch: (id, patch) => call.json(path(id), { method: 'PATCH', json: patch }, parseFaqResult),
    remove: id => call.empty(path(id)),
    merge: (id, into) => call.json(path(id, '/merge'), { method: 'POST', json: { into } }, parseFaqResult),
    recompute: () => call.json(`${ADMIN_BASE}/faq/recompute`, { method: 'POST', timeoutMs: RECOMPUTE_TIMEOUT_MS, ok: [200, 201] }, parseRecompute),
    publicFaq: async () => {
      let response
      try {
        response = await requestJson('/api/faq', { fetcher: options.fetcher, signal: options.signal, timeoutMs: REQUEST_TIMEOUT_MS })
      } catch {
        throw new AdminApiError('network', FIXED_MESSAGES.network)
      }
      const parsed = response.status === 200 ? parsePublicFaq(response.body) : null
      if (parsed === null) throw new AdminApiError('server', 'No se pudo leer la lista pública de preguntas frecuentes.', response.status)
      return parsed
    },
  }
}
