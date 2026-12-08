import { test } from 'node:test'
import assert from 'node:assert/strict'
import { loadSrc } from './support/load.mjs'

const [state, { formatPages, citationDetails }] = await loadSrc('lib/chat-state', 'lib/format')
const {
  buildHistory, normalizeQuestion, countChars, initialChatState, startTurn, resolveTurn,
  failTurn, cancelTurn, startRetry, retryableMessageId, resultToMessage, announcement,
  ABSTENTION_HISTORY_TEXT, abstentionText, ABSTENTION_GENERIC_TEXT, ABSTENTION_UNVERIFIED_TEXT,
  ABSTENTION_STALE_TEXT, ABSTENTION_OUT_OF_SCOPE_TEXT, SMALL_TALK_TEXT, showReferral, replyLocally,
  setFeedback,
} = state

const user = (id, text) => ({ id, role: 'user', text })
const answer = (id, text) => ({ id, role: 'assistant', kind: 'answer', text, citations: [], referral: null })

test('normalizeQuestion trims and counts code points (1..500)', () => {
  assert.equal(normalizeQuestion('  hola  '), 'hola')
  assert.equal(normalizeQuestion(' \n '), null)
  assert.equal(normalizeQuestion('a'.repeat(500)), 'a'.repeat(500))
  assert.equal(normalizeQuestion('a'.repeat(501)), null)
  assert.equal(countChars('😀😀'), 2)
  assert.equal(normalizeQuestion('😀'.repeat(500)), '😀'.repeat(500))
})

test('history keeps only completed turns, last 6 messages, trimmed to 2000', () => {
  const messages = []
  for (let i = 1; i <= 5; i += 1) messages.push(user(`u${i}`, `pregunta ${i}`), answer(`a${i}`, `respuesta ${i}`))
  const history = buildHistory(messages)
  assert.equal(history.length, 6)
  assert.deepEqual(history[0], { role: 'user', content: 'pregunta 3' })
  assert.deepEqual(history.at(-1), { role: 'assistant', content: 'respuesta 5' })

  const long = buildHistory([user('u', `  ${'é'.repeat(2500)}  `), answer('a', '😀'.repeat(2100))])
  assert.equal(countChars(long[0].content), 2000)
  assert.equal(countChars(long[1].content), 2000)

  const mixed = buildHistory([
    user('u1', 'falló'), { id: 'e', role: 'assistant', kind: 'error', text: 'x' },
    user('u2', 'cancelada'), { id: 'c', role: 'assistant', kind: 'cancelled' },
    user('u3', 'sin datos'), { id: 'b', role: 'assistant', kind: 'abstention', reason: 'invalid_citation', referral: 'derivación' },
    user('u4', 'caída'), { id: 'n', role: 'assistant', kind: 'unavailable', referral: 'r' },
    user('u5', 'en curso'),
  ])
  assert.deepEqual(mixed, [
    { role: 'user', content: 'sin datos' },
    { role: 'assistant', content: ABSTENTION_HISTORY_TEXT },
  ])
})

test('send → answered transition', () => {
  let s = startTurn(initialChatState(), 'u1', 'becas')
  assert.equal(s.status, 'submitted')
  assert.equal(s.pending, 'becas')
  assert.equal(announcement(s), 'Consultando los documentos institucionales…')
  s = resolveTurn(s, 'a1', { status: 'answered', answer: 'Sí.', reason: null, citations: [], referral: null })
  assert.equal(s.status, 'ready')
  assert.equal(s.failed, null)
  assert.equal(s.messages.at(-1).kind, 'answer')
  assert.equal(retryableMessageId(s), null)
  assert.equal(announcement(s), 'El asistente respondió.')
})

test('send → abstained is a normal (non-retryable) reply carrying the referral', () => {
  let s = startTurn(initialChatState(), 'u1', 'algo')
  s = resolveTurn(s, 'a1', { status: 'abstained', answer: null, reason: 'no_evidence', citations: [], referral: 'Acude a Bienestar.' })
  assert.equal(s.status, 'ready')
  assert.deepEqual(s.messages.at(-1), { id: 'a1', role: 'assistant', kind: 'abstention', reason: 'no_evidence', referral: 'Acude a Bienestar.', interactionId: null })
  assert.equal(retryableMessageId(s), null)
})

