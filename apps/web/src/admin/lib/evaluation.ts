/**
 * Validación del dataset de evaluación RAG (lógica pura, sin I/O).
 *
 * Reglas del ítem: evaluations/rag/datasets/schema.md (y su validador
 * `unitropico_eval/dataset.py`). Todo el resaltado se devuelve como segmentos
 * de texto para pintarlos con `<mark>` (nunca HTML crudo).
 */

export const EVAL_SPLITS = ['dev', 'test'] as const
export type EvalSplit = (typeof EVAL_SPLITS)[number]
export const EVAL_CATEGORIES = [
  { id: 'in_scope', label: 'En alcance' },
  { id: 'out_of_scope', label: 'Fuera de alcance' },
  { id: 'validity', label: 'Vigencia' },
  { id: 'contradiction', label: 'Contradicción' },
  { id: 'follow_up', label: 'Seguimiento' },
] as const
export const EVAL_BEHAVIORS = ['answer', 'abstain'] as const
export type EvalBehavior = (typeof EVAL_BEHAVIORS)[number]
export const EVAL_FLAGS = ['blocked_by_missing_ocr', 'ocr_defect_on_gold_page', 'multi_document'] as const
export const DECISIONS = ['correct', 'fix', 'discard'] as const
export type Decision = (typeof DECISIONS)[number]
export type ReviewState = Decision | 'pending'

export const DECISION_LABELS: Readonly<Record<ReviewState, string>> = {
  correct: 'Correcta',
  fix: 'Corregir',
  discard: 'Descartar',
  pending: 'Pendiente',
}
export const STATE_PLURALS: Readonly<Record<ReviewState, string>> = {
  correct: 'validadas',
  fix: 'corregidas',
  discard: 'descartadas',
  pending: 'pendientes',
}
export const QUESTION_MAX = 500
export const COMMENT_MAX = 2000

/** Orden de claves del ítem exportado (igual que candidates.jsonl). */
const ITEM_ORDER = ['id', 'split', 'category', 'question', 'history', 'expected_behavior', 'gold', 'reference_answer',
  'source', 'validated', 'notes', 'flags', 'expected_reason'] as const
const GOLD_ORDER = ['document', 'pages', 'section', 'note'] as const

export interface EvalGold {
  document: string
  pages: number[]
  section?: string | null
  note?: string
}

export interface EvalTurn {
  role: 'user' | 'assistant'
  content: string
}

export interface EvalRecord {
  id: string
  split: string
  category: string
  question: string
  history?: EvalTurn[]
  expected_behavior: string
  gold: EvalGold[]
  reference_answer?: string
  source: string
  validated: boolean
  notes: string
  flags?: string[]
  expected_reason?: string
}

export interface EvalCitation {
  document: string | null
  document_title: string | null
  section: string | null
  page_start: number | null
  page_end: number | null
  quote: string | null
}

export interface EvalSnapshot {
  status: 'answered' | 'abstained' | 'unavailable' | null
  reason: string | null
  answer: string | null
  referral: string | null
  citations: EvalCitation[]
  captured_at: string | null
  http: number | null
}

export interface EvalReview {
  decision: Decision
  edited_item: EvalRecord | null
  comment: string | null
  reviewed_at: string
  updated_at: string
}

export interface EvalEntry {
  id: string
  position: number
  item: EvalRecord
  chat: EvalSnapshot | null
  imported_at: string
  review: EvalReview | null
}

export interface EvalDocument {
  title: string
  version_id: string | null
  page_count: number
}

export type EvalDocuments = Readonly<Record<string, EvalDocument>>

export type EvalCounts = Record<ReviewState, number> & { total: number }

/* ---------- Estado y filtros ---------- */

export const stateOf = (entry: Pick<EvalEntry, 'review'>): ReviewState => entry.review?.decision ?? 'pending'

/** Ítem vigente: el corregido si la decisión es «fix», si no el original. */
export const effectiveItem = (entry: Pick<EvalEntry, 'item' | 'review'>): EvalRecord =>
  entry.review?.decision === 'fix' && entry.review.edited_item ? entry.review.edited_item : entry.item

export function countStates(entries: readonly Pick<EvalEntry, 'review'>[]): EvalCounts {
  const counts: EvalCounts = { total: entries.length, pending: 0, correct: 0, fix: 0, discard: 0 }
  for (const entry of entries) counts[stateOf(entry)] += 1
  return counts
}

