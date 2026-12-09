import { test } from 'node:test'
import assert from 'node:assert/strict'
import { loadSrc } from './support/load.mjs'

const [lib, api, { useEvalReview }, { useAdminSession }, { AdminApiError }] = await loadSrc(
  'admin/lib/evaluation', 'admin/services/evalAdminApi', 'admin/composables/useEvalReview',
  'admin/composables/useAdminSession', 'admin/services/adminApi')

const DOCS = {
  'res-a': { title: 'Resolución A', version_id: 'v-a', page_count: 10 },
  'res-b': { title: 'Resolución B', version_id: null, page_count: 3 },
}

const record = (id, over = {}) => ({
  id, split: 'dev', category: 'in_scope', question: `¿Pregunta ${id}?`, expected_behavior: 'answer',
  gold: [{ document: 'res-a', pages: [5], section: 'Art. 5', note: 'Promedio 3.2' }],
  reference_answer: 'promedio igual o superior a 3.2', source: 'draft_from_corpus', validated: false, notes: 'n', ...over,
})
const rawEntry = (id, over = {}, position = 0) => ({ id, position, item: record(id), chat: null, imported_at: '2026-12-08T00:00:00Z', review: null, ...over })
const review = (decision, over = {}) => ({ decision, edited_item: null, comment: null, reviewed_at: '2026-12-08T01:00:00Z', updated_at: '2026-12-08T01:00:00Z', ...over })

function fakeFetch(handler) {
  const calls = []
  const fetcher = async (url, init) => {
    calls.push({ url, method: init.method, auth: init.headers?.Authorization, body: init.body ? JSON.parse(init.body) : undefined })
    const { status = 200, body = null, text } = await handler(url, init)
    return {
      status,
      json: async () => { if (body === null) throw new SyntaxError('empty'); return body },
      text: async () => text ?? JSON.stringify(body),
    }
  }
  return { fetcher, calls }
}

function session() {
  const s = useAdminSession()
  s.signIn('tok')
  return s
}

/* ---------- lib ---------- */

test('counts, effective item and filters (split, category, decision, folded search)', () => {
  const entries = [
    api.parseEntry(rawEntry('in-001')),
    api.parseEntry(rawEntry('in-002', { item: record('in-002', { split: 'test', category: 'validity' }), review: review('correct') })),
    api.parseEntry(rawEntry('in-003', { review: review('fix', { edited_item: record('in-003', { question: 'Requisitos de matrícula' }) }) })),
    api.parseEntry(rawEntry('in-004', { review: review('discard') })),
  ]
  assert.deepEqual(lib.countStates(entries), { total: 4, pending: 1, correct: 1, fix: 1, discard: 1 })
  assert.equal(lib.effectiveItem(entries[2]).question, 'Requisitos de matrícula')
  const f = over => lib.filterEntries(entries, { ...lib.DEFAULT_FILTERS, ...over }).map(e => e.id)
  assert.deepEqual(f({ split: 'test' }), ['in-002'])
  assert.deepEqual(f({ category: 'validity' }), ['in-002'])
  assert.deepEqual(f({ decision: 'pending' }), ['in-001'])
  assert.deepEqual(f({ query: 'MATRICULA' }), ['in-003'], 'sin tildes ni mayúsculas, sobre el ítem corregido')
})

test('literal check normalizes whitespace, hints accents and waits for unloaded pages', () => {
  const gold = [{ document: 'res-a', pages: [5, 6] }]
  const pages = { 'res-a:5': 'Tener un promedio\n igual   o superior a 3.2 en el último', 'res-a:6': 'otra' }
  const lookup = (d, p) => pages[`${d}:${p}`]
  assert.deepEqual(lib.literalCheck('promedio igual o superior a 3.2', gold, lookup), { status: 'literal', document: 'res-a', page: 5 })
  assert.equal(lib.literalCheck('Promedio igual', gold, lookup).status, 'folded')
  assert.equal(lib.literalCheck('no existe', gold, lookup).status, 'missing')
  assert.equal(lib.literalCheck('no existe', gold, () => undefined).status, 'pending')
  assert.equal(lib.literalCheck('  ', gold, lookup).status, 'empty')
  assert.equal(lib.literalCheck('(3.2)', gold, () => 'valor (3.2) exacto').status, 'literal', 'escapa regex')
})