test('abstention keeps its reason and maps it to differentiated copy', () => {
  for (const reason of ['invalid_citation', 'stale_source', null]) {
    const message = resultToMessage('a', { status: 'abstained', answer: null, reason, citations: [], referral: 'r' })
    assert.equal(message.reason, reason)
  }
  assert.equal(abstentionText('no_evidence'), ABSTENTION_GENERIC_TEXT)
  assert.equal(abstentionText('model_abstained'), ABSTENTION_GENERIC_TEXT)
  assert.equal(abstentionText(null), ABSTENTION_GENERIC_TEXT)
  assert.equal(abstentionText('otra'), ABSTENTION_GENERIC_TEXT)
  assert.equal(abstentionText('invalid_citation'), ABSTENTION_UNVERIFIED_TEXT)
  // «No pude verificar» solo para invalid_citation (salida inválida → genérico).
  assert.equal(abstentionText('invalid_output'), ABSTENTION_GENERIC_TEXT)
  assert.equal(abstentionText('out_of_scope'), ABSTENTION_OUT_OF_SCOPE_TEXT)
  assert.equal(abstentionText('small_talk'), SMALL_TALK_TEXT.greeting)
  assert.equal(abstentionText('small_talk', 'thanks'), SMALL_TALK_TEXT.thanks)
  assert.match(ABSTENTION_GENERIC_TEXT, /reformularla[\s\S]*Bienestar Universitario/)
  assert.match(ABSTENTION_OUT_OF_SCOPE_TEXT, /^Solo puedo responder/)
  assert.equal(showReferral('small_talk', 'r'), false)
  assert.equal(showReferral('no_evidence', ' '), false)
  assert.equal(showReferral('out_of_scope', 'Acude a Bienestar.'), true)
  assert.equal(abstentionText('stale_source'), ABSTENTION_STALE_TEXT)
  assert.match(ABSTENTION_GENERIC_TEXT, /^No encontré información suficiente/)
  assert.match(ABSTENTION_UNVERIFIED_TEXT, /^Encontré información relacionada/)
  assert.match(ABSTENTION_STALE_TEXT, /se actualizaron/)
  const announce = reason => announcement(resolveTurn(startTurn(initialChatState(), 'u', 'q'), 'a',
    { status: 'abstained', answer: null, reason, citations: [], referral: 'r' }))
  assert.equal(announce('no_evidence'), 'El asistente no encontró información suficiente.')
  assert.equal(announce(null), 'El asistente no encontró información suficiente.')
  assert.equal(announce('model_abstained'), 'El asistente no encontró información suficiente.')
  assert.equal(announce('invalid_citation'), 'El asistente no pudo verificar la respuesta con citas.')
  assert.equal(announce('invalid_output'), 'El asistente no encontró información suficiente.')
  assert.equal(announce('out_of_scope'), 'La pregunta está fuera del alcance del asistente.')
  assert.equal(announce('stale_source'), 'Las fuentes cambiaron; vuelve a enviar la pregunta.')
})

test('unavailable / error / cancel allow retry of the same question without duplicating it', () => {
  for (const fail of [
    s => resolveTurn(s, 'x', { status: 'unavailable', referral: 'r' }),
    s => failTurn(s, 'x', 'No se pudo conectar'),
    s => cancelTurn(s, 'x'),
  ]) {
    let s = fail(startTurn(initialChatState(), 'u1', 'becas'))
    assert.equal(s.failed, 'becas')
    assert.equal(retryableMessageId(s), 'x')
    s = startRetry(s)
    assert.equal(s.status, 'submitted')
    assert.equal(s.pending, 'becas')
    assert.deepEqual(s.messages, [user('u1', 'becas')])
    assert.equal(startRetry(s), null, 'no retry while submitted')
  }
  const failed = failTurn(startTurn(initialChatState(), 'u1', 'q'), 'e', 'x')
  assert.equal(failed.status, 'error')
  assert.equal(cancelTurn(startTurn(initialChatState(), 'u1', 'q'), 'c').status, 'ready')
  assert.equal(startRetry(initialChatState()), null)
})

