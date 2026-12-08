import { test } from 'node:test'
import assert from 'node:assert/strict'
import { effectScope } from 'vue'
import { loadSrc } from './support/load.mjs'

const [faqApi, faq, { useFaqCuration }, { useAdminSession }, { AdminApiError }] = await loadSrc(
  'admin/services/faqAdminApi', 'admin/lib/faq', 'admin/composables/useFaqCuration',
  'admin/composables/useAdminSession', 'admin/services/adminApi')

const raw = (id, over = {}) => ({ id, source: 'auto', signature: `sig-${id}`, question: `¿Pregunta ${id}?`, auto_question: null,
  edited: false, category: 'apoyos', status: 'approved', pinned: false, position: null, ask_count: 5, distinct_clients: 3,
  answered_rate: 0.8, up_votes: 1, down_votes: 0, clicks: 2, last_asked_at: '2026-12-07T00:00:00Z', stats_at: null,
  created_at: 'x', updated_at: 'x', reviewed_at: null, aliases: [], ...over })
const entry = (id, over) => faqApi.parseFaqEntry(raw(id, over))

function fakeFetch(handler) {
  const calls = []
  const fetcher = async (url, init) => {
    calls.push({ url, init, body: init.body ? JSON.parse(init.body) : undefined })
    const { status = 200, body = null } = await handler(url, init)
    return { status, json: async () => { if (body === null) throw new SyntaxError('empty'); return body } }
  }
  return { fetcher, calls }
}

function session() {
  const s = useAdminSession()
  s.signIn('tok')
  return s
}

test('validators: FAQ entries (0/1 flags), list with publish mode, public FAQ with privacy', () => {
  const e = faqApi.parseFaqEntry(raw('a', { edited: 1, pinned: 0 }))
  assert.equal(e.edited, true)
  assert.equal(e.pinned, false)
  assert.equal(faqApi.parseFaqEntry(raw('a', { status: 'published' })), null)
  assert.equal(faqApi.parseFaqEntry(raw('a', { ask_count: -1 })), null)
  assert.equal(faqApi.parseFaqList({ entries: [raw('a')] }).publishMode, 'auto')
  assert.equal(faqApi.parseFaqList({ entries: [], publish_mode: 'review' }).publishMode, 'review')
  const pub = faqApi.parsePublicFaq({ generated_at: 'x', source: 'seed', categories: [{ id: 'becas', label: 'Becas', questions: [{ id: 'q', text: '¿Q?' }] }],
    suggestions: [], privacy: { controller: 'Unitrópico', contact_email: '  ', policy_url: null, retention_days: 180 } })
  assert.equal(pub.privacy.contact_email, null, 'vacío = pendiente')
  assert.equal(pub.privacy.retention_days, 180)
  assert.equal(faqApi.parsePublicFaq({ generated_at: 'x', categories: [{ id: 1 }] }), null)
})

test('question text is trimmed, collapsed and limited to 3..200', () => {
  assert.deepEqual(faq.validateQuestion('   ¿Hay   becas?  '), { ok: true, value: '¿Hay becas?' })
  assert.equal(faq.validateQuestion(' a ').ok, false)
  assert.equal(faq.validateQuestion('x'.repeat(201)).ok, false)
  assert.equal(faq.validateQuestion('x'.repeat(200)).ok, true)
})

test('actions map to the right PATCH bodies; delete only for manual entries', () => {
  assert.deepEqual(faq.patchFor('approve'), { status: 'approved' })
  assert.deepEqual(faq.patchFor('hide'), { status: 'hidden' })
  assert.deepEqual(faq.patchFor('unhide'), { status: 'approved' })
  assert.deepEqual(faq.patchFor('pin'), { pinned: true })
  assert.deepEqual(faq.patchFor('unpin'), { pinned: false })
  assert.deepEqual(faq.actionsFor(entry('a', { status: 'candidate' })), ['approve', 'hide', 'pin'])
  assert.deepEqual(faq.actionsFor(entry('a', { pinned: true })), ['hide', 'unpin'])
  assert.deepEqual(faq.actionsFor(entry('a', { status: 'hidden' })), ['unhide'])
  assert.equal(faq.canDelete(entry('m', { source: 'manual', signature: null })), true)
  assert.equal(faq.canDelete(entry('s', { source: 'seed', signature: null })), false)
  assert.equal(faq.canDelete(entry('a')), false)
  assert.match(faq.faqErrorMessage('faq_not_deletable', 'x'), /ocúltalas/)
  assert.equal(faq.faqErrorMessage(null, 'fallback'), 'fallback')
})

