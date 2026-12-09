<script setup lang="ts">
import { computed, ref, useTemplateRef } from 'vue'
import UModal from '@nuxt/ui/components/Modal.vue'
import UButton from '@nuxt/ui/components/Button.vue'
import USkeleton from '@nuxt/ui/components/Skeleton.vue'

/** JSONL exportado (solo lectura) con botón de copiar. */
const props = defineProps<{ text: string | null; loading: boolean; error: string | null }>()
const open = defineModel<boolean>('open', { required: true })
const emit = defineEmits<{ retry: [] }>()

const area = useTemplateRef<HTMLTextAreaElement>('area')
const copied = ref<'ok' | 'manual' | null>(null)
const lines = computed(() => (props.text ? props.text.split('\n').filter(line => line.trim()).length : 0))

async function copy(): Promise<void> {
  if (props.text === null) return
  try {
    await navigator.clipboard.writeText(props.text)
    copied.value = 'ok'
  } catch {
    area.value?.focus()
    area.value?.select()
    copied.value = 'manual'
  }
}
</script>

<template>
  <UModal
    v-model:open="open"
    title="Exportar candidates.jsonl"
    description="Correctas y corregidas quedan como validated_by_staff; las descartadas se omiten; las pendientes no cambian."
    :ui="{ content: 'sm:max-w-3xl' }"
  >
    <template #body>
      <div
        v-if="loading"
        class="space-y-2"
        aria-busy="true"
        aria-label="Exportando"
      >
        <USkeleton class="h-4 w-full" />
        <USkeleton class="h-4 w-full" />
        <USkeleton class="h-4 w-2/3" />
      </div>
      <div
        v-else-if="error"
        class="flex flex-wrap items-center gap-2 text-sm text-error"
      >
        {{ error }}
        <UButton
          size="xs"
          color="neutral"
          variant="outline"
          label="Reintentar"
          @click="emit('retry')"
        />
      </div>
      <div
        v-else
        class="space-y-2"
      >
        <p class="text-xs text-muted">
          {{ lines }} ítems. Guárdalo como <code>evaluations/rag/datasets/candidates.jsonl</code>
          (o usa <code>export_admin.py</code>) y ejecuta la validación.
        </p>
        <textarea
          ref="area"
          readonly
          :value="text ?? ''"
          aria-label="Contenido JSONL exportado"
          class="h-72 w-full resize-y rounded-md bg-elevated/50 p-2 font-mono text-xs ring ring-default"
        />
      </div>
    </template>
    <template #footer>
      <div class="flex w-full flex-col-reverse items-stretch gap-2 sm:flex-row sm:items-center sm:justify-end">
        <span
          v-if="copied"
          class="text-xs text-muted sm:me-auto"
          aria-live="polite"
        >{{ copied === 'ok' ? 'Copiado al portapapeles.' : 'Texto seleccionado: cópialo con Ctrl+C.' }}</span>
        <UButton
          color="neutral"
          variant="outline"
          label="Cerrar"
          class="min-h-11 justify-center sm:min-h-0"
          @click="open = false"
        />
        <UButton
          color="neutral"
          icon="i-lucide-copy"
          label="Copiar"
          class="min-h-11 justify-center sm:min-h-0"
          :disabled="loading || !text"
          @click="copy"
        />
      </div>
    </template>
  </UModal>
</template>
