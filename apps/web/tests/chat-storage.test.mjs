import { test } from 'node:test'
import assert from 'node:assert/strict'
import { loadSrc } from './support/load.mjs'

const [storage, state] = await loadSrc('lib/chat-storage', 'lib/chat-state')
const {
  loadChat, saveChat, clearChat, getSessionId, loadLogOff, saveLogOff, randomUuid,
  CHAT_STORAGE_KEY, SESSION_STORAGE_KEY, STORED_MESSAGES_MAX, INTERRUPTED_TEXT,
} = storage
const { initialChatState, startTurn, resolveTurn, failTurn, cancelTurn, setFeedback } = state

function memoryStorage(initial = {}) {
  const data = new Map(Object.entries(initial))
  return {
    data,
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => { data.set(key, String(value)) },
    removeItem: key => { data.delete(key) },
  }
}

const ID = '0123456789abcdef0123456789abcdef'
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const answered = { status: 'answered', answer: 'Sí.', reason: null, referral: null, citations: [{
  chunk_id: 'c', document_id: 'd', document_title: 'Doc', version_id: 'v', version_label: null,
  section: null, page_start: 1, page_end: 2, quote: 'q' }] }

function conversation(turns) {
  let s = initialChatState()
  for (let i = 0; i < turns; i += 1) s = resolveTurn(startTurn(s, `u${i}`, `pregunta ${i}`), `a${i}`, answered, ID)
  return s
}

test('round trip keeps messages, interaction ids and sent feedback', () => {
  const store = memoryStorage()
  let s = conversation(2)
  s = setFeedback(s, 'a1', { rating: -1, reason: 'outdated', status: 'sent' })
  saveChat(store, s)
  const loaded = loadChat(store)
  assert.deepEqual(loaded, s)
  assert.equal(loaded.messages.at(-1).feedback.reason, 'outdated')
})

test('missing, corrupted or invalid data is ignored', () => {
  assert.equal(loadChat(null), null)
  assert.equal(loadChat(memoryStorage()), null)
  for (const raw of ['{', '[]', '{"v":2,"messages":[]}', '{"v":1}', '{"v":1,"messages":[{"id":"x","role":"system"}]}',
    '{"v":1,"messages":[{"id":"a","role":"assistant","kind":"answer","text":"x","referral":null,"citations":[],"interactionId":null}]}',
    '{"v":1,"messages":[{"id":"a","role":"user","text":"x"},{"id":"a","role":"user","text":"y"}]}',
    '{"v":1,"messages":[{"id":"a","role":"assistant","kind":"unavailable","referral":"r","interactionId":"XYZ"}]}']) {
    assert.equal(loadChat(memoryStorage({ [CHAT_STORAGE_KEY]: raw })), null, raw)
  }
  const throwing = { getItem: () => { throw new Error('denied') }, setItem: () => { throw new Error('quota') }, removeItem: () => {} }
  assert.equal(loadChat(throwing), null)
  assert.doesNotThrow(() => saveChat(throwing, conversation(1)))
})

test('keeps only the last 40 messages, starting with a question', () => {
  const store = memoryStorage()
  saveChat(store, conversation(25))
  const loaded = loadChat(store)
  assert.equal(loaded.messages.length, STORED_MESSAGES_MAX)
  assert.equal(loaded.messages[0].role, 'user')
  assert.equal(loaded.messages[0].text, 'pregunta 5')
})

test('a pending turn restores as a retryable failure; sending feedback is dropped', () => {
  const store = memoryStorage()
  let s = conversation(1)
  s = setFeedback(s, 'a0', { rating: 1, status: 'sending' })
  saveChat(store, startTurn(s, 'u9', 'en curso'))
  const loaded = loadChat(store)
  assert.equal(loaded.status, 'error')
  assert.equal(loaded.failed, 'en curso')
  assert.equal(loaded.pending, null)
  assert.deepEqual(loaded.messages.at(-1), { id: 'restored-3', role: 'assistant', kind: 'error', text: INTERRUPTED_TEXT })
  assert.deepEqual(loaded.messages[1].feedback, { rating: null, reason: null, status: 'idle' })
})

test('failed and cancelled turns stay retryable after reload', () => {
  const store = memoryStorage()
  saveChat(store, failTurn(startTurn(initialChatState(), 'u', 'q'), 'e', 'Sin red'))
  assert.deepEqual([loadChat(store).status, loadChat(store).failed], ['error', 'q'])
  saveChat(store, cancelTurn(startTurn(initialChatState(), 'u', 'q'), 'c'))
  assert.deepEqual([loadChat(store).status, loadChat(store).failed], ['ready', 'q'])
})

test('empty state and clearChat remove the key', () => {
  const store = memoryStorage()
  saveChat(store, conversation(1))
  assert.ok(store.data.has(CHAT_STORAGE_KEY))
  saveChat(store, initialChatState())
  assert.ok(!store.data.has(CHAT_STORAGE_KEY))
  saveChat(store, conversation(1))
  clearChat(store)
  assert.ok(!store.data.has(CHAT_STORAGE_KEY))
  assert.doesNotThrow(() => clearChat(null))
})

test('session id is a stable UUID v4 per storage; invalid values are replaced', () => {
  assert.match(randomUuid(), UUID)
  const store = memoryStorage()
  const id = getSessionId(store)
  assert.match(id, UUID)
  assert.equal(getSessionId(store), id)
  const bad = memoryStorage({ [SESSION_STORAGE_KEY]: 'nope' })
  assert.match(getSessionId(bad), UUID)
  assert.notEqual(bad.getItem(SESSION_STORAGE_KEY), 'nope')
  assert.match(getSessionId(null), UUID)
})

test('log-off preference round trip', () => {
  const store = memoryStorage()
  assert.equal(loadLogOff(store), false)
  saveLogOff(store, true)
  assert.equal(loadLogOff(store), true)
  saveLogOff(store, false)
  assert.equal(loadLogOff(store), false)
  assert.equal(loadLogOff(null), false)
})
