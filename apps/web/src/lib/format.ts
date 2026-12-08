import type { Citation } from '../types/chat'

/** «p. 3» para una página; «pp. 13–14» para un rango. */
export function formatPages(start: number, end: number): string {
  return start === end ? `p. ${start}` : `pp. ${start}–${end}`
}

const present = (value: string | null): value is string =>
  value !== null && value.trim().length > 0

/**
 * Datos visibles de una cita: solo los presentes en el contrato.
 * Nunca rellena versión ni sección ausentes.
 */
export function citationDetails(citation: Citation): string[] {
  return [
    present(citation.version_label) ? `Versión ${citation.version_label.trim()}` : null,
    present(citation.section) ? citation.section.trim() : null,
    formatPages(citation.page_start, citation.page_end),
  ].filter((detail): detail is string => detail !== null)
}

const VERSION_ID = /^[A-Za-z0-9_-]{1,64}$/

/**
 * Enlace al PDF de la versión citada, abierto en la página indicada
 * (`#page=N`, lo entienden los visores de Chrome, Firefox y Safari).
 * null si el id no cumple el patrón de la ruta del Worker.
 */
export function sourceUrl(versionId: string, page: number): string | null {
  if (!VERSION_ID.test(versionId)) return null
  const fragment = Number.isSafeInteger(page) && page >= 1 ? `#page=${page}` : ''
  return `/api/sources/${encodeURIComponent(versionId)}${fragment}`
}

export interface PageRange {
  start: number
  end: number
}

/** Ordena y fusiona rangos solapados o contiguos: [3–4, 5, 9] → [3–5, 9]. */
export function mergePageRanges(ranges: readonly PageRange[]): PageRange[] {
  const sorted = [...ranges].sort((a, b) => a.start - b.start || a.end - b.end)
  const merged: PageRange[] = []
  for (const range of sorted) {
    const last = merged.at(-1)
    if (last && range.start <= last.end + 1) last.end = Math.max(last.end, range.end)
    else merged.push({ ...range })
  }
  return merged
}

/** «p. 3», «pp. 3–5» o «pp. 3–5, 9». */
export function formatPageList(ranges: readonly PageRange[]): string {
  const merged = mergePageRanges(ranges)
  const single = merged.length === 1 && merged[0]?.start === merged[0]?.end
  const parts = merged.map(({ start, end }) => (start === end ? `${start}` : `${start}–${end}`))
  return `${single ? 'p.' : 'pp.'} ${parts.join(', ')}`
}

/**
 * Cita legible: quita escapes de Markdown (`1\.` → `1.`), negritas, encabezados
 * y tablas (filas `| a | b |` → `a · b`, separadores `|---|` fuera).
 */
