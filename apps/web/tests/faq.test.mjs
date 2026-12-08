import { test } from 'node:test'
import assert from 'node:assert/strict'
import { loadSrc } from './support/load.mjs'

const [{ parseFaqPayload, parsePrivacy, fetchFaq, FAQ_ENDPOINT }, { useFaq, faqSourceNote }, data, { DEFAULT_PRIVACY, privacySections }] =
  await loadSrc('services/faq', 'composables/useFaq', 'data/faq', 'data/privacy')

const privacy = { controller: 'Unitrópico – Bienestar Universitario', contact_email: null, policy_url: null, retention_days: 180 }
const payload = {
  generated_at: '2026-12-07T06:17:03Z',
  source: 'usage',
  categories: [
    { id: 'convocatorias', label: 'Convocatorias', questions: [{ id: 'faq_1', text: '¿Cuándo abre la convocatoria de alimentación?' }] },
    { id: 'nueva', label: '', questions: [{ id: 'faq_2', text: ' ¿Otra? ' }] },
    { id: 'vacia', label: 'Vacía', questions: [] },
  ],
  suggestions: [{ id: 'faq_1', text: '¿Cuándo abre la convocatoria de alimentación?' }],
  privacy,
}
const reply = (status, body) => async () => ({ status, json: async () => body })
const tick = async () => { for (let i = 0; i < 10; i += 1) await Promise.resolve() }

test('validator accepts the GET /faq shape and tolerates unknown categories and extra keys', () => {
  const parsed = parseFaqPayload({ ...payload, extra: true })
  assert.equal(parsed.source, 'usage')
  assert.deepEqual(parsed.categories.map(c => [c.id, c.label]), [['convocatorias', 'Convocatorias'], ['nueva', 'Otras preguntas']])
  assert.equal(parsed.categories[1].questions[0].text, '¿Otra?')
  assert.deepEqual(parsed.privacy, privacy)
  assert.equal(parseFaqPayload({ ...payload, privacy: undefined }).privacy, null)
})

test('an empty but valid categories list is accepted (no static fallback) and keeps privacy', async () => {
  for (const categories of [[], [{ id: 'a', label: 'A', questions: [] }]]) {
    const parsed = parseFaqPayload({ ...payload, categories, suggestions: [] })
    assert.deepEqual(parsed.categories, [])
    assert.deepEqual(parsed.privacy, privacy)
  }
  const faq = useFaq({ load: async () => parseFaqPayload({ ...payload, categories: [], suggestions: [] }) })
  await tick()
  assert.deepEqual(faq.categories.value, [])
  assert.deepEqual(faq.suggestions.value, [])
  assert.equal(faq.source.value, 'usage')
  assert.deepEqual(faq.privacy.value, privacy)
})

test('validator rejects malformed shapes', () => {
  for (const body of [
    null, [], {}, { ...payload, source: 'other' }, { ...payload, generated_at: 1 },
    { ...payload, categories: {} }, { ...payload, categories: [{ id: '', questions: [] }] },
    { ...payload, categories: [{ id: 'a', label: 'A', questions: [{ id: 'x' }] }] },
    { ...payload, categories: [{ id: 'a', label: 'A', questions: [{ id: 'x', text: 'y'.repeat(201) }] }] },
    { ...payload, suggestions: null },
  ]) assert.equal(parseFaqPayload(body), null, JSON.stringify(body)?.slice(0, 80))
})

test('privacy: empty contact/policy become null; invalid values are dropped', () => {
  assert.deepEqual(parsePrivacy({ ...privacy, contact_email: '', policy_url: '' }), privacy)
  const full = parsePrivacy({ ...privacy, contact_email: 'datos@unitropico.edu.co', policy_url: 'https://unitropico.edu.co/politica' })
  assert.equal(full.contact_email, 'datos@unitropico.edu.co')
  assert.equal(full.policy_url, 'https://unitropico.edu.co/politica')
  const unsafe = parsePrivacy({ ...privacy, contact_email: 'no es correo', policy_url: 'javascript:alert(1)' })
  assert.deepEqual([unsafe.contact_email, unsafe.policy_url], [null, null])
  assert.equal(parsePrivacy({ ...privacy, retention_days: 0 }), null)
  assert.equal(parsePrivacy({ ...privacy, controller: ' ' }), null)
  const sections = privacySections(DEFAULT_PRIVACY)
  assert.deepEqual(sections.map(s => s.id), ['datos', 'finalidad', 'conservacion', 'responsable', 'derechos', 'opcion'])
  assert.match(sections.find(s => s.id === 'conservacion').body, /180 días/)
  const rights = sections.find(s => s.id === 'derechos').body
  assert.match(rights, /Ley 1581 de 2012/)
  assert.match(rights, /a través de la oficina de Bienestar Universitario/, 'sin correo: contacto alterno')
  assert.match(privacySections({ ...privacy, contact_email: 'datos@unitropico.edu.co' }).find(s => s.id === 'derechos').body, /a datos@unitropico\.edu\.co/)
  const stored = sections.find(s => s.id === 'datos').body
  assert.match(stored, /intentamos quitar correos, enlaces, números largos/)
  assert.match(stored, /tu nombre cuando te presentas/)
  assert.match(stored, /identificador seudónimo de la pestaña y del día, no reversible/)
  assert.match(stored, /no guardamos tu IP ni la respuesta/)
  assert.doesNotMatch(stored, /nombres propios|sin tu nombre/)
})

