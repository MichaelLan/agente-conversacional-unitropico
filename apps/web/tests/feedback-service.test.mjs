import { test } from 'node:test'
import assert from 'node:assert/strict'
import { loadSrc } from './support/load.mjs'

const [{ sendFeedback, isValidFeedback, FEEDBACK_ENDPOINT }, { HttpError }] =
  await loadSrc('services/feedback', 'services/http')

const ID = '0123456789abcdef0123456789abcdef'
const reply = (status, body = null) => async () => ({
  status, json: async () => { if (body === null) throw new SyntaxError('empty'); return body },
})

test('POSTs the feedback body and accepts 204', async () => {
  let seen
  await sendFeedback({ interaction_id: ID, rating: -1, reason: 'outdated' }, {
    fetcher: async (url, init) => {
      seen = { url, init }
      return { status: 204, json: async () => assert.fail('no body on 204') }
    },
  })
  assert.equal(seen.url, FEEDBACK_ENDPOINT)
  assert.equal(seen.url, '/api/feedback')
  assert.equal(seen.init.method, 'POST')
  assert.equal(seen.init.headers['Content-Type'], 'application/json')
  assert.deepEqual(JSON.parse(seen.init.body), { interaction_id: ID, rating: -1, reason: 'outdated' })
  let body
  await sendFeedback({ interaction_id: ID, rating: 1, reason: null }, {
    fetcher: async (_url, init) => { body = JSON.parse(init.body); return { status: 204, json: async () => null } },
  })
  assert.deepEqual(body, { interaction_id: ID, rating: 1 })
})

test('429 maps to rate_limited; other failures to invalid_response', async () => {
  const request = { interaction_id: ID, rating: 1, reason: null }
  await assert.rejects(sendFeedback(request, { fetcher: reply(429, { error: { code: 'rate_limited', message: 'Espera.' } }) }),
    error => error instanceof HttpError && error.kind === 'rate_limited' && error.message === 'Espera.')
  for (const status of [422, 503, 500]) {
    await assert.rejects(sendFeedback(request, { fetcher: reply(status, { error: { code: 'x', message: 'secret' } }) }),
      error => error instanceof HttpError && error.kind === 'invalid_response' && !error.message.includes('secret'))
  }
  await assert.rejects(sendFeedback(request, { fetcher: async () => { throw new TypeError('offline') } }), { kind: 'network' })
})

test('invalid feedback never reaches the network', async () => {
  const never = () => assert.fail('unexpected fetch')
  for (const bad of [
    { interaction_id: 'x', rating: 1, reason: null },
    { interaction_id: ID, rating: 0, reason: null },
    { interaction_id: ID, rating: 1, reason: 'outdated' },
    { interaction_id: ID, rating: -1, reason: 'free text' },
  ]) {
    assert.equal(isValidFeedback(bad), false)
    await assert.rejects(sendFeedback(bad, { fetcher: never }), { kind: 'invalid_request' })
  }
  assert.equal(isValidFeedback({ interaction_id: ID, rating: -1, reason: null }), true)
})