export function cleanQuote(text: string): string {
  return text
    .replace(/\\([\\`*_{}[\]()#+\-.!|>~"'$])/g, '$1')
    .split('\n')
    .map(line => {
      const trimmed = line.trim()
      if (/^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?$/.test(trimmed)) return null
      if (trimmed.startsWith('|') || (/\S\s*\|\s*\S/.test(trimmed) && trimmed.split('|').length > 2)) {
        const cells = trimmed.replace(/^\||\|$/g, '').split('|').map(cell => cell.trim()).filter(Boolean)
        return cells.join(' · ')
      }
      return trimmed.replace(/^#{1,6}\s+/, '')
    })
    .filter((line): line is string => line !== null)
    .join('\n')
    .replace(/\*\*([^*]+)\*\*|__([^_]+)__/g, '$1$2')
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

export interface CitationExcerpt {
  key: string
  pages: string
  section: string | null
  quote: string
  href: string | null
}

export interface CitationGroup {
  key: string
  title: string
  versionLabel: string | null
  /** Páginas de todas las citas del documento, fusionadas. */
  pages: string
  firstPage: number
  href: string | null
  excerpts: CitationExcerpt[]
}

/**
 * Agrupa las citas por versión de documento (mismo PDF), en orden de primera
 * aparición, con rangos de páginas fusionados y citas limpias sin duplicados.
 */
export function groupCitations(citations: readonly Citation[]): CitationGroup[] {
  const groups = new Map<string, { citation: Citation, items: Citation[] }>()
  for (const citation of citations) {
    const entry = groups.get(citation.version_id)
    if (entry) entry.items.push(citation)
    else groups.set(citation.version_id, { citation, items: [citation] })
  }
  return [...groups.values()].map(({ citation, items }) => {
    const ranges = items.map(item => ({ start: item.page_start, end: item.page_end }))
    const firstPage = Math.min(...ranges.map(range => range.start))
    const seen = new Set<string>()
    const excerpts: CitationExcerpt[] = []
    for (const [index, item] of items.entries()) {
      const quote = cleanQuote(item.quote)
      if (!quote || seen.has(quote)) continue
      seen.add(quote)
      excerpts.push({
        key: `${index}-${item.chunk_id}`,
        pages: formatPages(item.page_start, item.page_end),
        section: present(item.section) ? item.section.trim() : null,
        quote,
        href: sourceUrl(item.version_id, item.page_start),
      })
    }
    return {
      key: citation.version_id,
      title: citation.document_title.trim(),
      versionLabel: present(citation.version_label) ? citation.version_label.trim() : null,
      pages: formatPageList(ranges),
      firstPage,
      href: sourceUrl(citation.version_id, firstPage),
      excerpts,
    }
  })
}

/** Texto para «Copiar respuesta»: respuesta, derivación y fuentes agrupadas. */
export function answerCopyText(answer: string, referral: string | null, citations: readonly Citation[]): string {
  const parts = [answer.trim()]
  if (present(referral)) parts.push(referral.trim())
  const sources = groupCitations(citations).map(group =>
    `- ${[group.title, group.versionLabel ? `Versión ${group.versionLabel}` : null, group.pages]
      .filter(Boolean).join(' · ')}`)
  if (sources.length > 0) parts.push(`Fuentes:\n${sources.join('\n')}`)
  return parts.join('\n\n')
}

export type TextSegment =
  | { type: 'text', value: string }
  | { type: 'link', value: string, href: string, kind: 'url' | 'email' | 'phone' }

/*
 * URLs http(s) o www., correos y teléfonos colombianos (móvil 3XX XXX XXXX,
 * fijo 60X XXX XXXX, con +57 opcional). Los teléfonos exigen que no haya dígitos,
 * puntos, comas o `$` pegados, para no confundir montos, decimales ni fechas.
 */
const LINK_PATTERN = new RegExp([
  String.raw`(?<url>\bhttps?:\/\/[^\s<>"'«»]+|\bwww\.[^\s<>"'«»]+)`,
  String.raw`(?<email>\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b)`,
  String.raw`(?<phone>(?<![\d.,$/-])(?:\+57[\s-]?)?(?:3\d{2}|\(?60\d\)?)[\s-]?\d{3}[\s-]?\d{4}(?![\d.,/-]\d|\d))`,
].join('|'), 'gu')

/** Recorta la puntuación final que no forma parte de la URL (y paréntesis sin abrir). */
function trimUrl(url: string): string {
  let result = url.replace(/[.,;:!?¿¡…]+$/u, '')
  while (/[)\]}]$/.test(result)) {
    const close = result.at(-1) ?? ''
    const open = close === ')' ? '(' : close === ']' ? '[' : '{'
    if (result.split(open).length >= result.split(close).length) break
    result = result.slice(0, -1).replace(/[.,;:!?]+$/, '')
  }
  return result
}

/**
 * Divide un texto en trozos de texto y enlaces para renderizar con `v-for`
 * (nunca como HTML). Solo produce `href` http(s), `mailto:` y `tel:`.
 */
export function linkify(text: string): TextSegment[] {
  const segments: TextSegment[] = []
  let cursor = 0
  const push = (value: string) => {
    if (!value) return
    const last = segments.at(-1)
    if (last?.type === 'text') last.value += value
    else segments.push({ type: 'text', value })
  }
  for (const match of text.matchAll(LINK_PATTERN)) {
    const index = match.index
    const groups = match.groups ?? {}
    let value = match[0]
    let segment: TextSegment | null = null
    if (groups.url) {
      value = trimUrl(value)
      const href = value.startsWith('www.') ? `https://${value}` : value
      try {
        const parsed = new URL(href)
        if ((parsed.protocol === 'https:' || parsed.protocol === 'http:') && parsed.hostname.includes('.')) {
          segment = { type: 'link', value, href: parsed.href, kind: 'url' }
        }
      } catch {
        segment = null
      }
    } else if (groups.email) {
      segment = { type: 'link', value, href: `mailto:${value}`, kind: 'email' }
    } else if (groups.phone) {
      const digits = value.replace(/\D/g, '')
      const national = digits.startsWith('57') && digits.length === 12 ? digits.slice(2) : digits
      if (national.length === 10) segment = { type: 'link', value, href: `tel:+57${national}`, kind: 'phone' }
    }
    if (!segment) continue
    push(text.slice(cursor, index))
    segments.push(segment)
    cursor = index + value.length
  }
  push(text.slice(cursor))
  return segments
}
