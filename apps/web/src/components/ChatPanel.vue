<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, type ComponentPublicInstance } from 'vue'
import UDashboardPanel from '@nuxt/ui/components/DashboardPanel.vue'
import UDashboardNavbar from '@nuxt/ui/components/DashboardNavbar.vue'
import UChatMessages from '@nuxt/ui/components/ChatMessages.vue'
import UChatMessage from '@nuxt/ui/components/ChatMessage.vue'
import UChatPrompt from '@nuxt/ui/components/ChatPrompt.vue'
import UChatPromptSubmit from '@nuxt/ui/components/ChatPromptSubmit.vue'
import UChatShimmer from '@nuxt/ui/components/ChatShimmer.vue'
import UButton from '@nuxt/ui/components/Button.vue'
import AssistantMessage from './AssistantMessage.vue'
import ChatEmptyState from './ChatEmptyState.vue'
import PrivacyNotice from './PrivacyNotice.vue'
import type { ChatMessage, ChatSource, ChatStatus, FeedbackRating, FeedbackReason } from '../types/chat'
import {
  QUESTION_COUNTER_FROM,
  QUESTION_MAX_CHARS,
  countChars,
  normalizeQuestion,
} from '../lib/chat-state'
import { cooldownLabel } from '../lib/cooldown'
import { PRIVACY_LINE, PRIVACY_LINE_LOG_OFF, type PrivacyInfo } from '../data/privacy'

const props = defineProps<{
  messages: readonly ChatMessage[]
  status: ChatStatus
  retryableId: string | null
  announcement: string
  /** Segundos de espera tras un 429 (0 = sin espera). */
  cooldown: number
  /** Solo cambia al iniciar y al terminar la espera. */
  cooldownAnnouncement: string
  /** Preguntas sugeridas (estado vacío y respuesta a saludos). */
  suggestions: readonly string[]
  /** «No guardar mis preguntas» activo. */
  logOff: boolean
  privacy: PrivacyInfo
}>()

const emit = defineEmits<{
  send: [question: string, source: ChatSource]
  retry: []
  abort: []
  feedback: [messageId: string, rating: FeedbackRating, reason: FeedbackReason | null]
  'update:logOff': [value: boolean]
}>()

const privacyOpen = ref(false)

const input = ref('')
const prompt = useTemplateRef('prompt')

const length = computed(() => countChars(input.value.trim()))
const busy = computed(() => props.status === 'submitted')
const waiting = computed(() => props.cooldown > 0)
const canSubmit = computed(() => !busy.value && !waiting.value && normalizeQuestion(input.value) !== null)
const submitStatus = computed(() => (busy.value ? 'submitted' : 'ready'))
const counter = computed(() => (length.value >= QUESTION_COUNTER_FROM
  ? `${length.value}/${QUESTION_MAX_CHARS}`
  : ''))
const tooLong = computed(() => length.value > QUESTION_MAX_CHARS)

/** Forma mínima que UChatMessages usa para el scroll al enviar. */
const scrollMessages = computed(() => props.messages.map(message => ({
  id: message.id,
  role: message.role,
  parts: [{ type: 'text' as const, text: message.role === 'user' ? message.text : '' }],
})))

const USER_PROPS = {
  side: 'right',
  variant: 'soft',
  ui: { content: 'whitespace-pre-line bg-elevated/60 text-default', container: 'max-w-[85%] sm:max-w-[75%]' },
} as const
const ASSISTANT_PROPS = {
  side: 'left',
  variant: 'naked',
  ui: { body: 'w-full', container: 'w-full' },
} as const

type RegisterRef = (id: string, element: ComponentPublicInstance | null) => void

function messageRef(register: RegisterRef, id: string) {
  return (element: Element | ComponentPublicInstance | null) =>
    register(id, element === null || element instanceof Element ? null : element)
}

function focusPrompt(): void {
  void nextTick(() => prompt.value?.textareaRef?.focus())
}

function submit(): void {
  if (!canSubmit.value) return
  emit('send', input.value, 'typed')
  input.value = ''
}

function retry(): void {
  emit('retry')
  focusPrompt()
}

defineExpose({ focusPrompt })
</script>

