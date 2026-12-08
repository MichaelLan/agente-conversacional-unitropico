import { test } from 'node:test'
import assert from 'node:assert/strict'
import { loadSrc } from './support/load.mjs'

const [{ useChat }, { HttpError, RequestAbortedError }, faq, storage] =
  await loadSrc('composables/useChat', 'services/http', 'data/faq', 'lib/chat-storage')

const ID = '0123456789abcdef0123456789abcdef'

/** Web storage en memoria. */
function memoryStorage(initial = {}) {
  const data = new Map(Object.entries(initial))
  return {
    data,
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => { data.set(key, String(value)) },
    removeItem: key => { data.delete(key) },
  }
}
const memoryStorages = () => ({ session: memoryStorage(), local: memoryStorage() })

/** useChat sin almacenamiento del navegador por defecto (tests aislados). */
const makeChat = (options = {}) => useChat({ storages: null, ...options })

const answered = text => ({ status: 'answered', answer: text, reason: null, citations: [{
  chunk_id: 'c', document_id: 'd', document_title: 'Doc', version_id: 'v', version_label: null,
  section: null, page_start: 1, page_end: 1, quote: 'q' }], referral: null })

function fakeServer(...replies) {
  const calls = []
  const metas = []
  const request = (body, signal, meta) => {
    calls.push(body)
    metas.push(meta)
    const next = replies.shift()
    if (next === 'hang') {
      return new Promise((_, reject) => signal.addEventListener('abort', () => reject(new RequestAbortedError())))
    }
    if (next instanceof Error) return Promise.reject(next)
    return Promise.resolve(next?.result ? next : { result: next, interactionId: null })
  }
  return { calls, metas, request }
}

test('send → answered sends trimmed question and bounded history', async () => {
  const server = fakeServer(answered('uno'), answered('dos'))
  const chat = makeChat({ request: server.request })
  assert.equal(await chat.send('  primera  '), true)
  assert.equal(chat.status.value, 'ready')
  assert.deepEqual(server.calls[0], { question: 'primera', history: [] })
  await chat.send('segunda')
  assert.deepEqual(server.calls[1].history, [
    { role: 'user', content: 'primera' }, { role: 'assistant', content: 'uno' },
  ])
  assert.deepEqual(chat.messages.value.map(m => m.role), ['user', 'assistant', 'user', 'assistant'])
})

test('send → abstained renders the referral; invalid input is ignored', async () => {
  const server = fakeServer({ status: 'abstained', answer: null, reason: 'no_evidence', citations: [], referral: 'Acude a Bienestar.' })
  const chat = makeChat({ request: server.request })
  assert.equal(await chat.send('   '), false)
  assert.equal(await chat.send('x'.repeat(501)), false)
  assert.equal(server.calls.length, 0)
  await chat.send('algo')
  assert.equal(chat.messages.value.at(-1).kind, 'abstention')
  assert.equal(chat.messages.value.at(-1).referral, 'Acude a Bienestar.')
  assert.equal(chat.messages.value.at(-1).reason, 'no_evidence')
  assert.equal(chat.retryableId.value, null)
})

test('network error → error status, then retry resends the same question', async () => {
  const server = fakeServer(new HttpError('network'), answered('ok'))
  const chat = makeChat({ request: server.request })
  await chat.send('becas')
  assert.equal(chat.status.value, 'error')
  const failure = chat.messages.value.at(-1)
  assert.equal(failure.kind, 'error')
  assert.equal(failure.text, 'No se pudo conectar con el asistente. Revisa tu conexión e inténtalo de nuevo.')
  assert.equal(chat.retryableId.value, failure.id)
  assert.equal(await chat.retry(), true)
  assert.deepEqual(server.calls[1], { question: 'becas', history: [] })
  assert.deepEqual(chat.messages.value.map(m => m.kind ?? m.role), ['user', 'answer'])
  assert.equal(chat.status.value, 'ready')
  assert.equal(await chat.retry(), false)
})

test('429 rate limited shows the server message and allows retry', async () => {
  const server = fakeServer(new HttpError('rate_limited', 'Espera un momento.'), answered('ok'))
  const chat = makeChat({ request: server.request })
  await chat.send('becas')
  assert.equal(chat.status.value, 'error')
  const failure = chat.messages.value.at(-1)
  assert.deepEqual([failure.kind, failure.text], ['error', 'Espera un momento.'])
  assert.equal(chat.retryableId.value, failure.id)
  assert.equal(await chat.retry(), true)
  assert.deepEqual(chat.messages.value.map(m => m.kind ?? m.role), ['user', 'answer'])
})

