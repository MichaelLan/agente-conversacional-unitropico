import { computed, shallowRef } from 'vue'
import {
  FAQ_FALLBACK_CATEGORIES,
  FAQ_FALLBACK_SUGGESTIONS,
  type FaqCategory,
  type FaqQuestion,
} from '../data/faq'
import { DEFAULT_PRIVACY, type PrivacyInfo } from '../data/privacy'
import { fetchFaq, type FaqPayload, type FaqSource } from '../services/faq'

export type FaqListSource = FaqSource | 'fallback'

export type FaqLoader = (signal: AbortSignal) => Promise<FaqPayload>

export interface UseFaqOptions {
  load?: FaqLoader
  /** Carga al crear el composable (por defecto sí). */
  immediate?: boolean
}

const defaultLoader: FaqLoader = signal => fetchFaq({ signal })

/**
 * Nota bajo la lista según su origen; null = sin nota. Las semillas de la API y
 * la lista de respaldo son preguntas reales que el corpus responde, así que no
 * llevan aviso de «ejemplo».
 */
export function faqSourceNote(source: FaqListSource): string | null {
  switch (source) {
    case 'usage': return 'Basadas en las consultas más frecuentes'
    case 'mixed': return 'Incluye las consultas más frecuentes'
    case 'seed':
    case 'fallback':
      return null
  }
}

/** Sugerencias: las de la API o, si faltan, la primera pregunta de cada categoría. */
function pickSuggestions(payload: FaqPayload): FaqQuestion[] {
  if (payload.suggestions.length > 0) return payload.suggestions.slice(0, 4)
  return payload.categories
    .map(category => category.questions[0])
    .filter((question): question is FaqQuestion => question !== undefined)
    .slice(0, 4)
}

/**
 * Preguntas frecuentes dinámicas (`GET /api/faq`) con respaldo estático ante
 * cualquier fallo. También expone el objeto `privacy` del mismo endpoint.
 */
export function useFaq({ load = defaultLoader, immediate = true }: UseFaqOptions = {}) {
  const categories = shallowRef<readonly FaqCategory[]>(FAQ_FALLBACK_CATEGORIES)
  const suggestions = shallowRef<readonly FaqQuestion[]>(FAQ_FALLBACK_SUGGESTIONS)
  const source = shallowRef<FaqListSource>('fallback')
  const privacy = shallowRef<PrivacyInfo>(DEFAULT_PRIVACY)
  const loading = shallowRef(false)
  const error = shallowRef(false)
  let controller: AbortController | null = null

  async function refresh(): Promise<void> {
    controller?.abort()
    const own = new AbortController()
    controller = own
    loading.value = true
    try {
      const payload = await load(own.signal)
      if (controller !== own) return
      categories.value = payload.categories
      suggestions.value = pickSuggestions(payload)
      source.value = payload.source
      privacy.value = payload.privacy ?? DEFAULT_PRIVACY
      error.value = false
    } catch {
      if (controller !== own) return
      categories.value = FAQ_FALLBACK_CATEGORIES
      suggestions.value = FAQ_FALLBACK_SUGGESTIONS
      source.value = 'fallback'
      error.value = true
    } finally {
      if (controller === own) {
        controller = null
        loading.value = false
      }
    }
  }

  /** ¿La pregunta está en la lista cargada? (resalta la entrada activa). */
  function isFaq(text: string): boolean {
    const target = text.trim()
    return categories.value.some(category => category.questions.some(question => question.text === target))
  }

  if (immediate) void refresh()

  return {
    categories: computed(() => categories.value),
    suggestions: computed(() => suggestions.value),
    source: computed(() => source.value),
    note: computed(() => faqSourceNote(source.value)),
    privacy: computed(() => privacy.value),
    loading: computed(() => loading.value),
    error: computed(() => error.value),
    refresh,
    isFaq,
  }
}

export type UseFaq = ReturnType<typeof useFaq>
