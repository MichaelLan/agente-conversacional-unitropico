<script setup lang="ts">
import { computed, ref } from 'vue'
import UButton from '@nuxt/ui/components/Button.vue'
import UInput from '@nuxt/ui/components/Input.vue'
import UIcon from '@nuxt/ui/components/Icon.vue'
import { useToast } from '@nuxt/ui/composables/useToast'
import ConfirmDialog from './ConfirmDialog.vue'
import { useFeedback } from '../composables/useInsights'
import { PRIVACY_PENDING, parseInteractionId, privacyRows } from '../lib/faq'
import type { PrivacySettings } from '../insights-types'
import type { AdminSession } from '../composables/useAdminSession'

const props = defineProps<{ session: AdminSession; privacy: PrivacySettings | null; privacyError: string | null }>()
const toast = useToast()
const records = useFeedback({ session: props.session })

const rows = computed(() => privacyRows(props.privacy))
const idText = ref('')
const parsedId = computed(() => parseInteractionId(idText.value))
const touched = ref(false)
const confirmOpen = ref(false)

function ask(): void {
  touched.value = true
  if (parsedId.value !== null) confirmOpen.value = true
}

async function confirm(): Promise<void> {
  const id = parsedId.value
  if (id === null) return
  const result = await records.remove(id)
  confirmOpen.value = false
  if (result.ok) {
    idText.value = ''
    touched.value = false
  }
  toast.add({ title: result.message, color: result.ok ? 'success' : 'error', icon: result.ok ? 'i-lucide-circle-check' : 'i-lucide-circle-alert' })
}
</script>

<template>
  <section
    aria-labelledby="h-privacy"
    class="grid gap-5 rounded-lg p-3 ring ring-default sm:p-4 lg:grid-cols-2"
  >
    <div class="min-w-0">
      <h2
        id="h-privacy"
        class="text-sm font-semibold text-highlighted"
      >
        Aviso de privacidad (solo lectura)
      </h2>
      <p class="mb-2 text-xs text-muted">
        Se configura en las variables del API y se muestra en el chat. Los campos vacíos no aparecen para el usuario.
      </p>
      <p
        v-if="privacyError"
        class="text-sm text-warning"
      >
        {{ privacyError }}
      </p>
      <dl class="divide-y divide-default text-sm">
        <div
          v-for="row in rows"
          :key="row.label"
          class="flex flex-col gap-0.5 py-1.5 sm:flex-row sm:gap-3"
        >
          <dt class="text-muted sm:w-48 sm:shrink-0">
            {{ row.label }}
          </dt>
          <dd class="min-w-0 wrap-break-word">
            <a
              v-if="row.value && row.href"
              :href="row.href"
              target="_blank"
              rel="noopener noreferrer"
              class="text-primary underline"
            >{{ row.value }}</a>
            <span v-else-if="row.value">{{ row.value }}</span>
            <span
              v-else
              class="inline-flex items-center gap-1 text-warning"
            >
              <UIcon
                name="i-lucide-clock"
                class="size-3.5"
                aria-hidden="true"
              />
              {{ PRIVACY_PENDING }}
            </span>
          </dd>
        </div>
      </dl>
    </div>

    <form
      class="min-w-0 space-y-2"
      aria-labelledby="h-rights"
      @submit.prevent="ask"
    >
      <h2
        id="h-rights"
        class="text-sm font-semibold text-highlighted"
      >
        Supresión de un registro (Habeas Data)
      </h2>
      <p class="text-xs text-muted">
        Pega el identificador de la interacción (32 caracteres hexadecimales). Puedes buscarlo por texto en «Comentarios».
      </p>
      <div class="flex gap-2">
        <UInput
          v-model="idText"
          aria-label="Identificador de la interacción"
          placeholder="0123456789abcdef0123456789abcdef"
          class="min-w-0 flex-1 font-mono"
          :color="touched && parsedId === null ? 'error' : 'primary'"
          autocomplete="off"
          spellcheck="false"
        />
        <UButton
          type="submit"
          color="error"
          variant="outline"
          icon="i-lucide-trash-2"
          label="Eliminar"
          class="min-h-11 sm:min-h-0"
          :loading="records.deleting.value !== null"
        />
      </div>
      <p
        v-if="touched && parsedId === null"
        class="text-xs text-error"
        aria-live="polite"
      >
        El identificador debe tener exactamente 32 caracteres hexadecimales.
      </p>
    </form>

    <ConfirmDialog
      v-model:open="confirmOpen"
      title="Eliminar registro"
      :description="parsedId ?? undefined"
      confirm-label="Eliminar definitivamente"
      danger
      :busy="records.deleting.value !== null"
      @confirm="confirm"
    >
      <p class="text-sm">
        Se borrarán la pregunta y su valoración. La acción no se puede deshacer.
      </p>
    </ConfirmDialog>
  </section>
</template>
