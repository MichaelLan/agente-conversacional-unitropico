/**
 * Preguntas frecuentes de respaldo: se usan solo si `GET /api/faq` falla
 * (sin red, 503, respuesta inválida o más de 5 s). La lista normal la sirve la
 * API a partir del uso real y la curación del panel de administración.
 *
 * Son preguntas que el corpus publicado responde (convocatoria de alimentación
 * 2026-1, Renta Joven y Política de Bienestar); nunca incluyen respuestas.
 */

export interface FaqQuestion {
  id: string
  text: string
}

export interface FaqCategory {
  id: string
  label: string
  questions: readonly FaqQuestion[]
}

/** Icono de cada categoría del catálogo de la API; otras usan `DEFAULT_CATEGORY_ICON`. */
export const CATEGORY_ICONS: Readonly<Record<string, string>> = {
  apoyos: 'i-lucide-hand-heart',
  convocatorias: 'i-lucide-megaphone',
  requisitos: 'i-lucide-list-checks',
  renta_joven: 'i-lucide-sparkles',
  bienestar: 'i-lucide-heart-handshake',
  tramites: 'i-lucide-file-text',
  becas: 'i-lucide-graduation-cap',
  otros: 'i-lucide-circle-help',
}

export const DEFAULT_CATEGORY_ICON = 'i-lucide-circle-help'

export const categoryIcon = (id: string): string => CATEGORY_ICONS[id] ?? DEFAULT_CATEGORY_ICON

const q = (id: string, text: string): FaqQuestion => ({ id: `fallback-${id}`, text })

const BIENESTAR = q('bienestar-1', '¿Qué apoyos ofrece Bienestar Universitario?')
const ALIMENTACION_REQUISITOS = q('requisitos-1', '¿Cuáles son los requisitos del apoyo socioeconómico de alimentación?')
const ALIMENTACION_FECHAS = q('convocatorias-1', '¿Cuándo son las inscripciones de la convocatoria de alimentación 2026-1?')
const RENTA_JOVEN = q('renta-joven-1', '¿Qué es Renta Joven y quién puede inscribirse?')

export const FAQ_FALLBACK_CATEGORIES: readonly FaqCategory[] = [
  {
    id: 'bienestar',
    label: 'Bienestar Universitario',
    questions: [
      BIENESTAR,
      q('bienestar-2', '¿Qué estímulos da la Política de Bienestar por excelencia académica?'),
    ],
  },
  {
    id: 'convocatorias',
    label: 'Convocatorias',
    questions: [ALIMENTACION_FECHAS],
  },
  {
    id: 'requisitos',
    label: 'Requisitos',
    questions: [
      ALIMENTACION_REQUISITOS,
      q('requisitos-2', '¿Qué documentos necesito para postularme al apoyo de alimentación?'),
    ],
  },
  {
    id: 'renta_joven',
    label: 'Renta Joven',
    questions: [
      RENTA_JOVEN,
      q('renta-joven-2', '¿Cuánto paga Renta Joven?'),
      q('renta-joven-3', '¿Cómo me inscribo en Renta Joven?'),
    ],
  },
]

/** Sugerencias del estado vacío cuando no hay lista de la API. */
export const FAQ_FALLBACK_SUGGESTIONS: readonly FaqQuestion[] = [
  BIENESTAR, ALIMENTACION_REQUISITOS, RENTA_JOVEN, ALIMENTACION_FECHAS,
]