export interface EvalFilters {
  split: 'all' | EvalSplit
  category: string
  decision: 'all' | ReviewState
  query: string
}

export const DEFAULT_FILTERS: EvalFilters = { split: 'all', category: 'all', decision: 'all', query: '' }

/** Minúsculas y sin tildes (para buscar y comparar sin acentos). */
export const fold = (text: string): string => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
export const collapseSpaces = (text: string): string => text.replace(/\s+/g, ' ').trim()

export function filterEntries(entries: readonly EvalEntry[], filters: EvalFilters): EvalEntry[] {
  const query = fold(filters.query.trim())
  return entries.filter(entry => {
    const item = entry.item
    if (filters.split !== 'all' && item.split !== filters.split) return false
    if (filters.category !== 'all' && item.category !== filters.category) return false
    if (filters.decision !== 'all' && stateOf(entry) !== filters.decision) return false
    if (!query) return true
    const shown = effectiveItem(entry)
    const haystack = [entry.id, item.question, shown.question, shown.reference_answer ?? '', shown.notes,
      ...shown.gold.map(g => g.note ?? ''), entry.review?.comment ?? ''].join(' ')
    return fold(haystack).includes(query)
  })
}

export const categoryLabel = (id: string): string => EVAL_CATEGORIES.find(c => c.id === id)?.label ?? id

/* ---------- Coincidencia literal y resaltado ---------- */

const escapeRegex = (text: string): string => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** Patrón de la referencia con cualquier espacio en blanco entre palabras; null si está vacía. */
export function literalPattern(reference: string | null | undefined): RegExp | null {
  const tokens = collapseSpaces(reference ?? '').split(' ').filter(Boolean)
  return tokens.length ? new RegExp(tokens.map(escapeRegex).join('\\s+'), 'g') : null
}

export type PageLookup = (document: string, page: number) => string | undefined

export interface LiteralCheck {
  /** literal: aparece tal cual; folded: solo sin tildes/mayúsculas; missing: no aparece; pending: faltan páginas por cargar; empty: sin referencia. */
  status: 'literal' | 'folded' | 'missing' | 'pending' | 'empty'
  document?: string
  page?: number
}

function findIn(pattern: RegExp, gold: readonly EvalGold[], lookup: PageLookup, transform: (text: string) => string) {
  for (const entry of gold) {
    for (const page of entry.pages) {
      const text = lookup(entry.document, page)
      if (text === undefined) continue
      pattern.lastIndex = 0
      if (pattern.test(transform(text))) return { document: entry.document, page }
    }
  }
  return null
}

/** Busca la referencia en las páginas de oro cargadas (normalizando espacios). */
export function literalCheck(reference: string | null | undefined, gold: readonly EvalGold[], lookup: PageLookup): LiteralCheck {
  const pattern = literalPattern(reference)
  if (pattern === null) return { status: 'empty' }
  const hit = findIn(pattern, gold, lookup, text => text)
  if (hit) return { status: 'literal', ...hit }
  const folded = literalPattern(fold(reference ?? ''))
  const soft = folded ? findIn(folded, gold, lookup, fold) : null
  if (soft) return { status: 'folded', ...soft }
  const unloaded = gold.some(entry => entry.pages.some(page => lookup(entry.document, page) === undefined))
  return { status: unloaded ? 'pending' : 'missing' }
}

const STOPWORDS = new Set(fold('para como sobre entre desde hasta cuando donde segun según tiene tener debe deben puede pueden será sera este esta estos estas ese esa esos esas cual cuales otro otra otros otras todo toda todos todas cada sido estar haber hace sean siendo ellos ellas también tambien porque aunque mismo misma dicho dicha pagina página articulo artículo numeral literal').split(' '))

/** Palabras (≥5 letras, sin vacías) y cifras de la referencia, o de las notas de oro si no hay referencia. */
export function highlightTerms(item: Pick<EvalRecord, 'reference_answer' | 'gold'>): string[] {
  const source = item.reference_answer ? item.reference_answer : item.gold.map(g => g.note ?? '').join(' ')
  const out = new Set<string>()
  for (const match of fold(source).matchAll(/[\p{L}\p{N}][\p{L}\p{N}.,$%]*[\p{L}\p{N}%]|\p{N}/gu)) {
    const term = match[0]
    if (/\p{N}/u.test(term)) out.add(term)
    else if (term.length >= 5 && !STOPWORDS.has(term)) out.add(term)
  }
  return [...out].sort((a, b) => b.length - a.length)
}

