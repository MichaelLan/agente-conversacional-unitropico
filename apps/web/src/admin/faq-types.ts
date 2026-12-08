/** Tipos de la curación de preguntas frecuentes (spec §3.5, `faq_entries`). */
import type { PrivacySettings } from './insights-types'

export const FAQ_SOURCES = ['auto', 'seed', 'manual'] as const
export type FaqSource = (typeof FAQ_SOURCES)[number]

export const FAQ_STATUSES = ['candidate', 'approved', 'hidden'] as const
export type FaqStatus = (typeof FAQ_STATUSES)[number]

export const FAQ_CATEGORIES = [
  { id: 'apoyos', label: 'Apoyos socioeconómicos' },
  { id: 'convocatorias', label: 'Convocatorias' },
  { id: 'requisitos', label: 'Requisitos' },
  { id: 'renta_joven', label: 'Renta Joven' },
  { id: 'bienestar', label: 'Bienestar Universitario' },
  { id: 'tramites', label: 'Trámites' },
  { id: 'becas', label: 'Becas' },
  { id: 'otros', label: 'Otras preguntas' },
] as const
export type FaqCategory = (typeof FAQ_CATEGORIES)[number]['id']

export interface FaqEntry {
  id: string
  source: FaqSource
  signature: string | null
  question: string
  auto_question: string | null
  edited: boolean
  category: string
  status: FaqStatus
  pinned: boolean
  position: number | null
  ask_count: number
  distinct_clients: number
  answered_rate: number | null
  up_votes: number
  down_votes: number
  clicks: number
  last_asked_at: string | null
  stats_at: string | null
  created_at: string | null
  updated_at: string | null
  reviewed_at: string | null
  aliases: string[]
}

export interface FaqPatch {
  question?: string
  category?: string
  status?: FaqStatus
  pinned?: boolean
  position?: number | null
}

export interface FaqCreate {
  question: string
  category: string
  pinned?: boolean
  position?: number
}

export interface PublicFaqQuestion {
  id: string
  text: string
}

export interface PublicFaqCategory {
  id: string
  label: string
  questions: PublicFaqQuestion[]
}

export interface PublicFaq {
  generated_at: string | null
  source: string
  categories: PublicFaqCategory[]
  suggestions: PublicFaqQuestion[]
  privacy: PrivacySettings | null
}
