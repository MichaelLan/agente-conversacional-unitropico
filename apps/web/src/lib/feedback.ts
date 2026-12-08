import { FEEDBACK_REASONS, type FeedbackReason, type FeedbackState } from '../types/chat'

/** Motivos fijos de «no útil» (sin texto libre, para no recoger datos personales). */
export const FEEDBACK_REASON_LABELS: Readonly<Record<FeedbackReason, string>> = {
  incorrect: 'Incorrecta',
  incomplete: 'Incompleta',
  not_relevant: 'No responde a mi pregunta',
  outdated: 'Desactualizada',
  unclear: 'Confusa',
  other: 'Otra',
}

export const FEEDBACK_REASON_OPTIONS = FEEDBACK_REASONS.map(value => ({ value, label: FEEDBACK_REASON_LABELS[value] }))

export const FEEDBACK_UP_LABEL = 'La respuesta fue útil'
export const FEEDBACK_DOWN_LABEL = 'La respuesta no fue útil'
export const FEEDBACK_THANKS = '¡Gracias por tu valoración!'
export const FEEDBACK_ERROR = 'No se pudo enviar tu valoración. Inténtalo de nuevo.'
export const FEEDBACK_REASON_PROMPT = '¿Qué falló? (opcional)'

/** Mensaje de estado visible y anunciado (aria-live) de una valoración. */
export function feedbackStatusText(feedback: FeedbackState | undefined): string {
  if (feedback?.status === 'sent') return FEEDBACK_THANKS
  if (feedback?.status === 'error') return FEEDBACK_ERROR
  return ''
}
