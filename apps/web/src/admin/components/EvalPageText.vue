<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import UButton from '@nuxt/ui/components/Button.vue'
import USkeleton from '@nuxt/ui/components/Skeleton.vue'
import { highlightSegments } from '../lib/evaluation'
import type { PageState } from '../composables/useEvalReview'

/** Texto de una página con resaltado seguro (segmentos + <mark>, nunca HTML crudo). */
const props = defineProps<{
  page: number
  gold: boolean
  label: string
  state: PageState | 'no_version' | undefined
  terms: readonly string[]
  reference?: string | null | undefined
}>()
const emit = defineEmits<{ load: [] }>()

const open = ref(props.gold)
onMounted(() => {
  if (open.value) emit('load')
})

function onToggle(event: Event): void {
  open.value = (event.target as HTMLDetailsElement).open
  if (open.value) emit('load')
}

const highlighted = computed(() => (typeof props.state === 'object' && props.state.state === 'ok'
  ? highlightSegments(props.state.text, props.terms, props.reference)
  : null))
</script>

<template>
  <details
    class="group rounded-md ring ring-default"
    :open="open"
    @toggle="onToggle"
  >
    <summary class="flex min-h-11 cursor-pointer list-none items-center gap-2 px-3 text-sm sm:min-h-9">
      <span class="font-medium text-highlighted">p. {{ page }}</span>
      <span class="text-xs text-muted">{{ label }}</span>
      <span
        v-if="highlighted"
        class="ms-auto text-xs tabular-nums text-muted"
      >{{ highlighted.matches ? `${highlighted.matches} coincidencias` : 'sin coincidencias' }}</span>
    </summary>
    <div class="border-t border-default px-3 py-2">
      <p
        v-if="state === 'no_version'"
        class="text-sm text-muted"
      >
        Sin versión publicada registrada para este documento: no se puede cargar el texto.
      </p>
      <div
        v-else-if="state === undefined || state.state === 'loading'"
        class="space-y-2"
        aria-busy="true"
        aria-label="Cargando página"
      >
        <USkeleton class="h-4 w-full" />
        <USkeleton class="h-4 w-5/6" />
        <USkeleton class="h-4 w-2/3" />
      </div>
      <div
        v-else-if="state.state === 'error'"
        class="flex flex-wrap items-center gap-2 text-sm text-error"
      >
        {{ state.message }}
        <UButton
          size="xs"
          color="neutral"
          variant="outline"
          label="Reintentar"
          @click="emit('load')"
        />
      </div>
      <p
        v-else-if="highlighted && state.text.trim() === ''"
        class="text-sm text-muted"
      >
        Página sin texto.
      </p>
      <p
        v-else-if="highlighted"
        class="max-h-96 overflow-y-auto whitespace-pre-wrap wrap-break-word text-sm leading-relaxed text-default"
      >
        <template
          v-for="(segment, index) in highlighted.segments"
          :key="index"
        >
          <mark
            v-if="segment.kind === 'literal'"
            class="rounded-sm bg-success/20 text-highlighted underline decoration-success decoration-2 underline-offset-2"
          >{{ segment.text }}</mark>
          <mark
            v-else-if="segment.kind === 'term'"
            class="rounded-sm bg-warning/20 text-highlighted"
          >{{ segment.text }}</mark>
          <span v-else>{{ segment.text }}</span>
        </template>
      </p>
    </div>
  </details>
</template>
