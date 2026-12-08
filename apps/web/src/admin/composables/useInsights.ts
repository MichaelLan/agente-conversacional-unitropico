import { shallowRef } from 'vue'
import { AdminApiError } from '../services/adminApi'
import { createInsightsApi, type InsightsApi } from '../services/insightsApi'
import { faqErrorMessage } from '../lib/faq'
import type { ActionResult } from '../types'
import type {
  AnalyticsDays, AnalyticsSummary, Interaction, MaintenanceRun, QuestionGroup, RatingFilter,
} from '../insights-types'
import type { AdminSession } from './useAdminSession'

export interface InsightsOptions {
  session: Pick<AdminSession, 'getToken' | 'signOut'>
  api?: InsightsApi
}

/** 401/503-deshabilitado devuelven al acceso; devuelve el mensaje a mostrar. */
export function describeWith(session: Pick<AdminSession, 'signOut'>) {
  return (error: unknown, fallback: string): string => {
    if (error instanceof AdminApiError) {
      if (error.kind === 'unauthorized' || error.kind === 'disabled') {
        session.signOut(error.message)
        return error.message
      }
      if (error.status === 409) return faqErrorMessage(error.code, error.message)
      return error.message
    }
    return fallback
  }
}

export const TOP_LIMIT = 10

/** Analítica: resumen, preguntas frecuentes, vacíos de contenido y recálculo. */
export function useInsights({ session, api }: InsightsOptions) {
  const client = api ?? createInsightsApi({ getToken: session.getToken })
  const describe = describeWith(session)
  const days = shallowRef<AnalyticsDays>(30)
  const summary = shallowRef<AnalyticsSummary | null>(null)
  const topQuestions = shallowRef<QuestionGroup[]>([])
  const gaps = shallowRef<QuestionGroup[]>([])
  const loading = shallowRef(false)
  const error = shallowRef<string | null>(null)
  const recomputing = shallowRef(false)
  const announcement = shallowRef('')
  let generation = 0

  async function load(): Promise<boolean> {
    const mine = ++generation
    loading.value = true
    error.value = null
    const window = days.value
    try {
      const [s, top, gap] = await Promise.all([
        client.summary(window),
        client.questions({ days: window, status: 'all', sort: 'count', limit: TOP_LIMIT }),
        client.questions({ days: window, status: 'abstained', sort: 'count', limit: TOP_LIMIT }),
      ])
      if (mine !== generation) return false
      summary.value = s
      topQuestions.value = top.groups
      gaps.value = gap.groups
      announcement.value = `Analítica de los últimos ${window} días cargada.`
      return true
    } catch (err) {
      if (mine !== generation) return false
      error.value = describe(err, 'No se pudo cargar la analítica.')
      return false
    } finally {
      if (mine === generation) loading.value = false
    }
  }

  function setDays(value: AnalyticsDays): Promise<boolean> {
    days.value = value
    return load()
  }

  async function recompute(): Promise<ActionResult & { run: MaintenanceRun | null }> {
    if (recomputing.value) return { ok: false, message: 'Ya hay un recálculo en curso.', run: null }
    recomputing.value = true
    try {
      const run = await client.recompute()
      const message = run.status === 'failed'
        ? `El recálculo falló: ${run.error_code ?? 'error desconocido'}.`
        : 'Recálculo completado: preguntas frecuentes y métricas actualizadas.'
      announcement.value = message
      if (summary.value) summary.value = { ...summary.value, last_run: run }
      void load()
      return { ok: run.status !== 'failed', message, run }
    } catch (err) {
      const message = describe(err, 'No se pudo ejecutar el recálculo.')
      announcement.value = message
      return { ok: false, message, run: null }
    } finally {
      recomputing.value = false
    }
  }

  return { client, days, summary, topQuestions, gaps, loading, error, recomputing, announcement, load, setDays, recompute }
}

export type UseInsights = ReturnType<typeof useInsights>

export const FEEDBACK_PAGE = 25

/** Comentarios: interacciones con valoración, búsqueda, paginación y supresión. */
export function useFeedback({ session, api }: InsightsOptions) {
  const client = api ?? createInsightsApi({ getToken: session.getToken })
  const describe = describeWith(session)
  const days = shallowRef<AnalyticsDays>(30)
  const rating = shallowRef<RatingFilter>('down')
  const q = shallowRef('')
  const items = shallowRef<Interaction[]>([])
  const nextCursor = shallowRef<string | null>(null)
  const loaded = shallowRef(false)
  const loading = shallowRef(false)
  const loadingMore = shallowRef(false)
  const error = shallowRef<string | null>(null)
  const deleting = shallowRef<string | null>(null)
  const announcement = shallowRef('')
  let generation = 0

  async function load(): Promise<boolean> {
    const mine = ++generation
    loading.value = true
    error.value = null
    try {
      const page = await client.interactions({ days: days.value, rating: rating.value, q: q.value, limit: FEEDBACK_PAGE })
      if (mine !== generation) return false
      items.value = page.items
      nextCursor.value = page.next_cursor
      loaded.value = true
      announcement.value = `${page.items.length} registros cargados.`
      return true
    } catch (err) {
      if (mine !== generation) return false
      error.value = describe(err, 'No se pudieron cargar los comentarios.')
      return false
    } finally {
      if (mine === generation) loading.value = false
    }
  }

  async function loadMore(): Promise<void> {
    if (nextCursor.value === null || loadingMore.value || loading.value) return
    const mine = generation
    loadingMore.value = true
    try {
      const page = await client.interactions({ days: days.value, rating: rating.value, q: q.value, limit: FEEDBACK_PAGE, cursor: nextCursor.value })
      if (mine !== generation) return
      const seen = new Set(items.value.map(item => item.id))
      items.value = [...items.value, ...page.items.filter(item => !seen.has(item.id))]
      nextCursor.value = page.next_cursor
    } catch (err) {
      error.value = describe(err, 'No se pudieron cargar más registros.')
    } finally {
      loadingMore.value = false
    }
  }

  /** Supresión por solicitud del titular (Habeas Data): borra la pregunta y su valoración. */
  async function remove(id: string): Promise<ActionResult> {
    if (deleting.value !== null) return { ok: false, message: 'Ya hay una eliminación en curso.' }
    deleting.value = id
    try {
      await client.deleteInteraction(id)
      items.value = items.value.filter(item => item.id !== id)
      const message = 'Registro eliminado junto con su valoración.'
      announcement.value = message
      return { ok: true, message }
    } catch (err) {
      const message = err instanceof AdminApiError && err.status === 404
        ? 'No existe un registro con ese identificador (puede que ya se haya eliminado).'
        : describe(err, 'No se pudo eliminar el registro.')
      announcement.value = message
      return { ok: false, message }
    } finally {
      deleting.value = null
    }
  }

  return { client, days, rating, q, items, nextCursor, loaded, loading, loadingMore, error, deleting, announcement, load, loadMore, remove }
}

export type UseFeedback = ReturnType<typeof useFeedback>