test('public order and reorder patches stay within the pinned group', () => {
  const list = [entry('c', { ask_count: 9 }), entry('b', { position: 2 }), entry('p', { pinned: true }), entry('a', { position: 1 })]
  assert.deepEqual(faq.sortPublic(list).map(e => e.id), ['p', 'a', 'b', 'c'])
  assert.deepEqual(faq.movePatches(list, 'c', -1), [{ id: 'c', position: 2 }, { id: 'b', position: 3 }], 'solo las dos implicadas')
  const swap = [entry('x', { position: 5 }), entry('y', { position: 9 }), entry('z', { position: 20 })]
  assert.deepEqual(faq.movePatches(swap, 'y', -1), [{ id: 'y', position: 5 }, { id: 'x', position: 9 }], 'intercambia posiciones')
  assert.deepEqual(faq.movePatches(swap, 'x', 1), [{ id: 'y', position: 5 }, { id: 'x', position: 9 }])
  const nulls = [entry('m', { ask_count: 5 }), entry('n', { ask_count: 3 }), entry('o', { ask_count: 1 })]
  assert.deepEqual(faq.movePatches(nulls, 'o', -1), [{ id: 'o', position: 1 }, { id: 'n', position: 2 }], 'sin posición: asigna solo a las dos')
  const tied = [entry('t1', { position: 4, ask_count: 9 }), entry('t2', { position: 4, ask_count: 1 }), entry('t3', { position: 5 })]
  assert.deepEqual(faq.movePatches(tied, 't2', -1), [{ id: 't2', position: 1 }, { id: 't1', position: 2 }])
  assert.deepEqual(faq.movePatches(list, 'a', -1), [], 'no cruza al grupo de fijadas')
  assert.deepEqual(faq.movePatches(list, 'p', 1), [], 'fijada única')
  assert.deepEqual(faq.movePatches(list, 'zzz', 1), [])
  assert.deepEqual(faq.mergeTargets([...list, entry('h', { status: 'hidden' })], 'a').map(e => e.id), ['p', 'b', 'c'])
})

test('privacy rows show pending hints for empty values; interaction ids are validated', () => {
  const rows = faq.privacyRows({ controller: 'Unitrópico – Bienestar Universitario', contact_email: null, policy_url: 'javascript:alert(1)', retention_days: 180 })
  assert.deepEqual(rows.map(r => r.value), ['Unitrópico – Bienestar Universitario', null, 'javascript:alert(1)', '180 días'])
  assert.equal(rows[2].href, null, 'solo enlaces https')
  assert.equal(faq.privacyRows(null).every(r => r.value === null), true)
  assert.equal(faq.parseInteractionId(`  ${'AB'.repeat(16)} `), 'ab'.repeat(16))
  assert.equal(faq.parseInteractionId('abc'), null)
})

