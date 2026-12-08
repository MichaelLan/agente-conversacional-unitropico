<script setup lang="ts">
import { computed, onBeforeUnmount, shallowRef } from 'vue'
import UAlert from '@nuxt/ui/components/Alert.vue'
import UButton from '@nuxt/ui/components/Button.vue'
import CitationList from './CitationList.vue'
import LinkifiedText from './LinkifiedText.vue'
import { abstentionText, SMALL_TALK_EXAMPLES, showReferral } from '../lib/chat-state'
import { answerCopyText } from '../lib/format'
import {
  FEEDBACK_DOWN_LABEL,
  FEEDBACK_REASON_OPTIONS,
  FEEDBACK_REASON_PROMPT,
  FEEDBACK_UP_LABEL,
  feedbackStatusText,
} from '../lib/feedback'
import type { AssistantMessage, FeedbackRating, FeedbackReason } from '../types/chat'

const props = defineProps<{
  message: AssistantMessage
  /** Solo el último fallo admite «Reintentar». */
  retryable: boolean
  /** Espera tras un 429: el botón queda deshabilitado. */
  retryDisabled?: boolean
  /** Preguntas de ejemplo para responder a un saludo. */
  examples?: readonly string[]
}>()

const emit = defineEmits<{
  retry: []
  feedback: [rating: FeedbackRating, reason: FeedbackReason | null]
  ask: [question: string]
}>()

const smallTalk = computed(() => props.message.kind === 'abstention' && props.message.reason === 'small_talk')
const exampleQuestions = computed(() => (props.examples ?? []).slice(0, SMALL_TALK_EXAMPLES))

/** Valoración disponible para respuestas y abstenciones registradas por la API. */
const rateable = computed(() => {
  const message = props.message
  return (message.kind === 'answer' || message.kind === 'abstention')
    && message.interactionId !== null && !smallTalk.value
})
const feedback = computed(() =>
  props.message.kind === 'answer' || props.message.kind === 'abstention' ? props.message.feedback : undefined)
const sending = computed(() => feedback.value?.status === 'sending')
const statusText = computed(() => feedbackStatusText(feedback.value))
// Si falla el envío del motivo, el estado vuelve a «no útil» sin motivo y los
// chips siguen visibles (con el aviso de error) para reintentar.
const askReason = computed(() => feedback.value?.rating === -1 && feedback.value.reason === null)

const copyStatus = shallowRef('')
let copyTimer: ReturnType<typeof setTimeout> | null = null

async function copyAnswer(): Promise<void> {
  if (props.message.kind !== 'answer') return
  const text = answerCopyText(props.message.text, props.message.referral, props.message.citations)
  try {
    await navigator.clipboard.writeText(text)
    copyStatus.value = 'Respuesta copiada'
  } catch {
    copyStatus.value = 'No se pudo copiar la respuesta'
  }
  if (copyTimer !== null) clearTimeout(copyTimer)
  copyTimer = setTimeout(() => { copyStatus.value = '' }, 3000)
}

onBeforeUnmount(() => {
  if (copyTimer !== null) clearTimeout(copyTimer)
})

function rate(rating: FeedbackRating): void {
  if (sending.value) return
  emit('feedback', rating, null)
}
</script>

