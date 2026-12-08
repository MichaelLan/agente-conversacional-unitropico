/** Lógica pura de la curación de preguntas frecuentes. */
import { FAQ_CATEGORIES, type FaqEntry, type FaqPatch, type FaqStatus } from '../faq-types'
import type { PrivacySettings } from '../insights-types'

export const QUESTION_MIN = 3
export const QUESTION_MAX = 200
export const POSITION_MAX = 999

export const SOURCE_BADGES: Readonly<Record<FaqEntry['source'], { label: string; color: 'primary' | 'neutral' | 'info' }>> = {
  auto: { label: 'Uso real', color: 'primary' },
  seed: { label: 'Semilla', color: 'neutral' },
  manual: { label: 'Manual', color: 'info' },
}

export const STATUS_LABELS: Readonly<Record<FaqStatus, string>> = {
  approved: 'Publicada',
  candidate: 'En revisión',
  hidden: 'Oculta',
}

export const FAQ_TABS = [
  { value: 'approved', label: 'Publicadas' },
  { value: 'candidate', label: 'En revisión' },
  { value: 'hidden', label: 'Ocultas' },
] as const satisfies readonly { value: FaqStatus; label: string }[]

export const categoryLabel = (id: string): string =>
  FAQ_CATEGORIES.find(category => category.id === id)?.label ?? id

export type QuestionCheck = { ok: true; value: string } | { ok: false; message: string }

/** Recorta y colapsa espacios; exige 3..200 caracteres. */
export function validateQuestion(text: string): QuestionCheck {
  const value = text.replace(/\s+/g, ' ').trim()
  const length = [...value].length
  if (length < QUESTION_MIN) return { ok: false, message: `Escribe al menos ${QUESTION_MIN} caracteres.` }
  if (length > QUESTION_MAX) return { ok: false, message: `Máximo ${QUESTION_MAX} caracteres (tiene ${length}).` }
  return { ok: true, value }
}

export type FaqAction = 'approve' | 'hide' | 'unhide' | 'pin' | 'unpin'

export const ACTION_LABELS: Readonly<Record<FaqAction, string>> = {
  approve: 'Publicar',
  hide: 'Ocultar',
  unhide: 'Volver a publicar',
  pin: 'Fijar',
  unpin: 'Desfijar',
}

export function patchFor(action: FaqAction): FaqPatch {
  switch (action) {
    case 'approve':
    case 'unhide': return { status: 'approved' }
    case 'hide': return { status: 'hidden' }
    case 'pin': return { pinned: true }
    case 'unpin': return { pinned: false }
  }
}

/** Acciones disponibles para una entrada según su estado. */
export function actionsFor(entry: FaqEntry): FaqAction[] {
  if (entry.status === 'hidden') return ['unhide']
  const out: FaqAction[] = entry.status === 'candidate' ? ['approve', 'hide'] : ['hide']
  out.push(entry.pinned ? 'unpin' : 'pin')
  return out
}

export const canDelete = (entry: FaqEntry): boolean => entry.source === 'manual'

/** Orden público: fijadas primero, posición ascendente (sin posición al final), más preguntadas. */
export function publicOrder(a: FaqEntry, b: FaqEntry): number {
  if (a.pinned !== b.pinned) return a.pinned ? -1 : 1
  if (a.position !== b.position) {
    if (a.position === null) return 1
    if (b.position === null) return -1
    return a.position - b.position
  }
  return b.ask_count - a.ask_count
}

export const sortPublic = (entries: readonly FaqEntry[]): FaqEntry[] => [...entries].sort(publicOrder)

export interface PositionPatch { id: string; position: number }

/**
 * Sube o baja una entrada intercambiando su sitio con la vecina dentro de su
 * grupo (fijadas / no fijadas) de la lista ordenada. Solo cambian las dos
 * entradas implicadas; [] si no se puede mover.
 *
 * - Ambas con posición distinta: se intercambian las posiciones.
 * - Si alguna no tiene posición (o están empatadas), se les asignan dos posiciones
 *   consecutivas justo por encima de la última posición anterior a ellas, lo que
 *   conserva el orden relativo respecto al resto (las sin posición van al final).
 * - Solo si no cabe un hueco antes de la siguiente entrada con posición o de
 *   `POSITION_MAX`, se renumera todo el grupo.
 */
