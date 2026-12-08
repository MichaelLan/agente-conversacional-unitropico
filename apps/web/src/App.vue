<script setup lang="ts">
import { computed, ref, useTemplateRef } from 'vue'
import UApp from '@nuxt/ui/components/App.vue'
import UDashboardGroup from '@nuxt/ui/components/DashboardGroup.vue'
import { es } from '@nuxt/ui/locale'
import FaqSidebar from './components/FaqSidebar.vue'
import ChatPanel from './components/ChatPanel.vue'
import { useChat } from './composables/useChat'
import { useFaq } from './composables/useFaq'
import type { ChatSource } from './types/chat'

const {
  messages, status, retryableId, announcement, cooldown, cooldownAnnouncement, logOff,
  send, canSend, retry, abort, reset, rate, setLogOff,
} = useChat()
const faq = useFaq()
const suggestions = computed(() => faq.suggestions.value.map(question => question.text))

const sidebarOpen = ref(false)
const activeFaq = ref<string | null>(null)
const panel = useTemplateRef('panel')

/** Única vía de envío: prompt (`typed`), sugerencias (`suggestion`) y preguntas frecuentes (`faq`). */
function ask(question: string, source: ChatSource = 'typed'): void {
  // Durante la espera tras un 429 (o una consulta en curso) `send` no envía: no
  // cerramos la barra ni marcamos la pregunta como activa; la espera se ve en la barra y en el prompt.
  if (!canSend(question)) {
    panel.value?.focusPrompt()
    return
  }
  sidebarOpen.value = false
  activeFaq.value = faq.isFaq(question) ? question.trim() : null
  void send(question, source)
  panel.value?.focusPrompt()
}

function startOver(): void {
  reset()
  sidebarOpen.value = false
  activeFaq.value = null
  panel.value?.focusPrompt()
}
</script>

<template>
  <UApp :locale="es">
    <a
      href="#conversacion"
      class="sr-only rounded-md bg-default px-3 py-2 text-sm font-medium text-highlighted ring-2 ring-primary focus:not-sr-only focus:fixed focus:start-3 focus:top-3 focus:z-50"
    >Saltar a la conversación</a>
    <UDashboardGroup
      unit="rem"
      :persistent="false"
      class="h-dvh bg-muted ps-[env(safe-area-inset-left)] pe-[env(safe-area-inset-right)]"
    >
      <FaqSidebar
        v-model:open="sidebarOpen"
        :active="activeFaq"
        :categories="faq.categories.value"
        :loading="faq.loading.value"
        :cooldown="cooldown"
        :note="faq.note.value"
        @select="ask"
        @reset="startOver"
      />
      <ChatPanel
        ref="panel"
        :messages="messages"
        :status="status"
        :retryable-id="retryableId"
        :cooldown="cooldown"
        :cooldown-announcement="cooldownAnnouncement"
        :announcement="announcement"
        :suggestions="suggestions"
        :log-off="logOff"
        :privacy="faq.privacy.value"
        @send="ask"
        @retry="retry"
        @abort="abort"
        @feedback="(id, rating, reason) => rate(id, rating, reason)"
        @update:log-off="setLogOff"
      />
    </UDashboardGroup>
  </UApp>
</template>