<template>
  <div
    v-if="message.kind === 'answer'"
    class="text-base/7 text-default"
  >
    <p class="whitespace-pre-line wrap-break-word">
      <LinkifiedText :text="message.text" />
    </p>
    <p
      v-if="message.referral"
      class="mt-3 whitespace-pre-line wrap-break-word text-sm text-muted"
    >
      <LinkifiedText :text="message.referral" />
    </p>
    <CitationList :citations="message.citations" />
  </div>

  <div
    v-else-if="message.kind === 'abstention' && smallTalk"
    class="text-base/7 text-default"
  >
    <p class="text-pretty">
      {{ abstentionText(message.reason, message.smallTalk) }}
    </p>
    <ul
      v-if="exampleQuestions.length > 0"
      aria-label="Preguntas de ejemplo"
      class="mt-3 flex flex-col gap-2"
    >
      <li
        v-for="question in exampleQuestions"
        :key="question"
      >
        <button
          type="button"
          class="min-h-11 w-full rounded-lg px-3 py-2 text-start text-sm text-toned ring ring-default hover:bg-elevated/60 hover:text-highlighted focus-visible:outline-2 focus-visible:outline-primary sm:w-auto lg:min-h-0"
          @click="emit('ask', question)"
        >
          {{ question }}
        </button>
      </li>
    </ul>
  </div>

  <UAlert
    v-else-if="message.kind === 'abstention'"
    color="neutral"
    variant="subtle"
    :icon="message.reason === 'out_of_scope' ? 'i-lucide-compass' : 'i-lucide-search-x'"
    :title="abstentionText(message.reason)"
    :ui="{ description: 'whitespace-pre-line wrap-break-word' }"
  >
    <template
      v-if="showReferral(message.reason, message.referral)"
      #description
    >
      <LinkifiedText :text="message.referral" />
    </template>
    <template
      v-if="retryable"
      #actions
    >
      <UButton
        label="Reintentar"
        icon="i-lucide-rotate-ccw"
        color="neutral"
        variant="outline"
        size="sm"
        :disabled="retryDisabled"
        @click="emit('retry')"
      />
    </template>
  </UAlert>

  <UAlert
    v-else
    color="neutral"
    variant="subtle"
    :icon="message.kind === 'cancelled' ? 'i-lucide-circle-slash' : 'i-lucide-circle-alert'"
    :ui="{ description: 'whitespace-pre-line wrap-break-word' }"
  >
    <template #title>
      <template v-if="message.kind === 'unavailable'">
        El asistente no está disponible en este momento.
      </template>
      <template v-else-if="message.kind === 'error'">
        {{ message.text }}
      </template>
      <template v-else>
        Cancelaste la consulta.
      </template>
    </template>
    <template
      v-if="message.kind === 'unavailable'"
      #description
    >
      <LinkifiedText :text="message.referral" />
    </template>
    <template
      v-if="retryable"
      #actions
    >
      <UButton
        label="Reintentar"
        icon="i-lucide-rotate-ccw"
        color="neutral"
        variant="outline"
        size="sm"
        :disabled="retryDisabled"
        @click="emit('retry')"
      />
    </template>
  </UAlert>

  <div
    v-if="message.kind === 'answer' || rateable"
    class="mt-2 flex flex-col gap-2"
  >
    <div
      role="group"
      aria-label="Acciones de la respuesta"
      class="-ms-2 flex flex-wrap items-center gap-1"
    >
      <UButton
        v-if="message.kind === 'answer'"
        icon="i-lucide-copy"
        aria-label="Copiar respuesta"
        title="Copiar respuesta"
        color="neutral"
        variant="ghost"
        size="sm"
        class="size-11 justify-center lg:size-8"
        @click="copyAnswer"
      />
      <template v-if="rateable">
        <UButton
          icon="i-lucide-thumbs-up"
          :aria-label="FEEDBACK_UP_LABEL"
          :title="FEEDBACK_UP_LABEL"
          :aria-pressed="feedback?.rating === 1 ? 'true' : 'false'"
          :color="feedback?.rating === 1 ? 'primary' : 'neutral'"
          :variant="feedback?.rating === 1 ? 'soft' : 'ghost'"
          :disabled="sending"
          size="sm"
          class="size-11 justify-center lg:size-8"
          @click="rate(1)"
        />
        <UButton
          icon="i-lucide-thumbs-down"
          :aria-label="FEEDBACK_DOWN_LABEL"
          :title="FEEDBACK_DOWN_LABEL"
          :aria-pressed="feedback?.rating === -1 ? 'true' : 'false'"
          :color="feedback?.rating === -1 ? 'primary' : 'neutral'"
          :variant="feedback?.rating === -1 ? 'soft' : 'ghost'"
          :disabled="sending"
          size="sm"
          class="size-11 justify-center lg:size-8"
          @click="rate(-1)"
        />
      </template>
      <span
        class="text-xs text-muted"
        role="status"
        aria-live="polite"
      >{{ copyStatus || statusText }}</span>
    </div>

    <div
      v-if="rateable && askReason"
      role="group"
      :aria-label="FEEDBACK_REASON_PROMPT"
      class="flex flex-wrap items-center gap-1.5"
    >
      <span
        class="me-1 text-xs text-muted"
        aria-hidden="true"
      >{{ FEEDBACK_REASON_PROMPT }}</span>
      <UButton
        v-for="option in FEEDBACK_REASON_OPTIONS"
        :key="option.value"
        :label="option.label"
        :aria-pressed="feedback?.reason === option.value ? 'true' : 'false'"
        :disabled="sending"
        color="neutral"
        variant="outline"
        size="xs"
        class="min-h-11 rounded-full lg:min-h-0"
        @click="emit('feedback', -1, option.value)"
      />
    </div>
  </div>
</template>
