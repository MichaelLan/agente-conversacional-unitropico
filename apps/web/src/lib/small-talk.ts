import type { SmallTalkKind } from '../types/chat'

/**
 * Detección local de charla breve («hola», «gracias», «chao»): el chat responde
 * sin llamar a la API. Conservadora: todo el mensaje debe estar formado por
 * palabras de cortesía y contener al menos una palabra ancla.
 */

const MAX_WORDS = 6

const GREETING = new Set(['hola', 'holi', 'holis', 'buenas', 'buenos', 'hey', 'saludos', 'alo'])
const THANKS = new Set(['gracias', 'agradezco', 'agradecido', 'agradecida'])
const GOODBYE = new Set(['chao', 'chau', 'adios', 'bye'])
/** Palabras que pueden acompañar a las anclas sin cambiar la intención. */
const FILLER = new Set([
  'buen', 'dia', 'dias', 'tarde', 'tardes', 'noche', 'noches', 'que', 'tal', 'como', 'estas', 'esta',
  'muchas', 'mil', 'muchisimas', 'por', 'todo', 'tu', 'ayuda', 'la', 'info', 'informacion',
  'ok', 'okay', 'vale', 'listo', 'perfecto', 'genial', 'bueno', 'bien', 'super', 'muy', 'amable',
  'hasta', 'luego', 'pronto', 'manana', 'nos', 'vemos', 'y', 'a', 'de', 'nuevo', 'asistente', 'bot',
])

/** Minúsculas, sin tildes ni signos; palabras separadas por un espacio. */
export function foldWords(text: string): string[] {
  return text
    .normalize('NFD')
    .replace(/\p{M}+/gu, '')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s]+/gu, ' ')
    .split(/\s+/)
    .filter(Boolean)
}

/** Tipo de charla breve del mensaje, o null si parece una pregunta real. */
export function classifySmallTalk(text: string): SmallTalkKind | null {
  const words = foldWords(text).map(word => word.replace(/(.)\1{2,}/g, '$1'))
  if (words.length === 0 || words.length > MAX_WORDS) return null
  let kind: SmallTalkKind | null = null
  for (let index = 0; index < words.length; index += 1) {
    const word = words[index] ?? ''
    if (GOODBYE.has(word) || (word === 'hasta' && ['luego', 'pronto', 'manana'].includes(words[index + 1] ?? ''))) {
      kind = 'goodbye'
    } else if (THANKS.has(word)) {
      kind = kind === 'goodbye' ? kind : 'thanks'
    } else if (GREETING.has(word) || (word === 'buen' && (words[index + 1] === 'dia'))) {
      kind ??= 'greeting'
    } else if (!FILLER.has(word)) {
      return null
    }
  }
  return kind
}