test('fetchFaq calls /api/faq and throws on 503, invalid JSON or bad shape', async () => {
  let url
  const parsed = await fetchFaq({ fetcher: async u => { url = u; return { status: 200, json: async () => payload } } })
  assert.equal(url, FAQ_ENDPOINT)
  assert.equal(parsed.suggestions.length, 1)
  await assert.rejects(fetchFaq({ fetcher: reply(503, { error: { code: 'storage_unavailable' } }) }), { kind: 'invalid_response' })
  await assert.rejects(fetchFaq({ fetcher: reply(200, { nope: true }) }), { kind: 'invalid_response' })
  await assert.rejects(fetchFaq({ fetcher: async () => ({ status: 200, json: async () => { throw new SyntaxError('x') } }) }),
    { kind: 'invalid_response' })
  const hang = (_u, init) => new Promise((_, reject) => init.signal.addEventListener('abort', () => reject(init.signal.reason)))
  await assert.rejects(fetchFaq({ fetcher: hang, timeoutMs: 5 }), { kind: 'timeout' })
})

test('useFaq loads the API list, exposes privacy and checks isFaq against it', async () => {
  const faq = useFaq({ load: async () => parseFaqPayload(payload) })
  assert.equal(faq.loading.value, true)
  await tick()
  assert.equal(faq.loading.value, false)
  assert.equal(faq.source.value, 'usage')
  assert.equal(faq.note.value, 'Basadas en las consultas más frecuentes')
  assert.equal(faq.categories.value.length, 2)
  assert.deepEqual(faq.suggestions.value.map(q => q.id), ['faq_1'])
  assert.deepEqual(faq.privacy.value, privacy)
  assert.equal(faq.isFaq('¿Cuándo abre la convocatoria de alimentación?'), true)
  assert.equal(faq.isFaq(data.FAQ_FALLBACK_CATEGORIES[0].questions[0].text), false)
})

test('useFaq falls back to the static list on any failure', async () => {
  const faq = useFaq({ load: async () => { throw new Error('network') } })
  await tick()
  assert.equal(faq.source.value, 'fallback')
  assert.equal(faq.error.value, true)
  assert.equal(faq.note.value, null, 'la lista de respaldo es real: sin aviso de ejemplo')
  assert.equal(faq.categories.value, data.FAQ_FALLBACK_CATEGORIES)
  assert.equal(faq.suggestions.value, data.FAQ_FALLBACK_SUGGESTIONS)
  assert.equal(faq.privacy.value, DEFAULT_PRIVACY)
  assert.equal(faq.isFaq('¿Cuánto paga Renta Joven?'), true)
})

test('useFaq derives suggestions when the API sends none; source notes', async () => {
  const faq = useFaq({ immediate: false, load: async () => parseFaqPayload({ ...payload, source: 'mixed', suggestions: [] }) })
  assert.equal(faq.loading.value, false)
  await faq.refresh()
  assert.deepEqual(faq.suggestions.value.map(q => q.id), ['faq_1', 'faq_2'])
  assert.equal(faq.note.value, 'Incluye las consultas más frecuentes')
  assert.equal(faqSourceNote('seed'), null)
})

test('fallback data: 8 real questions, icons for the API catalog', () => {
  const texts = data.FAQ_FALLBACK_CATEGORIES.flatMap(c => c.questions.map(q => q.text))
  assert.deepEqual(new Set(texts), new Set([
    '¿Qué apoyos ofrece Bienestar Universitario?',
    '¿Cuáles son los requisitos del apoyo socioeconómico de alimentación?',
    '¿Cuándo son las inscripciones de la convocatoria de alimentación 2026-1?',
    '¿Qué es Renta Joven y quién puede inscribirse?',
    '¿Cuánto paga Renta Joven?',
    '¿Cómo me inscribo en Renta Joven?',
    '¿Qué estímulos da la Política de Bienestar por excelencia académica?',
    '¿Qué documentos necesito para postularme al apoyo de alimentación?',
  ]))
  for (const s of data.FAQ_FALLBACK_SUGGESTIONS) assert.ok(texts.includes(s.text))
  for (const id of ['apoyos', 'convocatorias', 'requisitos', 'renta_joven', 'bienestar', 'tramites', 'becas', 'otros']) {
    assert.match(data.categoryIcon(id), /^i-lucide-/)
  }
  assert.equal(data.categoryIcon('desconocida'), data.DEFAULT_CATEGORY_ICON)
})
