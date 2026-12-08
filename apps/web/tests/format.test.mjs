import { test } from 'node:test'
import assert from 'node:assert/strict'
import { loadSrc } from './support/load.mjs'

const [format, { classifySmallTalk }] = await loadSrc('lib/format', 'lib/small-talk')
const { sourceUrl, linkify, cleanQuote, groupCitations, mergePageRanges, formatPageList, answerCopyText } = format

const citation = (over = {}) => ({
  chunk_id: 'c1', document_id: 'd1', document_title: 'Convocatoria alimentación 2026-1',
  version_id: 'ver_1', version_label: '2026-1', section: null, page_start: 3, page_end: 3,
  quote: 'Texto.', ...over,
})

const links = text => linkify(text).filter(segment => segment.type === 'link')

test('sourceUrl encodes the version id and adds the page fragment', () => {
  assert.equal(sourceUrl('ver_1-a', 4), '/api/sources/ver_1-a#page=4')
  assert.equal(sourceUrl('abc', 0), '/api/sources/abc')
  for (const bad of ['', 'a/b', '../x', 'a b', 'x'.repeat(65), 'ñ']) assert.equal(sourceUrl(bad, 1), null, bad)
})

test('linkify: URLs without trailing punctuation, emails and Colombian phones', () => {
  assert.deepEqual(linkify('Visita https://unitropico.edu.co/bienestar. Gracias'), [
    { type: 'text', value: 'Visita ' },
    { type: 'link', value: 'https://unitropico.edu.co/bienestar', href: 'https://unitropico.edu.co/bienestar', kind: 'url' },
    { type: 'text', value: '. Gracias' },
  ])
  assert.equal(links('(ver https://a.co/x_(1)).')[0].value, 'https://a.co/x_(1)')
  assert.equal(links('(https://a.co/x)')[0].value, 'https://a.co/x')
  assert.equal(links('en www.unitropico.edu.co, o')[0].href, 'https://www.unitropico.edu.co/')
  assert.deepEqual(links('Escribe a bienestar@unitropico.edu.co.').map(l => [l.value, l.href]),
    [['bienestar@unitropico.edu.co', 'mailto:bienestar@unitropico.edu.co']])
  assert.deepEqual(links('Llama al 310 123 4567 o al +57 608 635 6666.').map(l => l.href),
    ['tel:+573101234567', 'tel:+576086356666'])
  assert.equal(links('Móvil: 3101234567')[0].href, 'tel:+573101234567')
})

test('linkify: no false positives on amounts, decimals, dates or other schemes', () => {
  for (const text of [
    'El apoyo es de $175.091 mensuales', '3.101.234.567', 'Resolución 2026-01-15', '1.5 SMMLV',
    'Fecha: 30/01/2026', 'javascript:alert(1)', 'ftp://x.co/a', 'Código 31012345678',
    'Del 300 al 400 de 2026', '3,101234567',
  ]) assert.equal(links(text).length, 0, text)
  const plain = linkify('sin enlaces')
  assert.deepEqual(plain, [{ type: 'text', value: 'sin enlaces' }])
})

test('cleanQuote strips Markdown escapes, bold, headings and table pipes', () => {
  assert.equal(cleanQuote('1\\. Ser estudiante\\- activo'), '1. Ser estudiante- activo')
  assert.equal(cleanQuote('| Requisito | Documento |\n|---|:---:|\n| Sisbén | Certificado |'),
    'Requisito · Documento\nSisbén · Certificado')
  assert.equal(cleanQuote('## Artículo 5\n**Beneficiarios**:  estudiantes'), 'Artículo 5\nBeneficiarios: estudiantes')
  assert.equal(cleanQuote('Texto normal.'), 'Texto normal.')
})

test('page ranges merge and format', () => {
  assert.deepEqual(mergePageRanges([{ start: 9, end: 9 }, { start: 3, end: 4 }, { start: 5, end: 5 }]),
    [{ start: 3, end: 5 }, { start: 9, end: 9 }])
  assert.equal(formatPageList([{ start: 3, end: 3 }, { start: 3, end: 3 }]), 'p. 3')
  assert.equal(formatPageList([{ start: 3, end: 4 }, { start: 5, end: 5 }, { start: 9, end: 9 }]), 'pp. 3–5, 9')
})

test('groupCitations groups by version, merges pages, dedupes cleaned quotes', () => {
  const groups = groupCitations([
    citation({ chunk_id: 'a', page_start: 3, page_end: 3, quote: '1\\. Requisito' }),
    citation({ chunk_id: 'b', version_id: 'ver_2', document_title: 'Renta Joven', version_label: null, page_start: 1, page_end: 2 }),
    citation({ chunk_id: 'c', page_start: 4, page_end: 5, section: ' Art. 2 ' }),
    citation({ chunk_id: 'd', page_start: 3, page_end: 3, quote: '1. Requisito' }),
  ])
  assert.equal(groups.length, 2)
  const [first, second] = groups
  assert.equal(first.title, 'Convocatoria alimentación 2026-1')
  assert.equal(first.versionLabel, '2026-1')
  assert.equal(first.pages, 'pp. 3–5')
  assert.equal(first.href, '/api/sources/ver_1#page=3')
  assert.deepEqual(first.excerpts.map(e => [e.quote, e.pages, e.section]),
    [['1. Requisito', 'p. 3', null], ['Texto.', 'pp. 4–5', 'Art. 2']])
  assert.equal(first.excerpts[1].href, '/api/sources/ver_1#page=4')
  assert.equal(second.versionLabel, null)
  assert.equal(second.pages, 'pp. 1–2')
})

test('answerCopyText includes answer, referral and grouped sources', () => {
  const text = answerCopyText('Respuesta.', ' Acude a Bienestar. ', [citation(), citation({ chunk_id: 'x', page_start: 7, page_end: 7 })])
  assert.equal(text, 'Respuesta.\n\nAcude a Bienestar.\n\nFuentes:\n- Convocatoria alimentación 2026-1 · Versión 2026-1 · pp. 3, 7')
  assert.equal(answerCopyText('R.', null, []), 'R.')
})

test('classifySmallTalk detects greetings, thanks and goodbyes only', () => {
  for (const text of ['hola', '¡Hola!', 'holaaa', 'Buenas tardes', 'buen día', 'Hola, ¿qué tal?', 'hey', 'saludos']) {
    assert.equal(classifySmallTalk(text), 'greeting', text)
  }
  for (const text of ['gracias', 'Muchas gracias!!', 'ok gracias', 'mil gracias por la info']) {
    assert.equal(classifySmallTalk(text), 'thanks', text)
  }
  for (const text of ['chao', 'adiós', 'Hasta luego', 'gracias, chao']) assert.equal(classifySmallTalk(text), 'goodbye', text)
  for (const text of ['hola, ¿qué apoyos hay?', 'buenas, cuánto paga renta joven', 'qué tal el apoyo de alimentación',
    'ok', 'cómo estás', '', 'gracias hola buenas tardes buen día amigo bot']) {
    assert.equal(classifySmallTalk(text), null, text)
  }
})