export interface Segment {
  text: string
  /** plain: sin marcar; term: palabra o cifra; literal: coincidencia literal de la referencia. */
  kind: 'plain' | 'term' | 'literal'
}

/** Parte `text` en segmentos marcados (sin HTML); `matches` cuenta los marcados. */
export function highlightSegments(text: string, terms: readonly string[], reference?: string | null): { segments: Segment[]; matches: number } {
  const ranges: [number, number, Segment['kind']][] = []
  const literal = literalPattern(reference)
  if (literal) {
    for (const m of text.matchAll(literal)) if (m[0]) ranges.push([m.index, m.index + m[0].length, 'literal'])
  }
  if (terms.length) {
    let folded = ''
    const map: [number, number][] = []
    let index = 0
    for (const char of text) {
      for (const unit of fold(char)) {
        folded += unit
        map.push([index, index + char.length])
      }
      index += char.length
    }
    const pattern = new RegExp(`(?<![\\p{L}\\p{N}])(?:${terms.map(escapeRegex).join('|')})(?![\\p{L}\\p{N}])`, 'gu')
    for (const m of folded.matchAll(pattern)) {
      if (!m[0]) continue
      const first = map[m.index]
      const last = map[m.index + m[0].length - 1]
      if (!first || !last) continue
      const [start, end] = [first[0], last[1]]
      if (!ranges.some(r => r[2] === 'literal' && start < r[1] && end > r[0])) ranges.push([start, end, 'term'])
    }
  }
  ranges.sort((a, b) => a[0] - b[0])
  const segments: Segment[] = []
  let position = 0
  let matches = 0
  for (const [start, end, kind] of ranges) {
    if (start < position) continue
    if (start > position) segments.push({ text: text.slice(position, start), kind: 'plain' })
    segments.push({ text: text.slice(start, end), kind })
    position = end
    matches += 1
  }
  if (position < text.length) segments.push({ text: text.slice(position), kind: 'plain' })
  return { segments, matches }
}

/* ---------- Páginas a mostrar ---------- */

export interface PageSlot {
  page: number
  gold: boolean
}

export interface PageGroup {
  document: string
  slots: PageSlot[]
}

/** Páginas de oro por documento más sus vecinas ±1 dentro de 1..page_count. */
export function pageGroups(gold: readonly EvalGold[], documents: EvalDocuments): PageGroup[] {
  const byDoc = new Map<string, Set<number>>()
  for (const entry of gold) {
    const set = byDoc.get(entry.document) ?? new Set<number>()
    for (const page of entry.pages) set.add(page)
    byDoc.set(entry.document, set)
  }
  const groups: PageGroup[] = []
  for (const [document, goldPages] of byDoc) {
    const count = documents[document]?.page_count ?? 0
    const all = new Set<number>()
    for (const page of goldPages) {
      for (const near of [page - 1, page, page + 1]) if (near >= 1 && near <= count) all.add(near)
    }
    const slots = [...all].sort((a, b) => a - b).map(page => ({ page, gold: goldPages.has(page) }))
    if (slots.length) groups.push({ document, slots })
  }
  return groups
}

/* ---------- Chat ---------- */

/** La cita toca alguna página de oro del mismo documento. */
export function citationHitsGold(citation: EvalCitation, gold: readonly EvalGold[]): boolean {
  if (citation.document === null || citation.page_start === null) return false
  const start = citation.page_start
  const end = citation.page_end ?? start
  return gold.some(g => g.document === citation.document && g.pages.some(page => page >= start && page <= end))
}

export interface Verdict {
  ok: boolean
  message: string
}