test('highlight segments are plain text ranges (no HTML) with literal priority', () => {
  const item = { reference_answer: 'igual o superior a 3.2', gold: [] }
  const terms = lib.highlightTerms(item)
  assert.ok(terms.includes('superior') && terms.includes('3.2'))
  const { segments, matches } = lib.highlightSegments('Un promedio igual o superior a 3.2 <b>x</b>; superior.', terms, item.reference_answer)
  assert.equal(segments.map(s => s.text).join(''), 'Un promedio igual o superior a 3.2 <b>x</b>; superior.')
  assert.deepEqual(segments.filter(s => s.kind === 'literal').map(s => s.text), ['igual o superior a 3.2'])
  assert.deepEqual(segments.filter(s => s.kind === 'term').map(s => s.text), ['superior'])
  assert.equal(matches, 2)
  const accents = lib.highlightSegments('Matrícula académica', lib.highlightTerms({ gold: [{ note: 'matricula academica' }] }))
  assert.deepEqual(accents.segments.filter(s => s.kind === 'term').map(s => s.text), ['Matrícula', 'académica'])
})

test('page groups add ±1 neighbours inside the page range', () => {
  const groups = lib.pageGroups([{ document: 'res-a', pages: [1, 5] }, { document: 'res-b', pages: [3] }], DOCS)
  assert.deepEqual(groups[0], { document: 'res-a', slots: [{ page: 1, gold: true }, { page: 2, gold: false }, { page: 4, gold: false }, { page: 5, gold: true }, { page: 6, gold: false }] })
  assert.deepEqual(groups[1].slots.map(s => s.page), [2, 3])
})

test('citation hits and chat verdict', () => {
  const gold = [{ document: 'res-a', pages: [5] }]
  const cit = over => ({ document: 'res-a', document_title: 'A', section: null, page_start: 4, page_end: 6, quote: null, ...over })
  assert.equal(lib.citationHitsGold(cit(), gold), true)
  assert.equal(lib.citationHitsGold(cit({ page_start: 6, page_end: null }), gold), false)
  assert.equal(lib.citationHitsGold(cit({ document: null }), gold), false)
  const chat = (status, citations = []) => ({ status, reason: null, answer: 'x', referral: null, citations, captured_at: null, http: 200 })
  assert.equal(lib.chatVerdict(chat('answered', [cit()]), { expected_behavior: 'answer', gold }).ok, true)
  assert.equal(lib.chatVerdict(chat('answered', [cit({ document: 'res-b' })]), { expected_behavior: 'answer', gold }).ok, false)
  assert.equal(lib.chatVerdict(chat('answered'), { expected_behavior: 'abstain', gold: [] }).ok, false)
  assert.equal(lib.chatVerdict(chat('abstained'), { expected_behavior: 'abstain', gold: [] }).ok, true)
  assert.match(lib.chatVerdict({ ...chat('unavailable'), http: 503 }, { expected_behavior: 'answer', gold }).message, /503/)
  assert.equal(lib.chatVerdict(null, { expected_behavior: 'answer', gold }).ok, false)
})

test('fix form round-trips to an ordered record and validates like the schema', () => {
  const original = record('in-009', { history: undefined, expected_reason: undefined })
  delete original.history
  delete original.expected_reason
  const form = lib.formFromRecord(original)
  assert.equal(form.gold[0].pages, '5')
  form.gold[0].pages = '6, 7-8'
  form.gold.push({ document: 'res-b', pages: '2', section: '', note: '' })
  form.reference_answer = ''
  const out = lib.recordFromForm(form, original, DOCS)
  assert.deepEqual(Object.keys(out), ['id', 'split', 'category', 'question', 'expected_behavior', 'gold', 'source', 'validated', 'notes'])
  assert.deepEqual(out.gold[0].pages, [6, 7, 8])
  assert.deepEqual(out.gold[1], { document: 'res-b', pages: [2], section: null })
  assert.deepEqual(lib.validateForm(form, original, DOCS), [])

  form.gold[1].pages = '4'
  assert.ok(lib.validateForm(form, original, DOCS).some(m => /Fuera de 1..3/.test(m)))
  form.gold[1].pages = 'a'
  assert.ok(lib.validateForm(form, original, DOCS).some(m => /enteros/.test(m)))
  form.gold = []
  assert.ok(lib.validateForm(form, original, DOCS).some(m => /answer/.test(m)))
  form.expected_behavior = 'abstain'
  assert.deepEqual(lib.validateForm(form, original, DOCS), [])
  form.question = '   '
  assert.ok(lib.validateForm(form, original, DOCS).some(m => /500/.test(m)))
  const followUp = record('fu-1', { category: 'follow_up' })
  assert.ok(lib.validateRecord(followUp, DOCS).some(m => /historial/.test(m)))
  assert.ok(lib.validateRecord(record('x', { validated: true }), DOCS).some(m => /borrador/.test(m)))
  const abstain = lib.recordFromForm({ ...lib.formFromRecord(record('o', { expected_behavior: 'abstain', gold: [], expected_reason: 'out_of_scope' })), expected_behavior: 'answer' }, record('o', { expected_reason: 'out_of_scope' }), DOCS)
  assert.equal('expected_reason' in abstain, false, 'expected_reason solo en abstain')
})

