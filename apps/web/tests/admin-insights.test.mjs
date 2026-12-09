import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { URLSearchParams } from 'node:url'
import { effectScope } from 'vue'
import { parse, compileScript, compileTemplate } from 'vue/compiler-sfc'
import { loadSrc, srcRoot } from './support/load.mjs'

const [insightsApi, lib, { useInsights, useFeedback }, { useAdminSession }, { AdminApiError }, views] = await loadSrc(
  'admin/services/insightsApi', 'admin/lib/insights', 'admin/composables/useInsights',
  'admin/composables/useAdminSession', 'admin/services/adminApi', 'admin/lib/views')

const run = { id: 3, trigger_kind: 'admin', started_at: '2026-12-07T06:17:03.123Z', finished_at: '2026-12-07T06:17:04Z',
  status: 'succeeded', purged_rows: 2, groups_seen: 10, candidates_new: 1, entries_updated: 4, error_code: null }
const summary = (over = {}) => ({
  window_days: 7,
  totals: { questions: 10, answered: 6, abstained: 3, unavailable: 1, small_talk: 1, out_of_scope: 1,
    abstention_rate: 0.2222, unavailable_rate: 0.1, followup_rate: 0.1, opted_out: 0,
    feedback_up: 3, feedback_down: 1, satisfaction_rate: 0.75 },
  latency_ms: { p50: 2100, p95: 6400 },
  tokens: { total: 1000, per_answer_avg: 166.7 },
  daily: [{ date: '2026-12-05', questions: 4, answered: 3, abstained: 1, unavailable: 0 }],
  reasons: [{ reason: 'no_evidence', count: 2 }],
  top_documents: [{ document_id: 'doc_x', title: null, citations: 5 }],
  last_run: run,
  ...over,
})
const interaction = (id, over = {}) => ({ id, created_at: '2026-12-07T06:00:00Z', question: 'hola', retrieval_question: null,
  status: 'answered', reason: null, source: 'typed', is_followup: false, citation_count: 1, cited_document_ids: ['doc_x'],
  latency_ms: 1200, total_tokens: null, feedback: { rating: -1, reason: 'outdated' }, ...over })

function fakeFetch(handler) {
  const calls = []
  const fetcher = async (url, init) => {
    calls.push({ url, init })
    const { status = 200, body = null } = await handler(url, init)
    return { status, json: async () => { if (body === null) throw new SyntaxError('empty'); return body } }
  }
  return { fetcher, calls }
}

test('validators accept the contract shapes and reject broken ones', () => {
  const parsed = insightsApi.parseAnalyticsSummary(summary())
  assert.equal(parsed.totals.small_talk, 1)
  assert.equal(parsed.last_run.status, 'succeeded')
  assert.equal(insightsApi.parseAnalyticsSummary(summary({ tokens: null })).tokens, null)
  assert.equal(insightsApi.parseAnalyticsSummary(summary({ latency_ms: { p50: null, p95: null } })).latency_ms.p50, null)
  assert.equal(insightsApi.parseAnalyticsSummary(summary({ daily: [{ date: 'x', questions: -1, answered: 0, abstained: 0 }] })), null)
  assert.equal(insightsApi.parseAnalyticsSummary(summary({ last_run: { id: 1, status: 'weird', started_at: 'x' } })), null)
  assert.equal(insightsApi.parseAnalyticsSummary({ totals: {} }), null)

  const item = insightsApi.parseInteraction(interaction('a'.repeat(32), { is_followup: 1, cited_document_ids: '["d1","d2"]' }))
  assert.equal(item.is_followup, true)
  assert.deepEqual(item.cited_document_ids, ['d1', 'd2'])
  assert.equal(insightsApi.parseInteraction(interaction('x', { feedback: { rating: 2, reason: null } })), null)
  assert.deepEqual(insightsApi.parseInteractionPage({ items: [], next_cursor: null }), { items: [], next_cursor: null })
  assert.equal(insightsApi.parseQuestionGroupList({ groups: [{ signature: 's', example: null, count: 3 }], total: 1 }).groups[0].faq_id, null)
  assert.equal(insightsApi.parseHealth({ d1: 'ok', rag: 'error', last_run: null }).rag, 'error')
  assert.equal(insightsApi.parseRecompute(run).id, 3)
})

