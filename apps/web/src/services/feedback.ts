import { FEEDBACK_REASONS, type FeedbackRequest } from '../types/chat'
import { HTTP_MESSAGES, HttpError, requestJson, type RequestOptions } from './http'
import { rateLimitMessage } from './chat'
import { parseRetryAfter } from '../lib/cooldown'

export const FEEDBACK_ENDPOINT = '/api/feedback'
export const FEEDBACK_TIMEOUT_MS = 10_000

const INTERACTION_ID = /^[0-9a-f]{32}$/

/** Cuerpo válido según `POST /feedback` (motivo solo con «no útil»). */
export function isValidFeedback(request: FeedbackRequest): boolean {
  return INTERACTION_ID.test(request.interaction_id)
    && (request.rating === 1 || request.rating === -1)
    && (request.reason === null
      || (request.rating === -1 && (FEEDBACK_REASONS as readonly string[]).includes(request.reason)))
}

/**
 * POST /api/feedback. 204 (o 200) es éxito; 429 → `HttpError('rate_limited')`;
 * cualquier otro estado → `HttpError('invalid_response')`.
 */
export async function sendFeedback(request: FeedbackRequest, options: RequestOptions = {}): Promise<void> {
  if (!isValidFeedback(request)) throw new HttpError('invalid_request', HTTP_MESSAGES.invalid_response)
  const body: Record<string, unknown> = { interaction_id: request.interaction_id, rating: request.rating }
  if (request.reason !== null) body.reason = request.reason
  const { status, body: reply, retryAfter } = await requestJson(FEEDBACK_ENDPOINT, {
    timeoutMs: FEEDBACK_TIMEOUT_MS,
    ...options,
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (status === 204 || status === 200) return
  if (status === 429) throw new HttpError('rate_limited', rateLimitMessage(reply), parseRetryAfter(retryAfter))
  throw new HttpError('invalid_response')
}
