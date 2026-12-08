import { ADMIN_BASE, type AdminApiOptions } from './adminApi'
import {
  count, createAdminCaller, flag, hasUndefined, isInt, isRecord, isStr, optNum, optStr, parseList, strList,
} from './adminHttp'
import type {
  AdminHealth, AnalyticsDays, AnalyticsSummary, AnalyticsTotals, DailyPoint, Interaction, InteractionPage,
  InteractionQuery, MaintenanceRun, QuestionGroup, QuestionGroupList, QuestionSort, QuestionStatusFilter,
} from '../insights-types'

/** Recalcular ejecuta purga + agrupación en el servidor: margen mayor que una lectura. */
export const RECOMPUTE_TIMEOUT_MS = 90_000
export const INTERACTION_ID = /^[0-9a-f]{32}$/
const RUN_STATUSES = ['running', 'succeeded', 'failed'] as const

export function parseMaintenanceRun(value: unknown): MaintenanceRun | null {
  if (!isRecord(value) || !isInt(value.id) || !isStr(value.started_at)) return null
  if (!(RUN_STATUSES as readonly unknown[]).includes(value.status)) return null
  const run = {
    id: value.id,
    trigger_kind: isStr(value.trigger_kind) ? value.trigger_kind : 'cron',
    started_at: value.started_at,
    finished_at: optStr(value.finished_at),
    status: value.status as MaintenanceRun['status'],
    purged_rows: optNum(value.purged_rows),
    groups_seen: optNum(value.groups_seen),
    candidates_new: optNum(value.candidates_new),
    entries_updated: optNum(value.entries_updated),
    error_code: optStr(value.error_code),
  }
  return hasUndefined(run) ? null : run as MaintenanceRun
}

const optRun = (value: unknown): MaintenanceRun | null | undefined =>
  value === null || value === undefined ? null : parseMaintenanceRun(value) ?? undefined

function parseTotals(value: unknown): AnalyticsTotals | null {
  if (!isRecord(value)) return null
  const totals = {
    questions: count(value.questions),
    answered: count(value.answered),
    abstained: count(value.abstained),
    unavailable: count(value.unavailable),
    small_talk: count(value.small_talk ?? 0),
    out_of_scope: count(value.out_of_scope ?? 0),
    abstention_rate: optNum(value.abstention_rate),
    unavailable_rate: optNum(value.unavailable_rate),
    followup_rate: optNum(value.followup_rate),
    opted_out: count(value.opted_out ?? 0),
    feedback_up: count(value.feedback_up ?? 0),
    feedback_down: count(value.feedback_down ?? 0),
    satisfaction_rate: optNum(value.satisfaction_rate),
  }
  return hasUndefined(totals) ? null : totals as AnalyticsTotals
}

function parseDaily(value: unknown): DailyPoint | null {
  if (!isRecord(value)) return null
  const date = isStr(value.date) ? value.date : isStr(value.day) ? value.day : undefined
  const point = {
    date,
    questions: count(value.questions),
    answered: count(value.answered),
    abstained: count(value.abstained),
    unavailable: count(value.unavailable ?? 0),
  }
  return hasUndefined(point) ? null : point as DailyPoint
}

export function parseAnalyticsSummary(value: unknown): AnalyticsSummary | null {
  if (!isRecord(value)) return null
  const totals = parseTotals(value.totals)
  const latency = isRecord(value.latency_ms) ? value.latency_ms : null
  const daily = parseList(value.daily, parseDaily)
  const reasons = parseList(value.reasons, item => {
    if (!isRecord(item) || !isStr(item.reason)) return null
    const n = count(item.count)
    return n === undefined ? null : { reason: item.reason, count: n }
  })
  const docs = parseList(value.top_documents, item => {
    if (!isRecord(item) || !isStr(item.document_id)) return null
    const title = optStr(item.title)
    const citations = count(item.citations)
    return title === undefined || citations === undefined ? null : { document_id: item.document_id, title, citations }
  })
  let tokens: AnalyticsSummary['tokens'] | undefined = null
  if (isRecord(value.tokens)) {
    const total = count(value.tokens.total)
    const avg = optNum(value.tokens.per_answer_avg)
    tokens = total === undefined || avg === undefined ? undefined : { total, per_answer_avg: avg }
  } else if (value.tokens !== null && value.tokens !== undefined) {
    tokens = undefined
  }
  const p50 = latency ? optNum(latency.p50) : undefined
  const p95 = latency ? optNum(latency.p95) : undefined
  const lastRun = optRun(value.last_run)
  if (totals === null || daily === null || reasons === null || docs === null || tokens === undefined
    || p50 === undefined || p95 === undefined || lastRun === undefined) return null
  return {
    window_days: isInt(value.window_days) ? value.window_days : daily.length,
    totals,
    latency_ms: { p50, p95 },
    tokens,
    daily,
    reasons,
    top_documents: docs,
    last_run: lastRun,
  }
}