test('keyboard: j/k/1/2/3, ignored while typing or with modifiers', () => {
  assert.equal(lib.keyAction({ key: 'j' }), 'next')
  assert.equal(lib.keyAction({ key: 'k', target: { tagName: 'DIV' } }), 'prev')
  assert.equal(lib.keyAction({ key: '1' }), 'correct')
  assert.equal(lib.keyAction({ key: '2' }), 'fix')
  assert.equal(lib.keyAction({ key: '3' }), 'discard')
  assert.equal(lib.keyAction({ key: '1', target: { tagName: 'textarea' } }), null)
  assert.equal(lib.keyAction({ key: 'j', target: { tagName: 'INPUT' } }), null)
  assert.equal(lib.keyAction({ key: 'j', target: { tagName: 'SELECT' } }), null)
  assert.equal(lib.keyAction({ key: 'j', target: { tagName: 'DIV', isContentEditable: true } }), null)
  assert.equal(lib.keyAction({ key: '1', ctrlKey: true }), null)
  assert.equal(lib.keyAction({ key: 'x' }), null)
  assert.equal(lib.keyAction({ key: '1', repeat: true }), null)
  assert.equal(lib.keyAction({ key: '1', isComposing: true }), null)
  assert.equal(lib.keyAction({ key: '1', editing: true }), null)
  const inside = role => ({ tagName: 'DIV', closest: sel => (sel.includes(`"${role}"`) ? {} : null) })
  for (const role of ['dialog', 'listbox', 'combobox']) assert.equal(lib.keyAction({ key: 'j', target: inside(role) }), null)
  assert.equal(lib.keyAction({ key: 'j', target: inside('none') }), 'next')
  assert.equal(lib.neighborId(['a', 'b', 'c'], 'b', 1), 'c')
  assert.equal(lib.neighborId(['a', 'b', 'c'], 'c', 1), 'c')
  assert.equal(lib.neighborId(['a', 'b'], 'zz', -1), 'a')
  assert.equal(lib.neighborId([], null, 1), null)
})

/* ---------- API client ---------- */

test('parsers: lenient snapshot, strict structure, fix review needs edited item', () => {
  const result = api.parseItems({
    items: [rawEntry('b', { chat: { status: 'answered', citations: [{ document: 'res-a', page_start: 5 }, 'x'] } }, 2), rawEntry('a', {}, 1)],
    documents: DOCS,
    summary: { total: 2 },
  })
  assert.deepEqual(result.entries.map(e => e.id), ['a', 'b'], 'ordenados por posición')
  const chat = result.entries[1].chat
  assert.equal(chat.reason, null)
  assert.equal(chat.citations.length, 1)
  assert.equal(chat.citations[0].page_end, null)
  assert.equal(result.documents['res-b'].version_id, null)
  assert.equal(result.skipped, 0)
  const lenient = api.parseItems({ items: [{ id: 'x', item: { id: 'x' } }, rawEntry('a', {}, 0)], documents: {} })
  assert.deepEqual(lenient.entries.map(e => e.id), ['a'], 'la entrada malformada se omite')
  assert.equal(lenient.skipped, 1)
  assert.equal(api.parseItems({ items: 'x', documents: {} }), null)
  assert.equal(api.parseReview(review('fix')), null)
  assert.equal(api.parseReview(review('maybe')), null)
  assert.equal(api.parseDocuments({ d: { title: 't', version_id: 'v', page_count: 0 } }), null)
})

