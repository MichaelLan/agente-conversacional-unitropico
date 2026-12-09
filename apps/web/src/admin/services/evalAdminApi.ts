import { ADMIN_BASE, type AdminApiOptions } from './adminApi'
import { createAdminCaller, isInt, isRecord, isStr, optStr, parseList, type TextFetcher } from './adminHttp'
import {
  DECISIONS, countStates, type Decision, type EvalCitation, type EvalCounts, type EvalDocument, type EvalDocuments,
  type EvalEntry, type EvalGold, type EvalRecord, type EvalReview, type EvalSnapshot, type EvalTurn,
} from '../lib/evaluation'

/* ---------- Validadores (contrato GET /admin/eval/items) ---------- */

const optInt = (value: unknown): number | null => (isInt(value) ? value : null)
const looseStr = (value: unknown): string | null => (isStr(value) ? value : null)

function parseGold(value: unknown): EvalGold | null {
  if (!isRecord(value) || !isStr(value.document) || !Array.isArray(value.pages) || !value.pages.every(isInt)) return null
  const gold: EvalGold = { document: value.document, pages: [...value.pages] }
  if ('section' in value) {
    const section = optStr(value.section)
    if (section === undefined) return null
    gold.section = section
  }
  if (value.note !== undefined) {
    if (!isStr(value.note)) return null
    gold.note = value.note
  }
  return gold
}

function parseTurn(value: unknown): EvalTurn | null {
  return isRecord(value) && (value.role === 'user' || value.role === 'assistant') && isStr(value.content)
    ? { role: value.role, content: value.content }
    : null
}

/** Ítem del dataset: exige la estructura mínima; las reglas finas las aplica el servidor. */
export function parseRecord(value: unknown): EvalRecord | null {
  if (!isRecord(value) || !isStr(value.id) || !isStr(value.split) || !isStr(value.category) || !isStr(value.question)) return null
  if (!isStr(value.expected_behavior) || !isStr(value.source) || typeof value.validated !== 'boolean') return null
  const gold = parseList(value.gold, parseGold)
  if (gold === null) return null
  const record: EvalRecord = {
    id: value.id,
    split: value.split,
    category: value.category,
    question: value.question,
    expected_behavior: value.expected_behavior,
    gold,
    source: value.source,
    validated: value.validated,
    notes: isStr(value.notes) ? value.notes : '',
  }
  if (value.history !== undefined) {
    const history = parseList(value.history, parseTurn)
    if (history === null) return null
    record.history = history
  }
  if (isStr(value.reference_answer)) record.reference_answer = value.reference_answer
  if (Array.isArray(value.flags)) record.flags = value.flags.filter(isStr)
  if (isStr(value.expected_reason)) record.expected_reason = value.expected_reason
  // Orden de claves igual al del dataset (history/reference_answer/flags en su sitio).
  const ordered: Record<string, unknown> = {}
  for (const key of ['id', 'split', 'category', 'question', 'history', 'expected_behavior', 'gold', 'reference_answer',
    'source', 'validated', 'notes', 'flags', 'expected_reason']) {
    const field = (record as unknown as Record<string, unknown>)[key]
    if (field !== undefined) ordered[key] = field
  }
  return ordered as unknown as EvalRecord
}

function parseCitation(value: unknown): EvalCitation | null {
  if (!isRecord(value)) return null
  return {
    document: looseStr(value.document),
    document_title: looseStr(value.document_title),
    section: looseStr(value.section),
    page_start: optInt(value.page_start),
    page_end: optInt(value.page_end),
    quote: looseStr(value.quote),
  }
}

const SNAPSHOT_STATUSES = ['answered', 'abstained', 'unavailable'] as const

/** Respuesta del chat guardada: lectura tolerante (claves opcionales → null). */
export function parseSnapshot(value: unknown): EvalSnapshot | null {
  if (!isRecord(value)) return null
  const citations = Array.isArray(value.citations)
    ? value.citations.map(parseCitation).filter((c): c is EvalCitation => c !== null)
    : []
  return {
    status: (SNAPSHOT_STATUSES as readonly unknown[]).includes(value.status) ? value.status as EvalSnapshot['status'] : null,
    reason: looseStr(value.reason),
    answer: looseStr(value.answer),
    referral: looseStr(value.referral),
    citations,
    captured_at: looseStr(value.captured_at),
    http: optInt(value.http),
  }
}

