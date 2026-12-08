import { computed, shallowRef } from 'vue'
import { createFaqAdminApi, type FaqAdminApi } from '../services/faqAdminApi'
import {
  ACTION_LABELS, applyPatch, canDelete, countByStatus, movePatches, patchFor, replaceEntry, sortPublic, validateQuestion,
  NOT_DELETABLE_MESSAGE, type FaqAction,
} from '../lib/faq'
import { describeWith } from './useInsights'
import type { ActionResult } from '../types'
import type { FaqEntry, FaqPatch, FaqStatus, PublicFaq } from '../faq-types'
import type { AdminSession } from './useAdminSession'

export interface FaqCurationOptions {
  session: Pick<AdminSession, 'getToken' | 'signOut'>
  api?: FaqAdminApi
}

/** Curación de preguntas frecuentes con actualización optimista y reversión. */
export function useFaqCuration({ session, api }: FaqCurationOptions) {
  const client = api ?? createFaqAdminApi({ getToken: session.getToken })
  const describe = describeWith(session)
  const entries = shallowRef<FaqEntry[]>([])
  const publishMode = shallowRef<'auto' | 'review'>('auto')
  const loaded = shallowRef(false)
  const loading = shallowRef(false)
  const error = shallowRef<string | null>(null)
  const busy = shallowRef<Readonly<Record<string, string>>>({})
  const recomputing = shallowRef(false)
  const preview = shallowRef<PublicFaq | null>(null)
  const previewError = shallowRef<string | null>(null)
  const announcement = shallowRef('')

  const counts = computed(() => countByStatus(entries.value))
  const byStatus = (status: FaqStatus): FaqEntry[] => sortPublic(entries.value.filter(entry => entry.status === status))

  async function load(): Promise<boolean> {
    loading.value = true
    error.value = null
    try {
      const result = await client.list('all')
      entries.value = result.entries
      publishMode.value = result.publishMode
      loaded.value = true
      return true
    } catch (err) {
      error.value = describe(err, 'No se pudieron cargar las preguntas frecuentes.')
      return false
    } finally {
      loading.value = false
    }
  }

  /** Vista previa pública independiente: su fallo no bloquea la curación. */
  async function loadPreview(): Promise<void> {
    previewError.value = null
    try {
      preview.value = await client.publicFaq()
    } catch (err) {
      previewError.value = describe(err, 'No se pudo leer la lista pública.')
    }
  }

  function setBusy(id: string, value: string | null): void {
    const { [id]: _removed, ...rest } = busy.value
    void _removed
    busy.value = value === null ? rest : { ...rest, [id]: value }
  }

  function finish(ok: boolean, message: string): ActionResult {
    announcement.value = message
    return { ok, message }
  }

  /** PATCH optimista: aplica el cambio, lo envía y lo revierte si falla. */
  async function patch(id: string, body: FaqPatch, label: string): Promise<ActionResult> {
    if (busy.value[id] !== undefined) return { ok: false, message: 'Ya hay una acción en curso para esta pregunta.' }
    const before = entries.value
    entries.value = applyPatch(before, id, body)
    setBusy(id, label)
    try {
      const updated = await client.patch(id, body)
      entries.value = replaceEntry(entries.value, updated)
      return finish(true, `${label}: cambio guardado.`)
    } catch (err) {
      entries.value = before
      return finish(false, describe(err, `No se pudo completar «${label}».`))
    } finally {
      setBusy(id, null)
    }
  }

  const act = (entry: FaqEntry, action: FaqAction): Promise<ActionResult> =>
    patch(entry.id, patchFor(action), ACTION_LABELS[action])

  async function editQuestion(entry: FaqEntry, text: string): Promise<ActionResult> {
    const check = validateQuestion(text)
    if (!check.ok) return { ok: false, message: check.message }
    if (check.value === entry.question) return { ok: true, message: 'Sin cambios.' }
    return patch(entry.id, { question: check.value }, 'Editar texto')
  }

  const setCategory = (entry: FaqEntry, category: string): Promise<ActionResult> =>
    patch(entry.id, { category }, 'Cambiar categoría')

  /** Sube/baja dentro de la lista de su estado; renumera posiciones en lote. */
  async function move(entry: FaqEntry, direction: -1 | 1): Promise<ActionResult> {
    const patches = movePatches(byStatus(entry.status), entry.id, direction)
    if (patches.length === 0) return { ok: false, message: 'No se puede mover más.' }
    if (patches.some(p => busy.value[p.id] !== undefined)) return { ok: false, message: 'Espera a que termine la acción en curso.' }
    const before = entries.value
    let next = before
    for (const p of patches) next = applyPatch(next, p.id, { position: p.position })
    entries.value = next
    for (const p of patches) setBusy(p.id, 'Mover')
    try {
      for (const p of patches) entries.value = replaceEntry(entries.value, await client.patch(p.id, { position: p.position }))
      return finish(true, 'Orden actualizado.')
    } catch (err) {
      entries.value = before
      void load()
      return finish(false, describe(err, 'No se pudo cambiar el orden.'))
    } finally {
      for (const p of patches) setBusy(p.id, null)
    }
  }

  async function merge(source: FaqEntry, intoId: string): Promise<ActionResult> {
    if (source.id === intoId) return { ok: false, message: 'Elige otra pregunta como destino.' }
    if (busy.value[source.id] !== undefined || busy.value[intoId] !== undefined) {
      return { ok: false, message: 'Espera a que termine la acción en curso.' }
    }
    setBusy(source.id, 'Fusionar')
    setBusy(intoId, 'Fusionar')
    try {
      const target = await client.merge(source.id, intoId)
      entries.value = replaceEntry(entries.value, target)
      await load()
      return finish(true, 'Preguntas fusionadas: la de origen quedó oculta.')
    } catch (err) {
      return finish(false, describe(err, 'No se pudieron fusionar las preguntas.'))
    } finally {
      setBusy(source.id, null)
      setBusy(intoId, null)
    }
  }

  async function remove(entry: FaqEntry): Promise<ActionResult> {
    if (!canDelete(entry)) return { ok: false, message: NOT_DELETABLE_MESSAGE }
    if (busy.value[entry.id] !== undefined) return { ok: false, message: 'Ya hay una acción en curso para esta pregunta.' }
    setBusy(entry.id, 'Eliminar')
    try {
      await client.remove(entry.id)
      entries.value = entries.value.filter(item => item.id !== entry.id)
      return finish(true, 'Pregunta manual eliminada.')
    } catch (err) {
      return finish(false, describe(err, 'No se pudo eliminar la pregunta.'))
    } finally {
      setBusy(entry.id, null)
    }
  }

  const creating = shallowRef(false)
  async function create(text: string, category: string, pinned = false): Promise<ActionResult> {
    const check = validateQuestion(text)
    if (!check.ok) return { ok: false, message: check.message }
    if (creating.value) return { ok: false, message: 'Ya se está guardando una pregunta.' }
    creating.value = true
    try {
      const entry = await client.create({ question: check.value, category, pinned })
      entries.value = replaceEntry(entries.value, entry)
      return finish(true, 'Pregunta manual publicada.')
    } catch (err) {
      return finish(false, describe(err, 'No se pudo crear la pregunta.'))
    } finally {
      creating.value = false
    }
  }

  async function recompute(): Promise<ActionResult> {
    if (recomputing.value) return { ok: false, message: 'Ya hay un recálculo en curso.' }
    recomputing.value = true
    try {
      const run = await client.recompute()
      await Promise.all([load(), loadPreview()])
      return run.status === 'failed'
        ? finish(false, `El recálculo falló: ${run.error_code ?? 'error desconocido'}.`)
        : finish(true, 'Recálculo completado.')
    } catch (err) {
      return finish(false, describe(err, 'No se pudo ejecutar el recálculo.'))
    } finally {
      recomputing.value = false
    }
  }

  return {
    client, entries, publishMode, loaded, loading, error, busy, counts, recomputing, creating, preview, previewError, announcement,
    byStatus, load, loadPreview, act, editQuestion, setCategory, move, merge, remove, create, recompute,
  }
}

export type UseFaqCuration = ReturnType<typeof useFaqCuration>