test('client: bearer GET items, POST review, DELETE 204, text export and error envelope', async () => {
  const { fetcher, calls } = fakeFetch(async (url, init) => {
    if (url.endsWith('/eval/items')) return { body: { items: [rawEntry('in-001')], documents: DOCS, summary: {} } }
    if (url.includes('/eval/reviews/') && init.method === 'POST') return { body: { review: { item_id: 'in-001', ...review('correct') } } }
    if (init.method === 'DELETE') return { status: 204 }
    return { status: 404, body: { error: { code: 'eval_item_not_found', message: 'No existe.' } } }
  })
  const textCalls = []
  const textFetcher = async (url, init) => {
    textCalls.push({ url, auth: init.headers.Authorization })
    if (url.endsWith('/eval/export')) return { status: 200, text: async () => '{"id":"in-001"}\n', json: async () => null }
    return { status: 500, text: async () => '', json: async () => ({}) }
  }
  const client = api.createEvalAdminApi({ getToken: () => 'tok', fetcher, textFetcher })
  assert.equal((await client.items()).entries.length, 1)
  assert.equal((await client.saveReview('in 1', { decision: 'correct', comment: null })).decision, 'correct')
  assert.equal(calls[1].url, '/api/admin/eval/reviews/in%201')
  assert.equal(calls[1].method, 'POST', 'el proxy web no admite PUT')
  assert.equal(calls[1].auth, 'Bearer tok')
  assert.deepEqual(calls[1].body, { decision: 'correct', comment: null })
  await client.clearReview('in-001')
  assert.equal(await client.exportJsonl(), '{"id":"in-001"}\n')
  assert.equal(textCalls[0].auth, 'Bearer tok')
  await assert.rejects(client.documents(), err => err instanceof AdminApiError && err.code === 'eval_item_not_found' && err.message === 'No existe.')

  const failing = api.createEvalAdminApi({ getToken: () => 'tok', textFetcher: async () => ({ status: 401, text: async () => '', json: async () => ({ error: { code: 'unauthorized', message: 'Token.' } }) }) })
  await assert.rejects(failing.exportJsonl(), err => err.kind === 'unauthorized')
  const offline = api.createEvalAdminApi({ getToken: () => 'tok', textFetcher: async () => { throw new TypeError('down') } })
  await assert.rejects(offline.exportJsonl(), err => err.kind === 'network')
  await assert.rejects(api.createEvalAdminApi({ getToken: () => null, fetcher }).items(), err => err.kind === 'unauthorized')
})

/* ---------- composable ---------- */

function fakeApi(over = {}) {
  const calls = []
  return {
    calls,
    items: async () => api.parseItems({ items: [rawEntry('a', {}, 0), rawEntry('b', { item: record('b', { split: 'test' }) }, 1), rawEntry('c', {}, 2)], documents: DOCS }),
    documents: async () => DOCS,
    saveReview: async (id, input) => { calls.push(['save', id, input]); return { ...review(input.decision), edited_item: input.edited_item ?? null, comment: input.comment ?? null, reviewed_at: 'server' } },
    clearReview: async id => { calls.push(['clear', id]) },
    exportJsonl: async () => 'x\n',
    ...over,
  }
}

test('composable: setDecision sets and never toggles back to pending', async () => {
  const fake = fakeApi()
  const ev = useEvalReview({ session: session(), api: fake })
  await ev.load()
  assert.equal((await ev.setDecision('a', 'correct', null)).ok, true)
  assert.equal((await ev.setDecision('a', 'correct', null)).ok, true)
  assert.equal(ev.entries.value[0].review.decision, 'correct')
  assert.equal(fake.calls.filter(c => c[0] === 'save').length, 1)
  assert.equal(fake.calls.some(c => c[0] === 'clear'), false)
  await ev.setDecision('a', 'discard', null)
  assert.equal(ev.entries.value[0].review.decision, 'discard')
})

test('composable: load selects first, filters keep selection visible, j/k move', async () => {
  const ev = useEvalReview({ session: session(), api: fakeApi(), pagesApi: { getPage: async () => ({ text: '' }) } })
  assert.equal(await ev.load(), true)
  assert.equal(ev.selectedId.value, 'a')
  ev.setFilters({ split: 'test' })
  assert.deepEqual(ev.visible.value.map(e => e.id), ['b'])
  assert.equal(ev.selectedId.value, 'b')
  ev.setFilters({ split: 'all' })
  assert.equal(ev.move(1), 'c')
  assert.equal(ev.move(-2), 'a')
})