test('interactions query: `all` omits rating, `any`/`none` are sent, q trimmed to 100', () => {
  assert.equal(insightsApi.interactionsQuery({ rating: 'all', status: 'all' }), '')
  assert.match(insightsApi.interactionsQuery({ rating: 'any' }), /rating=any/)
  assert.match(insightsApi.interactionsQuery({ rating: 'none', days: 7 }), /days=7&rating=none/)
  const q = new URLSearchParams(insightsApi.interactionsQuery({ q: `  ${'á'.repeat(150)} `, limit: 500 }).slice(1))
  assert.equal(q.get('q').length, 100)
  assert.equal(q.get('limit'), '100')
})

test('client sends Bearer, handles 204 delete, error envelopes and 401', async () => {
  const { fetcher, calls } = fakeFetch(url => {
    if (url.includes('/interactions/') && url.endsWith('a'.repeat(32))) return { status: 204 }
    if (url.includes('/interactions/')) return { status: 404, body: { error: { code: 'not_found', message: 'No existe.' } } }
    if (url.includes('/summary')) return { status: 401, body: { error: { code: 'unauthorized', message: 'Token inválido' } } }
    return { body: { items: [interaction('b'.repeat(32))], next_cursor: 'c1' } }
  })
  const api = insightsApi.createInsightsApi({ getToken: () => 'tok', fetcher })
  await api.deleteInteraction('a'.repeat(32))
  assert.equal(calls[0].init.method, 'DELETE')
  assert.equal(calls[0].init.headers.Authorization, 'Bearer tok')
  await assert.rejects(api.deleteInteraction('c'.repeat(32)), err => err.status === 404 && err.message === 'No existe.')
  await assert.rejects(api.summary(30), err => err.kind === 'unauthorized')
  const page = await api.interactions({ rating: 'down', q: 'beca' })
  assert.equal(page.next_cursor, 'c1')
  assert.match(calls.at(-1).url, /\/api\/admin\/interactions\?rating=down&q=beca/)
  assert.doesNotMatch(calls.map(c => c.url).join(' '), /tok/)
})

test('percent formatting handles zero denominators and small values', () => {
  assert.equal(lib.ratio(1, 0), null)
  assert.equal(lib.formatPercent(null), '—')
  assert.equal(lib.formatPercent(0), '0 %')
  assert.equal(lib.formatPercent(0.0525), '5,3 %')
  assert.equal(lib.formatPercent(0.756), '76 %')
  assert.equal(lib.formatPercent(1.4), '100 %')
  assert.equal(lib.formatMs(850), '850 ms')
  assert.equal(lib.formatMs(2400), '2,4 s')
  assert.equal(lib.formatMs(null), '—')
  const zero = { questions: 0, answered: 0, abstained: 0, unavailable: 0, small_talk: 0, out_of_scope: 0, abstention_rate: null,
    unavailable_rate: null, followup_rate: null, opted_out: 0, feedback_up: 0, feedback_down: 0, satisfaction_rate: null }
  assert.deepEqual(lib.rates(zero), { answered: null, abstained: null, unavailable: null, satisfaction: null, feedbackShare: null })
  assert.equal(lib.abstainedHint({ ...zero, abstained: 3, small_talk: 1 }), '2 abstenciones (sin contar 1 saludos)')
  assert.equal(lib.abstainedHint({ ...zero, abstained: 3 }), '3 abstenciones')
  const r = lib.rates({ ...zero, questions: 10, answered: 6, abstained: 3, small_talk: 1, feedback_up: 1, feedback_down: 1 })
  assert.equal(r.answered, 6 / 9, 'excluye saludos del denominador')
  assert.equal(r.abstained, 2 / 9)
  assert.equal(r.satisfaction, 0.5)
})

