/**
 * Tipos manuales de los endpoints de analítica e interacciones del API admin
 * (spec §3.5). Los valores ya vienen normalizados por `services/insightsApi.ts`
 * (0/1 → boolean, listas JSON en texto → arrays).
 */

export const ANALYTICS_WINDOWS = [7, 30, 90] as const
export type AnalyticsDays = (typeof ANALYTICS_WINDOWS)[number]

export const INTERACTION_STATUSES = ['answered', 'abstained', 'unavailable', 'upstream_invalid'] as const
export type InteractionStatus = (typeof INTERACTION_STATUSES)[number]

export const FEEDBACK_REASONS = ['incorrect', 'incomplete', 'not_relevant', 'outdated', 'unclear', 'other'] as const
export type FeedbackReason = (typeof FEEDBACK_REASONS)[number]

export interface MaintenanceRun {
  id: number
  trigger_kind: string
  started_at: string
  finished_at: string | null
  status: 'running' | 'succeeded' | 'failed'
  purged_rows: number | null
  groups_seen: number | null
  candidates_new: number | null
  entries_updated: number | null
  error_code: string | null
}

export interface AnalyticsTotals {
  questions: number
  answered: number
  abstained: number
  unavailable: number
  /** Saludos y despedidas (v1.1): no cuentan como vacío de contenido. */
  small_talk: number
  out_of_scope: number
  abstention_rate: number | null
  unavailable_rate: number | null
  followup_rate: number | null
  opted_out: number
  feedback_up: number
  feedback_down: number
  satisfaction_rate: number | null
}

export interface DailyPoint {
  date: string
  questions: number
  answered: number
  abstained: number
  unavailable: number
}

export interface AnalyticsSummary {
  window_days: number
  totals: AnalyticsTotals
  latency_ms: { p50: number | null; p95: number | null }
  tokens: { total: number; per_answer_avg: number | null } | null
  daily: DailyPoint[]
  reasons: { reason: string; count: number }[]
  top_documents: { document_id: string; title: string | null; citations: number }[]
  last_run: MaintenanceRun | null
}

export interface QuestionGroup {
  signature: string
  example: string | null
  count: number
  distinct_clients: number
  answered: number
  abstained: number
  top_reason: string | null
  last_asked_at: string | null
  up_votes: number
  down_votes: number
  faq_id: string | null
}

export interface QuestionGroupList {
  groups: QuestionGroup[]
  total: number
}

export type QuestionStatusFilter = 'all' | 'answered' | 'abstained'
export type QuestionSort = 'count' | 'recent'
/** `all` = sin filtro; `any` = con valoración; `none` = sin valoración. */
export type RatingFilter = 'up' | 'down' | 'any' | 'none' | 'all'

export interface InteractionFeedback {
  rating: 1 | -1
  reason: string | null
}

export interface Interaction {
  id: string
  created_at: string
  question: string | null
  retrieval_question: string | null
  status: string
  reason: string | null
  source: string
  is_followup: boolean
  citation_count: number
  cited_document_ids: string[]
  latency_ms: number | null
  total_tokens: number | null
  feedback: InteractionFeedback | null
}

export interface InteractionPage {
  items: Interaction[]
  next_cursor: string | null
}

export interface InteractionQuery {
  days?: AnalyticsDays
  status?: InteractionStatus | 'all'
  rating?: RatingFilter
  q?: string
  limit?: number
  cursor?: string | null
}

export interface AdminHealth {
  d1: string
  rag: string
  last_run: MaintenanceRun | null
}

/** Ajustes de privacidad publicados en `GET /faq` (`privacy`), solo lectura en el panel. */
export interface PrivacySettings {
  controller: string | null
  contact_email: string | null
  policy_url: string | null
  retention_days: number | null
}