test('503 unavailable is retryable and unknown errors are sanitized', async () => {
  const server = fakeServer({ status: 'unavailable', referral: 'Servicio caído.' }, new Error('stack trace secreto'))
  const chat = makeChat({ request: server.request })
  await chat.send('q')
  assert.equal(chat.status.value, 'error')
  assert.equal(chat.messages.value.at(-1).referral, 'Servicio caído.')
  await chat.retry()
  assert.equal(chat.messages.value.at(-1).text, 'No se pudo completar la consulta. Inténtalo de nuevo.')
})

test('only one request in flight; abort cancels and allows retry; reset clears', async () => {
  const server = fakeServer('hang', answered('tarde'), 'hang')
  const chat = makeChat({ request: server.request })
  const pending = chat.send('primera')
  assert.equal(chat.status.value, 'submitted')
  assert.equal(await chat.send('otra'), false)
  chat.abort()
  await pending
  assert.equal(chat.status.value, 'ready')
  assert.equal(chat.messages.value.at(-1).kind, 'cancelled')
  await chat.retry()
  assert.equal(chat.messages.value.at(-1).text, 'tarde')

  const inFlight = chat.send('se descarta')
  chat.reset()
  await inFlight
  assert.deepEqual(chat.messages.value, [])
  assert.equal(chat.status.value, 'ready')
})

test('FAQ questions go through the same send as the manual prompt, with source faq', async () => {
  const question = faq.FAQ_FALLBACK_CATEGORIES[0].questions[0].text
  assert.ok(faq.FAQ_FALLBACK_SUGGESTIONS.length >= 3 && faq.FAQ_FALLBACK_SUGGESTIONS.length <= 4)
  const all = faq.FAQ_FALLBACK_CATEGORIES.flatMap(category => category.questions)
  assert.equal(all.length, 8)
  for (const q of all) {
    assert.match(q.text, /^¿.+\?$/, 'solo preguntas, nunca respuestas')
    assert.doesNotMatch(q.text, /transporte/i)
  }
  assert.equal(new Set(all.map(q => q.id)).size, all.length)
  const server = fakeServer(answered('r'))
  const chat = makeChat({ request: server.request })
  await chat.send(question, 'faq')
  assert.deepEqual(server.calls, [{ question, history: [] }])
  assert.equal(server.metas[0].source, 'faq')
})

function fakeClock() {
  let now = 0
  let cb = null
  return {
    now: () => now,
    setInterval: fn => { cb = fn; return 1 },
    clearInterval: () => { cb = null },
    advance(ms) { now += ms; cb?.() },
    get active() { return cb !== null },
  }
}

test('429 with Retry-After blocks send and retry until the countdown ends', async () => {
  const clock = fakeClock()
  const server = fakeServer(new HttpError('rate_limited', 'Espera.', 3), answered('ok'))
  const chat = makeChat({ request: server.request, clock })
  await chat.send('becas')
  assert.equal(chat.cooldown.value, 3)
  assert.equal(chat.cooldownAnnouncement.value, 'Puedes intentarlo de nuevo en 3 s.')
  assert.equal(await chat.retry(), false)
  assert.equal(await chat.send('otra'), false)
  assert.equal(server.calls.length, 1)
  clock.advance(1000)
  assert.equal(chat.cooldown.value, 2)
  assert.equal(chat.cooldownAnnouncement.value, 'Puedes intentarlo de nuevo en 3 s.')
  clock.advance(2000)
  assert.equal(chat.cooldown.value, 0)
  assert.equal(chat.cooldownAnnouncement.value, 'Ya puedes intentarlo de nuevo.')
  assert.equal(clock.active, false)
  assert.equal(await chat.retry(), true)
  assert.equal(chat.status.value, 'ready')
})