export function parseQuestionGroup(value: unknown): QuestionGroup | null {
  if (!isRecord(value) || !isStr(value.signature)) return null
  const group = {
    signature: value.signature,
    example: optStr(value.example),
    count: count(value.count),
    distinct_clients: count(value.distinct_clients ?? 0),
    answered: count(value.answered ?? 0),
    abstained: count(value.abstained ?? 0),
    top_reason: optStr(value.top_reason),
    last_asked_at: optStr(value.last_asked_at),
    up_votes: count(value.up_votes ?? 0),
    down_votes: count(value.down_votes ?? 0),
    faq_id: optStr(value.faq_id),
  }
  return hasUndefined(group) ? null : group as QuestionGroup
}

export function parseQuestionGroupList(value: unknown): QuestionGroupList | null {
  if (!isRecord(value)) return null
  const groups = parseList(value.groups, parseQuestionGroup)
  if (groups === null) return null
  return { groups, total: count(value.total) ?? groups.length }
}

export function parseInteraction(value: unknown): Interaction | null {
  if (!isRecord(value) || !isStr(value.id) || !isStr(value.created_at) || !isStr(value.status)) return null
  let feedback: Interaction['feedback'] | undefined = null
  if (isRecord(value.feedback)) {
    const rating = value.feedback.rating
    const reason = optStr(value.feedback.reason)
    feedback = (rating === 1 || rating === -1) && reason !== undefined ? { rating, reason } : undefined
  } else if (value.feedback !== null && value.feedback !== undefined) {
    feedback = undefined
  }
  const item = {
    id: value.id,
    created_at: value.created_at,
    question: optStr(value.question),
    retrieval_question: optStr(value.retrieval_question),
    status: value.status,
    reason: optStr(value.reason),
    source: isStr(value.source) ? value.source : 'typed',
    is_followup: flag(value.is_followup ?? false),
    citation_count: count(value.citation_count ?? 0),
    cited_document_ids: strList(value.cited_document_ids),
    latency_ms: optNum(value.latency_ms),
    total_tokens: optNum(value.total_tokens),
    feedback,
  }
  return hasUndefined(item) ? null : item as Interaction
}

export function parseInteractionPage(value: unknown): InteractionPage | null {
  if (!isRecord(value)) return null
  const items = parseList(value.items, parseInteraction)
  const cursor = optStr(value.next_cursor)
  return items === null || cursor === undefined ? null : { items, next_cursor: cursor }
}

export function parseHealth(value: unknown): AdminHealth | null {
  if (!isRecord(value) || !isStr(value.d1) || !isStr(value.rag)) return null
  const lastRun = optRun(value.last_run)
  return lastRun === undefined ? null : { d1: value.d1, rag: value.rag, last_run: lastRun }
}

/** `POST /admin/faq/recompute` devuelve el run; se acepta también `{run: …}`. */
export function parseRecompute(value: unknown): MaintenanceRun | null {
  return parseMaintenanceRun(isRecord(value) && isRecord(value.run) ? value.run : value)
}

/** Query string de `/admin/interactions`; omite valores por defecto y vacíos. */
export function interactionsQuery(query: InteractionQuery): string {
  const params = new URLSearchParams()
  if (query.days !== undefined) params.set('days', String(query.days))
  if (query.status !== undefined && query.status !== 'all') params.set('status', query.status)
  if (query.rating !== undefined && query.rating !== 'all') params.set('rating', query.rating)
  const q = query.q?.trim().slice(0, 100)
  if (q) params.set('q', q)
  if (query.limit !== undefined) params.set('limit', String(Math.min(100, Math.max(1, query.limit))))
  if (query.cursor) params.set('cursor', query.cursor)
  const text = params.toString()
  return text ? `?${text}` : ''
}

export interface QuestionsQuery {
  days: AnalyticsDays
  status: QuestionStatusFilter
  sort?: QuestionSort
  limit?: number
  offset?: number
}

export interface InsightsApi {
  summary(days: AnalyticsDays): Promise<AnalyticsSummary>
  questions(query: QuestionsQuery): Promise<QuestionGroupList>
  interactions(query: InteractionQuery): Promise<InteractionPage>
  deleteInteraction(id: string): Promise<void>
  recompute(): Promise<MaintenanceRun>
  health(): Promise<AdminHealth>
}

export function createInsightsApi(options: AdminApiOptions): InsightsApi {
  const call = createAdminCaller(options)
  return {
    summary: days => call.json(`${ADMIN_BASE}/analytics/summary?days=${days}`, {}, parseAnalyticsSummary),
    questions: ({ days, status, sort = 'count', limit = 20, offset = 0 }) => {
      const params = new URLSearchParams({ days: String(days), status, sort, limit: String(limit), offset: String(offset) })
      return call.json(`${ADMIN_BASE}/analytics/questions?${params.toString()}`, {}, parseQuestionGroupList)
    },
    interactions: query => call.json(`${ADMIN_BASE}/interactions${interactionsQuery(query)}`, {}, parseInteractionPage),
    deleteInteraction: id => call.empty(`${ADMIN_BASE}/interactions/${encodeURIComponent(id)}`),
    recompute: () => call.json(`${ADMIN_BASE}/faq/recompute`, { method: 'POST', timeoutMs: RECOMPUTE_TIMEOUT_MS, ok: [200, 201] }, parseRecompute),
    health: () => call.json(`${ADMIN_BASE}/health`, {}, parseHealth),
  }
}