export function movePatches(entries: readonly FaqEntry[], id: string, direction: -1 | 1): PositionPatch[] {
  const sorted = sortPublic(entries)
  const current = sorted.find(entry => entry.id === id)
  if (!current) return []
  const group = sorted.filter(entry => entry.pinned === current.pinned)
  const index = group.indexOf(current)
  const target = index + direction
  if (target < 0 || target >= group.length) return []
  const neighbor = group[target] as FaqEntry
  const first = direction === -1 ? neighbor : current // el que hoy va antes
  const second = direction === -1 ? current : neighbor
  // Tras el intercambio `second` pasa delante de `first`.
  if (first.position !== null && second.position !== null && first.position !== second.position) {
    return [{ id: second.id, position: first.position }, { id: first.id, position: second.position }]
  }
  const firstIndex = Math.min(index, target)
  const before = group.slice(0, firstIndex).map(entry => entry.position ?? 0)
  const low = Math.max(0, ...before)
  const nextPosition = group[firstIndex + 2]?.position ?? null
  const upper = nextPosition ?? POSITION_MAX + 1
  if (low + 2 < upper && low + 2 <= POSITION_MAX) {
    return [{ id: second.id, position: low + 1 }, { id: first.id, position: low + 2 }]
      .filter(patch => (patch.id === second.id ? second : first).position !== patch.position)
  }
  const reordered = [...group]
  reordered[index] = neighbor
  reordered[target] = current
  const step = Math.max(1, Math.min(10, Math.floor(POSITION_MAX / (reordered.length + 1))))
  const patches: PositionPatch[] = []
  reordered.forEach((entry, i) => {
    const position = (i + 1) * step
    if (entry.position !== position) patches.push({ id: entry.id, position })
  })
  return patches
}

/** Entradas válidas como destino de una fusión: no ocultas y distintas de la origen. */
export const mergeTargets = (entries: readonly FaqEntry[], id: string): FaqEntry[] =>
  sortPublic(entries.filter(entry => entry.id !== id && entry.status !== 'hidden'))

/** Aplica un parche localmente (actualización optimista). */
export function applyPatch(entries: readonly FaqEntry[], id: string, patch: FaqPatch): FaqEntry[] {
  return entries.map(entry => {
    if (entry.id !== id) return entry
    const next = { ...entry, ...patch } as FaqEntry
    if (patch.question !== undefined) next.edited = true
    return next
  })
}

export const replaceEntry = (entries: readonly FaqEntry[], updated: FaqEntry): FaqEntry[] =>
  entries.some(entry => entry.id === updated.id)
    ? entries.map(entry => (entry.id === updated.id ? updated : entry))
    : [...entries, updated]

export function countByStatus(entries: readonly FaqEntry[]): Record<FaqStatus, number> {
  const counts: Record<FaqStatus, number> = { approved: 0, candidate: 0, hidden: 0 }
  for (const entry of entries) counts[entry.status] += 1
  return counts
}

export const NOT_DELETABLE_MESSAGE =
  'Las preguntas de uso real o semilla no se eliminan: ocúltalas para que no vuelvan a aparecer.'

/** Mensaje para un error de la API de FAQ (409 conocidos con texto propio). */
export function faqErrorMessage(code: string | null, fallback: string): string {
  if (code === 'faq_not_deletable') return NOT_DELETABLE_MESSAGE
  if (code === 'faq_merge_invalid') return 'No se puede fusionar una pregunta consigo misma.'
  if (code === 'run_in_progress') return 'Ya hay un recálculo en curso. Espera unos minutos.'
  return fallback
}

export const PRIVACY_PENDING = 'Pendiente de definir por la institución'

export interface PrivacyRow { label: string; value: string | null; href: string | null }

/** Filas de solo lectura del aviso de privacidad; `value` null = pendiente. */
export function privacyRows(privacy: PrivacySettings | null): PrivacyRow[] {
  const p = privacy ?? { controller: null, contact_email: null, policy_url: null, retention_days: null }
  const safeUrl = p.policy_url !== null && /^https:\/\//i.test(p.policy_url) ? p.policy_url : null
  return [
    { label: 'Responsable del tratamiento', value: p.controller, href: null },
    { label: 'Correo de contacto', value: p.contact_email, href: p.contact_email ? `mailto:${p.contact_email}` : null },
    { label: 'Política de tratamiento de datos', value: p.policy_url, href: safeUrl },
    { label: 'Conservación de preguntas', value: p.retention_days === null ? null : `${p.retention_days} días`, href: null },
  ]
}

/** Normaliza un id de interacción pegado por el administrador (32 hex). */
export function parseInteractionId(text: string): string | null {
  const value = text.trim().toLowerCase()
  return /^[0-9a-f]{32}$/.test(value) ? value : null
}