/** Resumen de la respuesta del chat frente al comportamiento y oro esperados. */
export function chatVerdict(chat: EvalSnapshot | null, item: Pick<EvalRecord, 'expected_behavior' | 'gold'>): Verdict {
  if (chat === null) return { ok: false, message: 'Sin respuesta del chat registrada.' }
  if (chat.status === 'answered') {
    if (item.expected_behavior === 'abstain') return { ok: false, message: 'Respondió, pero se esperaba abstención.' }
    return chat.citations.some(c => citationHitsGold(c, item.gold))
      ? { ok: true, message: 'Las citas tocan las páginas de oro.' }
      : { ok: false, message: 'Ninguna cita toca las páginas de oro.' }
  }
  if (chat.status === 'abstained') {
    return item.expected_behavior === 'abstain'
      ? { ok: true, message: 'Se abstuvo, como se espera.' }
      : { ok: false, message: 'Se abstuvo, pero se esperaba respuesta.' }
  }
  return { ok: false, message: `Chat no disponible${chat.http ? ` (HTTP ${chat.http})` : ''}.` }
}

/* ---------- Formulario de corrección ---------- */

export interface GoldDraft {
  document: string
  pages: string
  section: string
  note: string
}

export interface FixForm {
  question: string
  expected_behavior: EvalBehavior
  split: EvalSplit
  reference_answer: string
  notes: string
  gold: GoldDraft[]
}

export function formFromRecord(record: EvalRecord): FixForm {
  return {
    question: record.question,
    expected_behavior: record.expected_behavior === 'abstain' ? 'abstain' : 'answer',
    split: record.split === 'test' ? 'test' : 'dev',
    reference_answer: record.reference_answer ?? '',
    notes: record.notes,
    gold: record.gold.map(g => ({ document: g.document, pages: g.pages.join(', '), section: g.section ?? '', note: g.note ?? '' })),
  }
}

/** Páginas «1, 2-4» → [1,2,3,4] sin repetir; error en español si hay valores no válidos. */
export function parsePages(text: string, pageCount: number | undefined): { pages: number[]; error: string | null } {
  const pages: number[] = []
  for (const part of text.split(',').map(p => p.trim()).filter(Boolean)) {
    const range = /^(\d+)\s*-\s*(\d+)$/.exec(part)
    if (range) {
      const [from, to] = [Number(range[1]), Number(range[2])]
      if (to < from || to - from > 200) return { pages, error: `Rango inválido: ${part}.` }
      for (let page = from; page <= to; page += 1) pages.push(page)
    } else if (/^\d+$/.test(part)) {
      pages.push(Number(part))
    } else {
      return { pages, error: 'Solo números enteros separados por comas (o rangos como 3-5).' }
    }
  }
  const unique = [...new Set(pages)]
  if (pageCount === undefined) return { pages: unique, error: 'Documento desconocido.' }
  const bad = unique.filter(page => page < 1 || page > pageCount)
  return { pages: unique, error: bad.length ? `Fuera de 1..${pageCount}: ${bad.join(', ')}.` : null }
}

/** Copia con el orden de claves del dataset (omite claves ausentes). */
export function orderRecord(record: EvalRecord): EvalRecord {
  const source = record as unknown as Record<string, unknown>
  const out: Record<string, unknown> = {}
  for (const key of ITEM_ORDER) {
    if (!(key in source) || source[key] === undefined) continue
    out[key] = key === 'gold'
      ? record.gold.map(g => {
        const gs = g as unknown as Record<string, unknown>
        const og: Record<string, unknown> = {}
        for (const gk of GOLD_ORDER) if (gk in gs && gs[gk] !== undefined) og[gk] = gs[gk]
        return og
      })
      : structuredClone(source[key])
  }
  return out as unknown as EvalRecord
}

/** Aplica el formulario sobre el ítem original (conserva categoría, historial, flags, fuente). */
export function recordFromForm(form: FixForm, original: EvalRecord, documents: EvalDocuments): EvalRecord {
  const record: EvalRecord = {
    ...structuredClone(original),
    question: form.question.trim(),
    expected_behavior: form.expected_behavior,
    split: form.split,
    notes: form.notes,
    gold: form.gold.map(draft => {
      const gold: EvalGold = { document: draft.document, pages: parsePages(draft.pages, documents[draft.document]?.page_count).pages }
      gold.section = draft.section.trim() ? draft.section.trim() : null
      if (draft.note.trim()) gold.note = draft.note.trim()
      return gold
    }),
  }
  if (form.reference_answer.trim()) record.reference_answer = form.reference_answer
  else delete record.reference_answer
  if (form.expected_behavior !== 'abstain') delete record.expected_reason
  return orderRecord(record)
}