test('daily series: gaps filled, nice scale, stacked bars with 2 px gaps and accessible description', () => {
  const days = lib.fillDays([{ date: '2026-12-05', questions: 4, answered: 3, abstained: 1, unavailable: 0 }], 3, '2026-12-06')
  assert.deepEqual(days.map(d => [d.date, d.questions]), [['2026-12-04', 0], ['2026-12-05', 4], ['2026-12-06', 0]])
  assert.deepEqual(lib.niceScale(0), { max: 1, ticks: [0, 1] })
  assert.deepEqual(lib.niceScale(7).ticks, [0, 2, 4, 6, 8])
  const layout = lib.layoutBars(days, { width: 332, height: 200 })
  assert.equal(layout.bars.length, 3)
  assert.deepEqual(layout.bars[0].segments, [], 'sin segmentos para días vacíos')
  const [answered, abstained] = layout.bars[1].segments
  assert.deepEqual([answered.key, abstained.key], ['answered', 'abstained'])
  assert.ok(Math.abs(answered.y - (abstained.y + abstained.height) - 2) < 1e-9, 'hueco de 2 px entre segmentos')
  assert.equal(layout.bars[1].width, 98)
  assert.match(lib.describeDaily(days), /3 días: 4 en total, máximo 4 el 5 dic/)
  assert.match(lib.describeDaily([]), /sin preguntas/)
  assert.match(lib.topRoundedPath(0, 0, 10, 20), /^M0,20V4Q0,0 4,0H6Q10,0 10,4V20Z$/)
})

test('labels: reasons, maintenance run summary', () => {
  assert.equal(lib.reasonLabel('no_evidence'), 'Sin evidencia en los documentos')
  assert.equal(lib.reasonLabel('weird_code'), 'weird_code')
  assert.equal(lib.reasonLabel(null), 'Sin motivo')
  assert.match(lib.runLabel(null), /Aún no/)
  assert.match(lib.runLabel(run), /manual: 2026-12-07 06:17 UTC · 10 grupos, 1 nuevas, 4 actualizadas, 2 registros purgados/)
  assert.match(lib.runLabel({ ...run, status: 'failed', error_code: 'D1Error' }), /falló: D1Error/)
})

function session() {
  const s = useAdminSession()
  s.signIn('tok')
  return s
}

test('useInsights: loads summary + top questions + gaps; 401 returns to login', async () => {
  const seen = []
  const api = {
    summary: async days => { seen.push(['summary', days]); return insightsApi.parseAnalyticsSummary(summary()) },
    questions: async q => { seen.push(['questions', q.status]); return { groups: [], total: 0 } },
  }
  const scope = effectScope()
  const s = session()
  const insights = scope.run(() => useInsights({ session: s, api }))
  assert.equal(await insights.setDays(7), true)
  assert.deepEqual(seen, [['summary', 7], ['questions', 'all'], ['questions', 'abstained']])
  assert.equal(insights.summary.value.totals.questions, 10)
  assert.equal(insights.loading.value, false)

  const bad = { summary: async () => { throw new AdminApiError('unauthorized', 'Token inválido', 401) }, questions: async () => ({ groups: [], total: 0 }) }
  const s2 = session()
  const failing = scope.run(() => useInsights({ session: s2, api: bad }))
  assert.equal(await failing.load(), false)
  assert.equal(failing.error.value, 'Token inválido')
  assert.equal(s2.getToken(), null)
  scope.stop()
})

test('recompute is single-flight (button disabled while running) and maps 409', async () => {
  let release
  const api = {
    summary: async () => insightsApi.parseAnalyticsSummary(summary()),
    questions: async () => ({ groups: [], total: 0 }),
    recompute: () => new Promise(resolve => { release = resolve }),
  }
  const scope = effectScope()
  const insights = scope.run(() => useInsights({ session: session(), api }))
  const first = insights.recompute()
  assert.equal(insights.recomputing.value, true)
  assert.equal((await insights.recompute()).ok, false, 'segunda pulsación rechazada')
  release(run)
  assert.equal((await first).ok, true)
  assert.equal(insights.recomputing.value, false)
  const conflict = scope.run(() => useInsights({ session: session(), api: { ...api,
    recompute: async () => { throw new AdminApiError('server', 'x', 409, 'run_in_progress') } } }))
  assert.match((await conflict.recompute()).message, /Ya hay un recálculo en curso/)
  scope.stop()
})