<template>
  <UDashboardPanel
    id="chat"
    :ui="{
      root: 'bg-default lg:my-2 lg:me-2 lg:min-h-0 lg:rounded-xl lg:ring lg:ring-default',
      body: 'p-0 sm:p-0',
    }"
  >
    <template #header>
      <UDashboardNavbar
        as="header"
        :ui="{ root: 'border-b-0', title: 'text-sm font-medium text-highlighted', toggle: '-ms-1.5 size-11 justify-center lg:size-auto' }"
      >
        <template #title>
          Asistente de Fomento Socioeconómico
          <span class="sr-only">— Bienestar Universitario, Unitrópico</span>
        </template>
      </UDashboardNavbar>
    </template>

    <template #body>
      <main
        id="conversacion"
        tabindex="-1"
        aria-label="Conversación"
        class="mx-auto flex w-full max-w-3xl flex-1 flex-col px-4 focus:outline-none sm:px-6"
      >
        <p
          class="sr-only"
          role="status"
          aria-live="polite"
        >
          {{ announcement }}
        </p>
        <p
          class="sr-only"
          role="status"
          aria-live="polite"
        >
          {{ cooldownAnnouncement }}
        </p>

        <ChatEmptyState
          v-if="messages.length === 0"
          :suggestions="suggestions"
          @select="emit('send', $event, 'suggestion')"
        />

        <UChatMessages
          v-else
          :messages="scrollMessages"
          :status="status"
          :spacing-offset="120"
          class="flex-1 gap-6 px-0 py-6"
        >
          <template #default="{ registerMessageRef }">
            <UChatMessage
              v-for="message in messages"
              :id="message.id"
              :key="message.id"
              :ref="messageRef(registerMessageRef, message.id)"
              :role="message.role"
              :parts="[]"
              v-bind="message.role === 'user' ? USER_PROPS : ASSISTANT_PROPS"
            >
              <template #content>
                <AssistantMessage
                  v-if="message.role === 'assistant'"
                  :message="message"
                  :retryable="message.id === retryableId"
                  :retry-disabled="waiting"
                  :examples="suggestions"
                  @retry="retry"
                  @feedback="(rating, reason) => emit('feedback', message.id, rating, reason)"
                  @ask="emit('send', $event, 'suggestion')"
                />
                <template v-else>
                  {{ message.text }}
                </template>
              </template>
            </UChatMessage>
          </template>
          <template #indicator>
            <UChatShimmer
              text="Consultando documentos institucionales…"
              class="text-sm"
            />
          </template>
        </UChatMessages>

        <div class="sticky bottom-0 z-10 bg-default pb-[max(0.75rem,env(safe-area-inset-bottom))]">
          <UChatPrompt
            ref="prompt"
            v-model="input"
            placeholder="Pregunta sobre becas, apoyos, requisitos…"
            aria-label="Escribe tu pregunta"
            :rows="1"
            autoresize
            :maxrows="8"
            variant="outline"
            :ui="{ root: 'rounded-xl' }"
            @submit="submit"
          >
            <template #footer>
              <span
                class="text-xs"
                :class="tooLong ? 'text-error' : 'text-muted'"
                aria-live="polite"
              >{{ counter }}</span>
              <UChatPromptSubmit
                :status="submitStatus"
                :disabled="!canSubmit"
                color="neutral"
                variant="solid"
                class="size-11 justify-center sm:size-8"
                @stop="emit('abort')"
              />
            </template>
          </UChatPrompt>
          <p
            v-if="waiting"
            class="mt-2 text-center text-xs text-muted"
            aria-hidden="true"
          >
            {{ cooldownLabel(cooldown) }}
          </p>
          <p class="mt-2 text-center text-xs text-pretty text-muted">
            {{ logOff ? PRIVACY_LINE_LOG_OFF : PRIVACY_LINE }}
            <UButton
              label="Privacidad"
              color="neutral"
              variant="link"
              size="xs"
              aria-haspopup="dialog"
              class="min-h-11 p-0 align-baseline text-xs underline underline-offset-2 lg:min-h-0"
              @click="privacyOpen = true"
            />
            <span class="block">Respuestas basadas en documentos institucionales: verifícalas con Bienestar Universitario.</span>
          </p>
          <PrivacyNotice
            v-model:open="privacyOpen"
            :privacy="privacy"
            :log-off="logOff"
            @update:log-off="emit('update:logOff', $event)"
          />
        </div>
      </main>
    </template>
  </UDashboardPanel>
</template>