/** Reglas del esquema (espejo de dataset.py) más «abstain sin oro» (schema.md). */
export function validateRecord(record: EvalRecord, documents: EvalDocuments): string[] {
  const errors: string[] = []
  const question = record.question.trim()
  if (question.length < 1 || question.length > QUESTION_MAX) errors.push('La pregunta debe tener entre 1 y 500 caracteres.')
  if (!(EVAL_SPLITS as readonly string[]).includes(record.split)) errors.push('Split inválido.')
  if (!EVAL_CATEGORIES.some(c => c.id === record.category)) errors.push('Categoría inválida.')
  if (!(EVAL_BEHAVIORS as readonly string[]).includes(record.expected_behavior)) errors.push('Comportamiento esperado inválido.')
  if (record.expected_behavior === 'answer' && record.gold.length === 0) errors.push('Un ítem «answer» requiere al menos una entrada de oro.')
  if (record.expected_behavior === 'abstain' && record.gold.length > 0) errors.push('Un ítem «abstain» debe tener el oro vacío.')
  if (record.source === 'draft_from_corpus' && record.validated) errors.push('Un borrador no puede estar validado.')
  if (record.category === 'follow_up' && !(record.history?.length)) errors.push('Un seguimiento requiere historial.')
  if (record.reference_answer !== undefined && !record.reference_answer) errors.push('La respuesta de referencia no puede estar vacía.')
  if (record.expected_reason !== undefined && record.expected_behavior !== 'abstain') errors.push('expected_reason solo aplica a ítems «abstain».')
  const blocked = (record.flags ?? []).includes('blocked_by_missing_ocr')
  record.gold.forEach((gold, index) => {
    const count = documents[gold.document]?.page_count
    if (count === undefined) errors.push(`Oro ${index + 1}: documento desconocido.`)
    else if (gold.pages.some(page => !Number.isInteger(page) || page < 1 || page > count)) errors.push(`Oro ${index + 1}: páginas fuera de 1..${count}.`)
    if (gold.pages.length === 0 && !blocked) errors.push(`Oro ${index + 1}: indica al menos una página.`)
  })
  return errors
}

/** Errores del formulario: páginas mal escritas más las reglas del ítem resultante. */
export function validateForm(form: FixForm, original: EvalRecord, documents: EvalDocuments): string[] {
  const errors: string[] = []
  form.gold.forEach((draft, index) => {
    const { error } = parsePages(draft.pages, documents[draft.document]?.page_count)
    if (error) errors.push(`Oro ${index + 1}: ${error}`)
  })
  return [...new Set([...errors, ...validateRecord(recordFromForm(form, original, documents), documents)])]
}

/* ---------- Atajos de teclado ---------- */

export type KeyAction = 'next' | 'prev' | Decision

export interface KeyInput {
  key: string
  ctrlKey?: boolean
  metaKey?: boolean
  altKey?: boolean
  repeat?: boolean
  isComposing?: boolean
  /** El formulario de corrección está abierto (se está editando). */
  editing?: boolean
  target?: { tagName?: string; isContentEditable?: boolean; closest?: (selector: string) => unknown } | null
}

const TYPING_TAGS = new Set(['INPUT', 'TEXTAREA', 'SELECT'])

const SKIP_ANCESTORS = '[role="dialog"],[role="listbox"],[role="combobox"],[contenteditable=""],[contenteditable="true"]'

/** j/k navegan, 1/2/3 fijan la decisión; nada mientras se edita, repite, compone o en controles. */
export function keyAction(event: KeyInput): KeyAction | null {
  if (event.ctrlKey || event.metaKey || event.altKey) return null
  if (event.repeat || event.isComposing || event.editing) return null
  const target = event.target
  if (typeof target?.closest === 'function' && target.closest(SKIP_ANCESTORS)) return null
  if (target && (target.isContentEditable || TYPING_TAGS.has((target.tagName ?? '').toUpperCase()))) return null
  switch (event.key) {
    case 'j': return 'next'
    case 'k': return 'prev'
    case '1': return 'correct'
    case '2': return 'fix'
    case '3': return 'discard'
    default: return null
  }
}

/** Id vecino dentro de la vista filtrada (se queda en los extremos). */
export function neighborId(ids: readonly string[], current: string | null, delta: number): string | null {
  if (ids.length === 0) return null
  const index = current === null ? -1 : ids.indexOf(current)
  if (index < 0) return ids[0] ?? null
  return ids[Math.max(0, Math.min(ids.length - 1, index + delta))] ?? null
}
