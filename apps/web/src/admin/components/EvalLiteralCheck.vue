<script setup lang="ts">
import { computed } from 'vue'
import UIcon from '@nuxt/ui/components/Icon.vue'
import type { EvalDocuments, LiteralCheck } from '../lib/evaluation'

/** Resultado de la comprobación literal de la respuesta de referencia. */
const props = defineProps<{ check: LiteralCheck; documents: EvalDocuments }>()

const where = computed(() => (props.check.document
  ? `${props.documents[props.check.document]?.title ?? props.check.document}, p. ${props.check.page ?? '?'}`
  : ''))
const view = computed(() => {
  switch (props.check.status) {
    case 'literal': return { ok: true, text: `Literal en ${where.value}.` }
    case 'folded': return { ok: false, text: `Solo coincide ignorando tildes o mayúsculas (${where.value}): copia el texto exacto.` }
    case 'pending': return { ok: null, text: 'Cargando las páginas de oro para comprobar la coincidencia literal…' }
    case 'empty': return { ok: null, text: 'Sin respuesta de referencia.' }
    default: return { ok: false, text: 'No aparece literalmente en las páginas de oro cargadas.' }
  }
})
</script>

<template>
  <p
    class="flex items-start gap-1.5 text-xs"
    :class="view.ok === true ? 'text-success' : view.ok === false ? 'text-error' : 'text-muted'"
    aria-live="polite"
  >
    <UIcon
      :name="view.ok === true ? 'i-lucide-circle-check' : view.ok === false ? 'i-lucide-circle-alert' : 'i-lucide-info'"
      class="mt-px size-3.5 shrink-0"
      aria-hidden="true"
    />
    <span>{{ view.text }}</span>
  </p>
</template>