test('metadata: stable session id per tab, typed/retry sources and log-off preference', async () => {
  const storages = memoryStorages()
  const server = fakeServer(new HttpError('network'), answered('ok'), answered('dos'))
  const chat = makeChat({ request: server.request, storages })
  await chat.send('becas')
  await chat.retry()
  chat.setLogOff(true)
  await chat.send('otra')
  const [first, second, third] = server.metas
  assert.match(first.session, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
  assert.equal(second.session, first.session)
  assert.deepEqual([first.source, second.source, third.source], ['typed', 'retry', 'typed'])
  assert.deepEqual([first.logOff, third.logOff], [false, true])
  assert.equal(chat.logOff.value, true)
  assert.equal(storages.local.getItem(storage.LOG_OFF_STORAGE_KEY), '1')
  // Otra instancia en la misma pestaña reutiliza el id y la preferencia.
  const again = makeChat({ request: fakeServer(answered('x')).request, storages })
  assert.equal(again.logOff.value, true)
  assert.equal(storages.session.getItem(storage.SESSION_STORAGE_KEY), first.session)
  again.setLogOff(false)
  assert.equal(storages.local.getItem(storage.LOG_OFF_STORAGE_KEY), null)
})

test('typed greetings are answered locally without calling the API', async () => {
  const server = fakeServer(answered('r'))
  const chat = makeChat({ request: server.request })
  assert.equal(await chat.send('¡Hola!'), true)
  assert.equal(server.calls.length, 0)
  const reply = chat.messages.value.at(-1)
  assert.deepEqual([reply.kind, reply.reason, reply.smallTalk, reply.interactionId], ['abstention', 'small_talk', 'greeting', null])
  await chat.send('gracias')
  assert.equal(chat.messages.value.at(-1).smallTalk, 'thanks')
  // Una pregunta real (o un saludo pulsado como sugerencia) sí va a la API.
  await chat.send('hola, ¿qué apoyos hay?')
  assert.equal(server.calls.length, 1)
  assert.deepEqual(server.calls[0].history, [])
})

test('conversation persists in session storage and restores after a reload', async () => {
  const storages = memoryStorages()
  const server = fakeServer({ result: answered('uno'), interactionId: ID })
  const chat = makeChat({ request: server.request, storages })
  await chat.send('primera')
  const restored = makeChat({ request: fakeServer().request, storages })
  assert.deepEqual(restored.messages.value, chat.messages.value)
  assert.equal(restored.messages.value.at(-1).interactionId, ID)
  restored.reset()
  assert.equal(storages.session.getItem(storage.CHAT_STORAGE_KEY), null)
  assert.deepEqual(makeChat({ storages }).messages.value, [])
})

test('a reload during a pending request restores a retryable failure', async () => {
  const storages = memoryStorages()
  const chat = makeChat({ request: fakeServer('hang').request, storages })
  void chat.send('en curso')
  const restored = makeChat({ request: fakeServer(answered('ok')).request, storages })
  assert.equal(restored.status.value, 'error')
  const last = restored.messages.value.at(-1)
  assert.equal(last.kind, 'error')
  assert.equal(last.text, storage.INTERRUPTED_TEXT)
  assert.equal(restored.retryableId.value, last.id)
  assert.equal(await restored.retry(), true)
  assert.equal(restored.messages.value.at(-1).text, 'ok')
  chat.abort()
})

test('rate: optimistic update, success, overwrite, rollback on error, no id → no request', async () => {
  const sent = []
  let fail = false
  const feedback = async request => {
    sent.push(request)
    if (fail) throw new HttpError('rate_limited')
  }
  const server = fakeServer({ result: answered('uno'), interactionId: ID }, answered('sin id'))
  const chat = makeChat({ request: server.request, feedback })
  await chat.send('primera')
  const target = chat.messages.value.at(-1).id
  const pending = chat.rate(target, -1)
  assert.deepEqual(chat.messages.value.at(-1).feedback, { rating: -1, reason: null, status: 'sending' })
  assert.equal(await pending, true)
  assert.deepEqual(chat.messages.value.at(-1).feedback, { rating: -1, reason: null, status: 'sent' })
  assert.equal(await chat.rate(target, -1, 'outdated'), true)
  assert.deepEqual(sent.at(-1), { interaction_id: ID, rating: -1, reason: 'outdated' })
  // «útil» nunca lleva motivo.
  await chat.rate(target, 1, 'outdated')
  assert.deepEqual(sent.at(-1), { interaction_id: ID, rating: 1, reason: null })
  fail = true
  assert.equal(await chat.rate(target, -1, 'incorrect'), false)
  assert.deepEqual(chat.messages.value.at(-1).feedback, { rating: 1, reason: null, status: 'error' })
  // Fallo al enviar el motivo: queda «no útil» sin motivo (los chips siguen visibles para reintentar).
  fail = false
  await chat.rate(target, -1)
  fail = true
  assert.equal(await chat.rate(target, -1, 'incorrect'), false)
  assert.deepEqual(chat.messages.value.at(-1).feedback, { rating: -1, reason: null, status: 'error' })
  fail = false

  await chat.send('segunda')
  const count = sent.length
  assert.equal(await chat.rate(chat.messages.value.at(-1).id, 1), false)
  assert.equal(await chat.rate('missing', 1), false)
  assert.equal(sent.length, count)
})