test('composable: optimistic save keeps server review; rollback on error; toggle clears', async () => {
  let release
  const gate = new Promise(resolve => { release = resolve })
  const fake = fakeApi()
  const slow = { ...fake, saveReview: async (id, input) => { await gate; return fake.saveReview(id, input) } }
  const ev = useEvalReview({ session: session(), api: slow, now: () => 'local' })
  await ev.load()
  const pending = ev.toggle('a', 'correct', '  ')
  assert.equal(ev.entries.value[0].review.decision, 'correct', 'optimista')
  assert.equal(ev.entries.value[0].review.reviewed_at, 'local')
  assert.equal(ev.counts.value.correct, 1)
  assert.equal((await ev.toggle('a', 'discard', null)).ok, false, 'ocupado')
  release()
  assert.equal((await pending).ok, true)
  assert.equal(ev.entries.value[0].review.reviewed_at, 'server')
  assert.equal(fake.calls[0][2].comment, null, 'comentario vacío → null')

  assert.equal((await ev.toggle('a', 'correct', null)).ok, true)
  assert.equal(ev.entries.value[0].review, null)
  assert.deepEqual(fake.calls.at(-1), ['clear', 'a'])

  const broken = useEvalReview({
    session: session(),
    api: fakeApi({ saveReview: async () => { throw new AdminApiError('server', 'Ítem inválido.', 422, 'invalid_item') } }),
  })
  await broken.load()
  const result = await broken.toggle('b', 'discard', 'nota')
  assert.deepEqual(result, { ok: false, message: 'Ítem inválido.' })
  assert.equal(broken.entries.value[1].review, null, 'revertido')
})

test('composable: fix requires a valid edited item; clear rolls back; comment needs a decision', async () => {
  const fake = fakeApi()
  const ev = useEvalReview({ session: session(), api: fake })
  await ev.load()
  assert.equal((await ev.save('a', 'fix', null, null)).ok, false)
  assert.equal((await ev.save('a', 'fix', record('a', { gold: [] }), null)).ok, false, 'answer sin oro')
  assert.equal((await ev.save('a', 'fix', record('zz'), null)).ok, false, 'otro id')
  assert.equal(fake.calls.length, 0)
  const fixed = record('a', { question: 'Nueva' })
  assert.equal((await ev.save('a', 'fix', fixed, 'ok')).ok, true)
  assert.equal(ev.entries.value[0].review.edited_item.question, 'Nueva')
  assert.equal((await ev.saveComment('a', 'otro')).ok, true)
  assert.equal(fake.calls.at(-1)[2].edited_item.question, 'Nueva', 'conserva la corrección')
  assert.equal((await ev.saveComment('b', 'x')).ok, false)

  const failing = useEvalReview({ session: session(), api: fakeApi({ clearReview: async () => { throw new AdminApiError('network', 'Sin red.') } }) })
  await failing.load()
  await failing.save('a', 'correct', null, null)
  assert.equal((await failing.clear('a')).ok, false)
  assert.equal(failing.entries.value[0].review.decision, 'correct', 'revertido')
})

test('composable: pages are cached per version, no version and errors are reported', async () => {
  const asked = []
  const ev = useEvalReview({
    session: session(),
    api: fakeApi(),
    pagesApi: { getPage: async (version, page) => { asked.push(`${version}:${page}`); if (page === 9) throw new AdminApiError('server', 'Sin texto.', 404); return { text: `texto ${page}` } } },
  })
  await ev.load()
  await ev.loadPage('res-a', 5)
  await ev.loadPage('res-a', 5)
  assert.deepEqual(asked, ['v-a:5'])
  assert.equal(ev.pageText('res-a', 5), 'texto 5')
  assert.equal(ev.pageState('res-b', 1), 'no_version')
  await ev.loadPage('res-b', 1)
  assert.equal(asked.length, 1)
  await ev.loadPage('res-a', 9)
  assert.deepEqual(ev.pageState('res-a', 9), { state: 'error', message: 'Sin texto.' })
  assert.equal(ev.pageText('res-a', 9), undefined)
  assert.deepEqual(await ev.exportJsonl(), { ok: true, text: 'x\n' })
})

test('composable: unauthorized load signs out', async () => {
  const s = session()
  const ev = useEvalReview({ session: s, api: fakeApi({ items: async () => { throw new AdminApiError('unauthorized', 'Token inválido.', 401) } }) })
  assert.equal(await ev.load(), false)
  assert.equal(ev.error.value, 'Token inválido.')
  assert.equal(s.authenticated.value, false)
})