test('result mapping and citation formatting never invent data', () => {
  const citation = { chunk_id: 'c', document_id: 'd', document_title: 'Doc', version_id: 'v', version_label: null, section: null, page_start: 3, page_end: 3, quote: 'q' }
  assert.deepEqual(resultToMessage('a', { status: 'unavailable', referral: 'r' }), { id: 'a', role: 'assistant', kind: 'unavailable', referral: 'r', interactionId: null })
  assert.equal(formatPages(3, 3), 'p. 3')
  assert.equal(formatPages(13, 14), 'pp. 13–14')
  assert.deepEqual(citationDetails(citation), ['p. 3'])
  assert.deepEqual(citationDetails({ ...citation, version_label: ' ', section: '' }), ['p. 3'])
  assert.deepEqual(citationDetails({ ...citation, version_label: '2024', section: 'Art. 5', page_end: 4 }),
    ['Versión 2024', 'Art. 5', 'pp. 3–4'])
})

const ID = '0123456789abcdef0123456789abcdef'
const abstainedSmallTalk = { status: 'abstained', answer: null, reason: 'small_talk', citations: [], referral: 'r' }

test('resolveTurn stores the interaction id; small_talk picks its copy from the question', () => {
  let s = resolveTurn(startTurn(initialChatState(), 'u1', 'becas'), 'a1',
    { status: 'answered', answer: 'Sí.', reason: null, citations: [], referral: null }, ID)
  assert.equal(s.messages.at(-1).interactionId, ID)
  s = resolveTurn(startTurn(s, 'u2', 'muchas gracias!'), 'a2', abstainedSmallTalk, ID)
  assert.equal(s.messages.at(-1).smallTalk, 'thanks')
  s = resolveTurn(startTurn(s, 'u3', '¿qué tal?'), 'a3', abstainedSmallTalk)
  assert.equal(s.messages.at(-1).smallTalk, 'greeting')
  assert.equal(announcement(s), 'El asistente te saludó y sugirió preguntas de ejemplo.')
  // La charla breve no entra en el historial.
  assert.deepEqual(buildHistory(s.messages).map(item => item.content), ['becas', 'Sí.'])
})

test('replyLocally adds the question and a local small_talk reply without interaction id', () => {
  const s = replyLocally(initialChatState(), 'u1', 'a1', 'hola', 'greeting')
  assert.equal(s.status, 'ready')
  assert.deepEqual(s.messages, [
    user('u1', 'hola'),
    { id: 'a1', role: 'assistant', kind: 'abstention', reason: 'small_talk', referral: '', interactionId: null, smallTalk: 'greeting' },
  ])
})

test('setFeedback patches only rateable messages with an interaction id', () => {
  let s = resolveTurn(startTurn(initialChatState(), 'u1', 'q'), 'a1',
    { status: 'answered', answer: 'Sí.', reason: null, citations: [], referral: null }, ID)
  s = setFeedback(s, 'a1', { rating: -1, status: 'sending' })
  assert.deepEqual(s.messages.at(-1).feedback, { rating: -1, reason: null, status: 'sending' })
  s = setFeedback(s, 'a1', { reason: 'outdated', status: 'sent' })
  assert.deepEqual(s.messages.at(-1).feedback, { rating: -1, reason: 'outdated', status: 'sent' })
  const same = setFeedback(s, 'u1', { rating: 1 })
  assert.equal(same, s)
  const noId = resolveTurn(startTurn(initialChatState(), 'u1', 'q'), 'a1',
    { status: 'answered', answer: 'Sí.', reason: null, citations: [], referral: null })
  assert.equal(setFeedback(noId, 'a1', { rating: 1 }), noId)
})

test('stale_source abstention is retryable: failed is set, «Reintentar» replaces it', () => {
  let s = startTurn(initialChatState(), 'u1', 'pregunta')
  s = resolveTurn(s, 'a1', { status: 'abstained', answer: null, reason: 'stale_source', citations: [], referral: 'r' }, 'f'.repeat(32))
  assert.equal(s.status, 'error')
  assert.equal(s.failed, 'pregunta')
  assert.equal(retryableMessageId(s), 'a1')
  const retry = startRetry(s)
  assert.deepEqual(retry.messages.map(m => m.id), ['u1'])
  assert.equal(retry.pending, 'pregunta')
  // Otras abstenciones no son reintentables.
  const other = resolveTurn(startTurn(initialChatState(), 'u2', 'q'), 'a2', { status: 'abstained', answer: null, reason: 'no_evidence', citations: [], referral: 'r' })
  assert.equal(other.failed, null)
  assert.equal(retryableMessageId(other), null)
})
