import { computed, shallowRef } from 'vue'
import { createEvalAdminApi, type EvalAdminApi, type ReviewInput } from '../services/evalAdminApi'
import { createAdminApi, type AdminApi } from '../services/adminApi'
import {
  COMMENT_MAX, DEFAULT_FILTERS, countStates, filterEntries, neighborId, validateRecord,
  type Decision, type EvalDocuments, type EvalEntry, type EvalFilters, type EvalRecord, type EvalReview,
} from '../lib/evaluation'
import { describeWith } from './useInsights'
import type { ActionResult } from '../types'
import type { AdminSession } from './useAdminSession'

export interface EvalReviewOptions {
  session: Pick<AdminSession, 'getToken' | 'signOut'>
  api?: EvalAdminApi
  /** Solo se usa `getPage` (texto de página de la versión publicada). */
  pagesApi?: Pick<AdminApi, 'getPage'>
  now?: () => string
}

export type PageState =
  | { state: 'loading' }
  | { state: 'ok'; text: string }
  | { state: 'error'; message: string }

/** Revisión del dataset de evaluación: lista, filtros, decisiones optimistas y texto de páginas. */
export function useEvalReview({ session, api, pagesApi, now = () => new Date().toISOString() }: EvalReviewOptions) {
  const client = api ?? createEvalAdminApi({ getToken: session.getToken })
  const pages = pagesApi ?? createAdminApi({ getToken: session.getToken })
  const describe = describeWith(session)
  const entries = shallowRef<EvalEntry[]>([])
  const documents = shallowRef<EvalDocuments>({})
  const loaded = shallowRef(false)
  const loading = shallowRef(false)
  const error = shallowRef<string | null>(null)
  const filters = shallowRef<EvalFilters>({ ...DEFAULT_FILTERS })
  const selectedId = shallowRef<string | null>(null)
  const busy = shallowRef<Readonly<Record<string, string>>>({})
  const pageCache = shallowRef<Readonly<Record<string, PageState>>>({})
  const announcement = shallowRef('')
  const skipped = shallowRef(0)

  const counts = computed(() => countStates(entries.value))
  const visible = computed(() => filterEntries(entries.value, filters.value))
  const selected = computed(() => entries.value.find(entry => entry.id === selectedId.value) ?? null)

  async function load(): Promise<boolean> {
    loading.value = true
    error.value = null
    try {
      const result = await client.items()
      entries.value = result.entries
      documents.value = result.documents
      skipped.value = result.skipped
      loaded.value = true
      if (selectedId.value === null || !result.entries.some(e => e.id === selectedId.value)) {
        selectedId.value = result.entries[0]?.id ?? null
      }
      return true
    } catch (err) {
      error.value = describe(err, 'No se pudo cargar el dataset de evaluación.')
      return false
    } finally {
      loading.value = false
    }
  }

  function setFilters(patch: Partial<EvalFilters>): void {
    filters.value = { ...filters.value, ...patch }
    const ids = visible.value.map(entry => entry.id)
    if (selectedId.value === null || !ids.includes(selectedId.value)) selectedId.value = ids[0] ?? selectedId.value
  }

  const select = (id: string): void => { selectedId.value = id }

  /** j/k: siguiente o anterior dentro de la vista filtrada. */
  function move(delta: number): string | null {
    const next = neighborId(visible.value.map(entry => entry.id), selectedId.value, delta)
    if (next !== null) selectedId.value = next
    return next
  }

  function setBusy(id: string, value: string | null): void {
    const { [id]: _removed, ...rest } = busy.value
    void _removed
    busy.value = value === null ? rest : { ...rest, [id]: value }
  }

  function replaceReview(id: string, review: EvalReview | null): void {
    entries.value = entries.value.map(entry => (entry.id === id ? { ...entry, review } : entry))
  }

  function finish(ok: boolean, message: string): ActionResult {
    announcement.value = message
    return { ok, message }
  }

  /** Guardado optimista (POST): aplica la decisión, la envía y la revierte si falla. */
  async function save(id: string, decision: Decision, editedItem: EvalRecord | null, comment: string | null): Promise<ActionResult> {
    const entry = entries.value.find(e => e.id === id)
    if (!entry) return { ok: false, message: 'El ítem ya no existe.' }
    if (busy.value[id] !== undefined) return { ok: false, message: 'Ya se está guardando este ítem.' }
    const cleanComment = comment === null || comment.trim() === '' ? null : comment
    if (cleanComment !== null && cleanComment.length > COMMENT_MAX) {
      return { ok: false, message: `El comentario admite hasta ${COMMENT_MAX} caracteres.` }
    }
    if (decision === 'fix') {
      if (editedItem === null) return { ok: false, message: 'Falta el ítem corregido.' }
      const problems = validateRecord(editedItem, documents.value)
      if (problems.length) return { ok: false, message: problems[0] ?? 'Corrección inválida.' }
      if (editedItem.id !== id) return { ok: false, message: 'El ítem corregido debe conservar su id.' }
    }
    const before = entries.value
    const stamp = now()
    replaceReview(id, {
      decision,
      edited_item: decision === 'fix' ? editedItem : null,
      comment: cleanComment,
      reviewed_at: stamp,
      updated_at: stamp,
    })
    setBusy(id, 'Guardar')
    const body: ReviewInput = { decision, edited_item: decision === 'fix' ? editedItem : null, comment: cleanComment }
    try {
      const review = await client.saveReview(id, body)
      replaceReview(id, review)
      return finish(true, `${id}: ${decision === 'correct' ? 'marcada como correcta' : decision === 'fix' ? 'corrección guardada' : 'descartada'}.`)
    } catch (err) {
      entries.value = before
      return finish(false, describe(err, 'No se pudo guardar la revisión.'))
    } finally {
      setBusy(id, null)
    }
  }

  /** DELETE optimista: el ítem vuelve a pendiente. */
  async function clear(id: string): Promise<ActionResult> {
    const entry = entries.value.find(e => e.id === id)
    if (!entry || entry.review === null) return { ok: true, message: 'Sin cambios.' }
    if (busy.value[id] !== undefined) return { ok: false, message: 'Ya se está guardando este ítem.' }
    const before = entries.value
    replaceReview(id, null)
    setBusy(id, 'Quitar')
    try {
      await client.clearReview(id)
      return finish(true, `${id}: vuelve a pendiente.`)
    } catch (err) {
      entries.value = before
      return finish(false, describe(err, 'No se pudo quitar la decisión.'))
    } finally {
      setBusy(id, null)
    }
  }

  /** Correcta/Descartar: alterna (pulsar la decisión actual la quita). */
  async function toggle(id: string, decision: Exclude<Decision, 'fix'>, comment: string | null): Promise<ActionResult> {
    const entry = entries.value.find(e => e.id === id)
    if (!entry) return { ok: false, message: 'El ítem ya no existe.' }
    if (entry.review?.decision === decision) return clear(id)
    return save(id, decision, null, comment)
  }

  /** Atajos de teclado: fija la decisión; repetirla no la quita (eso es del botón). */
  async function setDecision(id: string, decision: Exclude<Decision, 'fix'>, comment: string | null): Promise<ActionResult> {
    const entry = entries.value.find(e => e.id === id)
    if (!entry) return { ok: false, message: 'El ítem ya no existe.' }
    if (entry.review?.decision === decision) return { ok: true, message: `${id}: ya estaba marcado.` }
    return save(id, decision, null, comment)
  }

  /** Guarda solo el comentario de una revisión existente (misma decisión). */
  async function saveComment(id: string, comment: string): Promise<ActionResult> {
    const review = entries.value.find(e => e.id === id)?.review
    if (!review) return { ok: false, message: 'Elige primero una decisión: el comentario se guarda con ella.' }
    return save(id, review.decision, review.edited_item, comment)
  }

  const pageKey = (versionId: string, page: number): string => `${versionId}:${page}`

  /** Texto de una página (por clave del dataset); se pide una vez y se guarda en caché. */
  async function loadPage(document: string, page: number): Promise<void> {
    const versionId = documents.value[document]?.version_id
    if (!versionId) return
    const key = pageKey(versionId, page)
    const current = pageCache.value[key]
    if (current && current.state !== 'error') return
    pageCache.value = { ...pageCache.value, [key]: { state: 'loading' } }
    try {
      const result = await pages.getPage(versionId, page)
      pageCache.value = { ...pageCache.value, [key]: { state: 'ok', text: result.text } }
    } catch (err) {
      pageCache.value = { ...pageCache.value, [key]: { state: 'error', message: describe(err, 'No se pudo cargar la página.') } }
    }
  }

  function pageState(document: string, page: number): PageState | 'no_version' | undefined {
    const versionId = documents.value[document]?.version_id
    if (!versionId) return 'no_version'
    return pageCache.value[pageKey(versionId, page)]
  }

  /** Texto ya cargado (para la comprobación literal); undefined si no está. */
  function pageText(document: string, page: number): string | undefined {
    const state = pageState(document, page)
    return typeof state === 'object' && state.state === 'ok' ? state.text : undefined
  }

  const exporting = shallowRef(false)
  async function exportJsonl(): Promise<{ ok: true; text: string } | { ok: false; message: string }> {
    exporting.value = true
    try {
      return { ok: true, text: await client.exportJsonl() }
    } catch (err) {
      return { ok: false, message: describe(err, 'No se pudo exportar el dataset.') }
    } finally {
      exporting.value = false
    }
  }

  return {
    client, entries, documents, loaded, loading, error, filters, selectedId, selected, visible, counts, busy, announcement, exporting, skipped,
    load, setFilters, select, move, save, clear, toggle, setDecision, saveComment, loadPage, pageState, pageText, exportJsonl,
  }
}

export type UseEvalReview = ReturnType<typeof useEvalReview>
