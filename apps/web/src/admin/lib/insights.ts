/** Lógica pura de la analítica: formatos, etiquetas y geometría del gráfico diario. */
import type { AnalyticsTotals, DailyPoint, MaintenanceRun } from '../insights-types'

const COUNT_FORMAT = new Intl.NumberFormat('es-CO')
const DECIMAL_FORMAT = new Intl.NumberFormat('es-CO', { maximumFractionDigits: 1 })

/** num/den, o null si el denominador es 0 (o falta). */
export function ratio(num: number, den: number): number | null {
  return den > 0 ? num / den : null
}

/** Tasa 0..1 → «42 %»; null → «—». Sin decimales salvo valores menores de 10 %. */
export function formatPercent(rate: number | null): string {
  if (rate === null || !Number.isFinite(rate)) return '—'
  const pct = Math.min(1, Math.max(0, rate)) * 100
  const text = pct > 0 && pct < 10 ? DECIMAL_FORMAT.format(pct) : COUNT_FORMAT.format(Math.round(pct))
  return `${text} %`
}

export const formatCount = (value: number | null): string => (value === null ? '—' : COUNT_FORMAT.format(value))

/** Milisegundos legibles: «850 ms», «2,4 s». */
export function formatMs(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms)) return '—'
  if (ms < 1000) return `${Math.round(ms)} ms`
  return `${DECIMAL_FORMAT.format(ms / 1000)} s`
}

export interface Rates {
  answered: number | null
  abstained: number | null
  unavailable: number | null
  satisfaction: number | null
  feedbackShare: number | null
}

/** Pista del KPI «Sin respuesta»: abstenciones de contenido (sin saludos), coherente con su tasa. */
export function abstainedHint(totals: AnalyticsTotals): string {
  const content = Math.max(0, totals.abstained - totals.small_talk)
  return totals.small_talk > 0
    ? `${formatCount(content)} abstenciones (sin contar ${formatCount(totals.small_talk)} saludos)`
    : `${formatCount(content)} abstenciones`
}

/** Tasas de los KPI; se recalculan desde los conteos si el servidor no las envía. */
export function rates(totals: AnalyticsTotals): Rates {
  const q = totals.questions
  // Igual que el servidor: los saludos (small_talk) no cuentan como preguntas de contenido.
  const content = Math.max(0, q - totals.small_talk)
  const votes = totals.feedback_up + totals.feedback_down
  return {
    answered: ratio(totals.answered, content),
    abstained: totals.abstention_rate ?? ratio(Math.max(0, totals.abstained - totals.small_talk), content),
    unavailable: totals.unavailable_rate ?? ratio(totals.unavailable, q),
    satisfaction: totals.satisfaction_rate ?? ratio(totals.feedback_up, votes),
    feedbackShare: ratio(votes, q),
  }
}

export const REASON_LABELS: Readonly<Record<string, string>> = {
  no_evidence: 'Sin evidencia en los documentos',
  model_abstained: 'El modelo no pudo responder con citas',
  invalid_output: 'Respuesta inválida del modelo',
  invalid_citation: 'Citas inválidas',
  stale_source: 'Fuente desactualizada',
  out_of_scope: 'Fuera del alcance',
  small_talk: 'Saludo o conversación',
  http_503: 'Servicio de respuestas no disponible (503)',
  TimeoutError: 'Tiempo de espera agotado',
}

export const reasonLabel = (reason: string | null): string =>
  reason === null ? 'Sin motivo' : REASON_LABELS[reason] ?? reason

export const FEEDBACK_REASON_LABELS: Readonly<Record<string, string>> = {
  incorrect: 'Incorrecta',
  incomplete: 'Incompleta',
  not_relevant: 'No responde a la pregunta',
  outdated: 'Desactualizada',
  unclear: 'Poco clara',
  other: 'Otro motivo',
}

export const feedbackReasonLabel = (reason: string | null): string =>
  reason === null ? 'Sin motivo' : FEEDBACK_REASON_LABELS[reason] ?? reason

export const INTERACTION_STATUS_LABELS: Readonly<Record<string, string>> = {
  answered: 'Respondida',
  abstained: 'Sin respuesta',
  unavailable: 'Servicio no disponible',
  upstream_invalid: 'Error del servicio',
}

export const interactionStatusLabel = (status: string): string => INTERACTION_STATUS_LABELS[status] ?? status

export const SOURCE_LABELS: Readonly<Record<string, string>> = {
  typed: 'Escrita',
  faq: 'Pregunta frecuente',
  suggestion: 'Sugerencia',
  retry: 'Reintento',
}

const MONTHS = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic']

/** «2026-12-07» → «7 dic». */
export function formatDay(date: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(date)
  if (!match) return date
  return `${Number(match[3])} ${MONTHS[Number(match[2]) - 1] ?? match[2]}`
}

const DAY_MS = 86_400_000

function addDays(date: string, delta: number): string {
  return new Date(Date.parse(`${date}T00:00:00Z`) + delta * DAY_MS).toISOString().slice(0, 10)
}

/**
 * Serie continua de `days` días (UTC) que termina en `endDate`: los días sin
 * preguntas (que el SQL no devuelve) aparecen con ceros.
 */
export function fillDays(daily: readonly DailyPoint[], days: number, endDate: string): DailyPoint[] {
  const byDate = new Map(daily.map(point => [point.date.slice(0, 10), point]))
  const out: DailyPoint[] = []
  for (let offset = days - 1; offset >= 0; offset -= 1) {
    const date = addDays(endDate, -offset)
    out.push(byDate.get(date) ?? { date, questions: 0, answered: 0, abstained: 0, unavailable: 0 })
  }
  return out
}