test('client: merge sends {into}, create posts trimmed fields, delete 409 keeps code', async () => {
  const { fetcher, calls } = fakeFetch((url, init) => {
    if (init.method === 'DELETE') return { status: 409, body: { error: { code: 'faq_not_deletable', message: 'No.' } } }
    if (url.endsWith('/merge')) return { body: raw('b') }
    if (init.method === 'POST') return { status: 201, body: raw('m', { source: 'manual', signature: null }) }
    if (url.includes('/api/faq?') || url.endsWith('/admin/faq?status=all')) return { body: { entries: [raw('a')], publish_mode: 'auto' } }
    return { body: raw('a', { pinned: true }) }
  })
  const api = faqApi.createFaqAdminApi({ getToken: () => 'tok', fetcher })
  assert.equal((await api.merge('a', 'b')).id, 'b')
  assert.deepEqual(calls[0].body, { into: 'b' })
  assert.match(calls[0].url, /\/api\/admin\/faq\/a\/merge$/)
  await api.create({ question: '¿Hola?', category: 'otros', pinned: false })
  assert.equal(calls[1].init.headers['Content-Type'], 'application/json')
  await assert.rejects(api.remove('a'), err => err instanceof AdminApiError && err.code === 'faq_not_deletable')
  assert.equal((await api.list()).entries.length, 1)
  assert.equal((await api.patch('a', { pinned: true })).pinned, true)
  assert.deepEqual(calls.at(-1).body, { pinned: true })
})

test('optimistic update rolls back on failure and surfaces the server message', async () => {
  let fail = true
  const patches = []
  const api = {
    list: async () => ({ entries: [entry('a'), entry('b')], publishMode: 'auto' }),
    patch: async (id, body) => {
      patches.push([id, body])
      if (fail) throw new AdminApiError('server', 'Conflicto', 409, 'conflict')
      return entry(id, body)
    },
  }
  const scope = effectScope()
  const f = scope.run(() => useFaqCuration({ session: session(), api }))
  await f.load()
  const pending = f.act(f.entries.value[0], 'hide')
  assert.equal(f.entries.value[0].status, 'hidden', 'aplicado antes de la respuesta')
  assert.equal(f.busy.value.a, 'Ocultar')
  const result = await pending
  assert.deepEqual(result, { ok: false, message: 'Conflicto' })
  assert.equal(f.entries.value[0].status, 'approved', 'revertido')
  assert.equal(f.busy.value.a, undefined)
  fail = false
  assert.equal((await f.editQuestion(f.entries.value[1], '  Nuevo   texto ')).ok, true)
  assert.deepEqual(patches.at(-1), ['b', { question: 'Nuevo texto' }])
  assert.equal((await f.editQuestion(f.entries.value[1], 'x')).ok, false, 'validación local sin PATCH')
  assert.equal(patches.length, 2)
  scope.stop()
})

test('composable: move sends positions, merge refreshes, remove only for manual', async () => {
  const calls = []
  let entries = [entry('a', { position: 1 }), entry('b', { position: 2 }), entry('m', { source: 'manual', signature: null, position: 3 })]
  const api = {
    list: async () => ({ entries, publishMode: 'auto' }),
    patch: async (id, body) => { calls.push(['patch', id, body]); return { ...entries.find(e => e.id === id), ...body } },
    merge: async (id, into) => { calls.push(['merge', id, into]); entries = entries.map(e => (e.id === id ? { ...e, status: 'hidden' } : e)); return entries.find(e => e.id === into) },
    remove: async id => { calls.push(['remove', id]) },
  }
  const scope = effectScope()
  const f = scope.run(() => useFaqCuration({ session: session(), api }))
  await f.load()
  assert.equal((await f.move(f.entries.value.find(e => e.id === 'b'), -1)).ok, true)
  assert.deepEqual(calls.filter(c => c[0] === 'patch').map(c => [c[1], c[2].position]), [['b', 1], ['a', 2]])
  assert.deepEqual(f.byStatus('approved').map(e => e.id), ['b', 'a', 'm'])
  assert.equal((await f.merge(f.entries.value.find(e => e.id === 'a'), 'b')).ok, true)
  assert.deepEqual(calls.find(c => c[0] === 'merge'), ['merge', 'a', 'b'])
  assert.equal(f.counts.value.hidden, 1)
  const auto = f.entries.value.find(e => e.id === 'b')
  assert.equal((await f.remove(auto)).ok, false)
  assert.equal(calls.some(c => c[0] === 'remove' && c[1] === 'b'), false)
  assert.equal((await f.remove(f.entries.value.find(e => e.id === 'm'))).ok, true)
  assert.equal(f.entries.value.some(e => e.id === 'm'), false)
  scope.stop()
})