test('useFeedback: filters go to the API, pagination dedupes, delete removes the row', async () => {
  const queries = []
  const deleted = []
  const api = {
    interactions: async query => {
      queries.push(query)
      return query.cursor
        ? { items: [interaction('a'.repeat(32)), interaction('c'.repeat(32))], next_cursor: null }
        : { items: [interaction('a'.repeat(32)), interaction('b'.repeat(32))], next_cursor: 'n1' }
    },
    deleteInteraction: async id => {
      if (id === 'f'.repeat(32)) throw new AdminApiError('server', 'No existe.', 404, 'not_found')
      deleted.push(id)
    },
  }
  const scope = effectScope()
  const fb = scope.run(() => useFeedback({ session: session(), api }))
  fb.rating.value = 'up'
  fb.q.value = 'beca'
  await fb.load()
  assert.deepEqual([queries[0].rating, queries[0].q], ['up', 'beca'])
  await fb.loadMore()
  assert.equal(queries[1].cursor, 'n1')
  assert.deepEqual(fb.items.value.map(i => i.id[0]), ['a', 'b', 'c'])
  assert.equal(fb.nextCursor.value, null)
  const ok = await fb.remove('b'.repeat(32))
  assert.equal(ok.ok, true)
  assert.deepEqual(deleted, ['b'.repeat(32)])
  assert.deepEqual(fb.items.value.map(i => i.id[0]), ['a', 'c'])
  assert.match((await fb.remove('f'.repeat(32))).message, /No existe un registro/)
  scope.stop()
})

test('views map to hashes without leaking anything else', () => {
  assert.equal(views.viewFromHash('#analitica'), 'analytics')
  assert.equal(views.viewFromHash('#comentarios'), 'feedback')
  assert.equal(views.viewFromHash('#token=abc'), 'documents')
  assert.equal(views.hashForView('faq'), '#preguntas-frecuentes')
  assert.deepEqual(views.ADMIN_VIEWS.map(v => v.label), ['Documentos', 'Analítica', 'Preguntas frecuentes', 'Comentarios', 'Evaluación'])
})

const newSfcs = ['AnalyticsPanel.vue', 'FeedbackPanel.vue', 'KpiTile.vue', 'DailyBars.vue', 'PanelShell.vue', 'ConfirmDialog.vue',
  'FaqCurationPanel.vue', 'FaqEntryRow.vue', 'DataRightsCard.vue', 'AdminPanel.vue', 'AdminSidebar.vue']

test('new admin SFCs compile; chart is an accessible image with a table alternative', async () => {
  for (const name of newSfcs) {
    const file = join(srcRoot, 'admin/components', name)
    const { descriptor, errors } = parse(await readFile(file, 'utf8'), { filename: file })
    assert.deepEqual(errors, [], name)
    assert.ok(compileScript(descriptor, { id: file, inlineTemplate: true }).content.length > 0)
    assert.deepEqual(compileTemplate({ source: descriptor.template.content, filename: file, id: file,
      compilerOptions: { isTS: true } }).errors, [], name)
    assert.doesNotMatch(descriptor.source, /v-html|localStorage|sessionStorage|console\./, name)
  }
  const bars = await readFile(join(srcRoot, 'admin/components/DailyBars.vue'), 'utf8')
  assert.match(bars, /role="img"/)
  assert.match(bars, /:aria-label="label"/)
  assert.match(bars, /Ver tabla/)
  assert.match(bars, /<table/)
  const analytics = await readFile(join(srcRoot, 'admin/components/AnalyticsPanel.vue'), 'utf8')
  assert.match(analytics, /:disabled="insights\.recomputing\.value"/)
  const feedback = await readFile(join(srcRoot, 'admin/components/FeedbackPanel.vue'), 'utf8')
  assert.match(feedback, /<ConfirmDialog/)
})