/** Máximo «redondo» para el eje (1, 2, 5 × 10^n) y sus marcas. */
export function niceScale(max: number, tickCount = 4): { max: number; ticks: number[] } {
  if (max <= 0) return { max: 1, ticks: [0, 1] }
  const rough = max / tickCount
  const magnitude = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 5, 10].map(f => f * magnitude).find(s => s >= rough) ?? 10 * magnitude
  const stepInt = Math.max(1, Math.round(step))
  const top = Math.ceil(max / stepInt) * stepInt
  const ticks: number[] = []
  for (let value = 0; value <= top; value += stepInt) ticks.push(value)
  return { max: top, ticks }
}

export const SERIES = [
  { key: 'answered', label: 'Respondidas' },
  { key: 'abstained', label: 'Sin respuesta' },
  { key: 'unavailable', label: 'No disponible' },
] as const
export type SeriesKey = (typeof SERIES)[number]['key']

export interface BarSegment { key: SeriesKey; value: number; y: number; height: number }
export interface Bar { date: string; x: number; width: number; total: number; segments: BarSegment[] }

export interface BarLayout {
  bars: Bar[]
  ticks: { value: number; y: number }[]
  plot: { left: number; top: number; width: number; height: number }
}

/**
 * Barras apiladas (respondidas abajo). Separación de 2 px entre segmentos y
 * entre barras; los segmentos de altura 0 se omiten.
 */
export function layoutBars(
  points: readonly DailyPoint[],
  { width, height, left = 32, top = 8, bottom = 22, gap = 2 }: { width: number; height: number; left?: number; top?: number; bottom?: number; gap?: number },
): BarLayout {
  const plot = { left, top, width: Math.max(1, width - left), height: Math.max(1, height - top - bottom) }
  const scale = niceScale(Math.max(0, ...points.map(p => p.answered + p.abstained + p.unavailable)))
  const slot = points.length > 0 ? plot.width / points.length : plot.width
  const barWidth = Math.max(1, slot - gap)
  const toY = (value: number): number => plot.top + plot.height - (value / scale.max) * plot.height
  const bars = points.map((point, index) => {
    let base = 0
    const segments: BarSegment[] = []
    for (const { key } of SERIES) {
      const value = point[key]
      if (value <= 0) continue
      const yTop = toY(base + value)
      const yBottom = toY(base)
      // El hueco de 2 px separa segmentos apilados (salvo el inferior, que toca la base).
      const inset = base > 0 ? gap : 0
      segments.push({ key, value, y: yTop, height: Math.max(0.5, yBottom - yTop - inset) })
      base += value
    }
    return { date: point.date, x: plot.left + index * slot + gap / 2, width: barWidth, total: base, segments }
  })
  return { bars, ticks: scale.ticks.map(value => ({ value, y: toY(value) })), plot }
}

/** Descripción textual del gráfico para `aria-label`. */
export function describeDaily(points: readonly DailyPoint[]): string {
  const total = points.reduce((sum, p) => sum + p.questions, 0)
  if (total === 0) return 'Preguntas por día: sin preguntas en el periodo.'
  const peak = points.reduce((best, p) => (p.questions > best.questions ? p : best))
  return `Preguntas por día durante ${points.length} días: ${formatCount(total)} en total, máximo ${formatCount(peak.questions)} el ${formatDay(peak.date)}.`
}

export function runLabel(run: MaintenanceRun | null): string {
  if (run === null) return 'Aún no se ha ejecutado el recálculo.'
  const when = run.started_at.replace('T', ' ').slice(0, 16)
  const origin = run.trigger_kind === 'admin' ? 'manual' : 'programado'
  if (run.status === 'running') return `Recálculo ${origin} en curso desde ${when} UTC.`
  if (run.status === 'failed') return `El último recálculo (${origin}, ${when} UTC) falló: ${run.error_code ?? 'error desconocido'}.`
  const parts = [
    run.groups_seen !== null ? `${formatCount(run.groups_seen)} grupos` : null,
    run.candidates_new !== null ? `${formatCount(run.candidates_new)} nuevas` : null,
    run.entries_updated !== null ? `${formatCount(run.entries_updated)} actualizadas` : null,
    run.purged_rows !== null ? `${formatCount(run.purged_rows)} registros purgados` : null,
  ].filter(Boolean)
  return `Último recálculo ${origin}: ${when} UTC${parts.length ? ` · ${parts.join(', ')}` : ''}.`
}

/** Hoy en UTC (AAAA-MM-DD); inyectable en pruebas. */
export const todayUtc = (now: Date = new Date()): string => now.toISOString().slice(0, 10)

/** Rectángulo con las esquinas superiores redondeadas (extremo de datos de la barra). */
export function topRoundedPath(x: number, y: number, w: number, h: number, radius = 4): string {
  const r = Math.max(0, Math.min(radius, w / 2, h))
  const f = (n: number): string => String(Math.round(n * 100) / 100)
  return `M${f(x)},${f(y + h)}V${f(y + r)}Q${f(x)},${f(y)} ${f(x + r)},${f(y)}H${f(x + w - r)}Q${f(x + w)},${f(y)} ${f(x + w)},${f(y + r)}V${f(y + h)}Z`
}