const isDecision = (value: unknown): value is Decision => (DECISIONS as readonly unknown[]).includes(value)

export function parseReview(value: unknown): EvalReview | null {
  if (!isRecord(value) || !isDecision(value.decision) || !isStr(value.reviewed_at)) return null
  let edited: EvalRecord | null = null
  if (value.edited_item !== null && value.edited_item !== undefined) {
    edited = parseRecord(value.edited_item)
    if (edited === null) return null
  }
  if (value.decision === 'fix' && edited === null) return null
  const comment = optStr(value.comment)
  if (comment === undefined) return null
  return {
    decision: value.decision,
    edited_item: edited,
    comment,
    reviewed_at: value.reviewed_at,
    updated_at: isStr(value.updated_at) ? value.updated_at : value.reviewed_at,
  }
}

export function parseEntry(value: unknown): EvalEntry | null {
  if (!isRecord(value) || !isStr(value.id)) return null
  const item = parseRecord(value.item)
  if (item === null) return null
  let review: EvalReview | null = null
  if (value.review !== null && value.review !== undefined) {
    review = parseReview(value.review)
    if (review === null) return null
  }
  return {
    id: value.id,
    position: isInt(value.position) ? value.position : 0,
    item,
    chat: value.chat === null || value.chat === undefined ? null : parseSnapshot(value.chat),
    imported_at: isStr(value.imported_at) ? value.imported_at : '',
    review,
  }
}

export function parseDocuments(value: unknown): EvalDocuments | null {
  if (!isRecord(value)) return null
  const out: Record<string, EvalDocument> = {}
  for (const [key, doc] of Object.entries(value)) {
    if (!isRecord(doc) || !isInt(doc.page_count) || doc.page_count < 1) return null
    const version = optStr(doc.version_id)
    if (version === undefined) return null
    out[key] = { title: isStr(doc.title) && doc.title ? doc.title : key, version_id: version, page_count: doc.page_count }
  }
  return out
}

export interface EvalItemsResult {
  entries: EvalEntry[]
  documents: EvalDocuments
  summary: EvalCounts
  /** Entradas malformadas descartadas (el resto de la lista se muestra). */
  skipped: number
}

export function parseItems(value: unknown): EvalItemsResult | null {
  if (!isRecord(value)) return null
  if (!Array.isArray(value.items)) return null
  const documents = parseDocuments(value.documents ?? {})
  if (documents === null) return null
  const entries: EvalEntry[] = []
  let skipped = 0
  for (const raw of value.items) {
    const entry = parseEntry(raw)
    if (entry === null) skipped += 1
    else entries.push(entry)
  }
  entries.sort((a, b) => a.position - b.position)
  return { entries, documents, summary: countStates(entries), skipped }
}

const parseReviewResult = (value: unknown): EvalReview | null =>
  parseReview(isRecord(value) && isRecord(value.review) ? value.review : value)

/* ---------- Cliente ---------- */

export interface ReviewInput {
  decision: Decision
  edited_item?: EvalRecord | null
  comment?: string | null
}

export interface EvalAdminApi {
  items(): Promise<EvalItemsResult>
  documents(): Promise<EvalDocuments>
  /** POST /admin/eval/reviews/{id} (el proxy web no admite PUT; la API acepta ambos). */
  saveReview(id: string, input: ReviewInput): Promise<EvalReview>
  clearReview(id: string): Promise<void>
  /** JSONL final (`text/plain`). */
  exportJsonl(): Promise<string>
}

export interface EvalAdminApiOptions extends AdminApiOptions {
  textFetcher?: TextFetcher | undefined
}

export function createEvalAdminApi(options: EvalAdminApiOptions): EvalAdminApi {
  const call = createAdminCaller(options)
  const reviewPath = (id: string): string => `${ADMIN_BASE}/eval/reviews/${encodeURIComponent(id)}`
  return {
    items: () => call.json(`${ADMIN_BASE}/eval/items`, {}, parseItems),
    documents: () => call.json(`${ADMIN_BASE}/eval/documents`, {}, value =>
      (isRecord(value) ? parseDocuments(value.documents) : null)),
    saveReview: (id, input) => call.json(reviewPath(id), { method: 'POST', json: input, ok: [200, 201] }, parseReviewResult),
    clearReview: id => call.empty(reviewPath(id)),
    exportJsonl: () => call.text(`${ADMIN_BASE}/eval/export`, options.textFetcher),
  }
}
