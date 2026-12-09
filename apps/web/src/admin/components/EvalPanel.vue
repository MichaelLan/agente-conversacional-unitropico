<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useTemplateRef } from 'vue'
import UAlert from '@nuxt/ui/components/Alert.vue'
import UButton from '@nuxt/ui/components/Button.vue'
import UEmpty from '@nuxt/ui/components/Empty.vue'
import UIcon from '@nuxt/ui/components/Icon.vue'
import UInput from '@nuxt/ui/components/Input.vue'
import USelect from '@nuxt/ui/components/Select.vue'
import USkeleton from '@nuxt/ui/components/Skeleton.vue'
import PanelShell from './PanelShell.vue'
import EvalItemDetail from './EvalItemDetail.vue'
import EvalExportModal from './EvalExportModal.vue'
import { useEvalReview } from '../composables/useEvalReview'
import {
  DECISION_LABELS, EVAL_CATEGORIES, STATE_PLURALS, effectiveItem, keyAction, stateOf,
  type EvalFilters, type ReviewState,
} from '../lib/evaluation'
import type { AdminSession } from '../composables/useAdminSession'

const props = defineProps<{ session: AdminSession }>()
const ev = useEvalReview({ session: props.session })
void ev.load()

const STATES: readonly ReviewState[] = ['correct', 'fix', 'discard', 'pending']
const BAR: Readonly<Record<ReviewState, string>> = { correct: 'bg-success', fix: 'bg-info', discard: 'bg-error', pending: 'bg-transparent' }
const MARK: Readonly<Record<ReviewState, string>> = {
  correct: 'i-lucide-check', fix: 'i-lucide-pencil', discard: 'i-lucide-x', pending: 'i-lucide-clock',
}

const splitItems = [{ label: 'Todos los splits', value: 'all' }, { label: 'dev', value: 'dev' }, { label: 'test', value: 'test' }]
const categoryItems = [{ label: 'Todas las categorías', value: 'all' }, ...EVAL_CATEGORIES.map(c => ({ label: c.label, value: c.id as string }))]
const decisionItems = [{ label: 'Todas las decisiones', value: 'all' }, ...STATES.map(s => ({ label: DECISION_LABELS[s], value: s as string }))]

function setFilter<K extends keyof EvalFilters>(key: K, value: unknown): void {
  ev.setFilters({ [key]: value } as Partial<EvalFilters>)
}

const pct = (value: number): string => `${ev.counts.value.total ? (100 * value) / ev.counts.value.total : 0}%`
const reviewed = computed(() => ev.counts.value.total - ev.counts.value.pending)

// Lista: en móvil se pliega tras elegir un ítem.
const listOpen = ref(true)
const detailRef = useTemplateRef<InstanceType<typeof EvalItemDetail>>('detail')
const detailTop = useTemplateRef<HTMLElement>('detailTop')

async function choose(id: string, fromList = true): Promise<void> {
  ev.select(id)
  if (fromList && typeof matchMedia !== 'undefined' && matchMedia('(max-width: 1023px)').matches) {
    listOpen.value = false
    await nextTick()
    detailTop.value?.scrollIntoView({ block: 'start' })
  } else if (!fromList) {
    await nextTick()
    document.querySelector(`[data-eval-id="${CSS.escape(id)}"]`)?.scrollIntoView({ block: 'nearest' })
  }
}

function onKey(event: KeyboardEvent): void {
  const target = event.target as HTMLElement | null
  const action = keyAction({
    key: event.key, ctrlKey: event.ctrlKey, metaKey: event.metaKey, altKey: event.altKey,
    repeat: event.repeat, isComposing: event.isComposing, editing: detailRef.value?.editing === true, target,
  })
  if (action === null || !ev.loaded.value) return
  event.preventDefault()
  if (action === 'next' || action === 'prev') {
    const id = ev.move(action === 'next' ? 1 : -1)
    if (id) void choose(id, false)
  } else {
    void detailRef.value?.decide(action, true)
  }
}
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))

// Exportación
const exportOpen = ref(false)
const exportText = ref<string | null>(null)
const exportError = ref<string | null>(null)
async function runExport(): Promise<void> {
  exportOpen.value = true
  exportError.value = null
  exportText.value = null
  const result = await ev.exportJsonl()
  if (result.ok) exportText.value = result.text
  else exportError.value = result.message
}
</script>

<template>
  <PanelShell
    id="evaluacion"
    title="Evaluación"
    :announcement="ev.announcement.value"
  >
    <template #actions>
      <UButton
        color="neutral"
        variant="ghost"
        icon="i-lucide-refresh-cw"
        aria-label="Actualizar"
        class="size-11 justify-center lg:size-auto lg:px-2.5"
        :loading="ev.loading.value"
        @click="ev.load()"
      >
        <span class="sr-only lg:not-sr-only">Actualizar</span>
      </UButton>
      <UButton
        color="neutral"
        icon="i-lucide-download"
        aria-label="Exportar JSONL"
        class="min-h-11 lg:min-h-0"
        :disabled="!ev.loaded.value || ev.entries.value.length === 0"
        @click="runExport"
      >
        <span class="sr-only sm:not-sr-only">Exportar</span>
      </UButton>
    </template>

    <p class="text-sm text-muted">
      Valida el dataset de evaluación ítem a ítem: marca cada pregunta como correcta, corrígela o descártala.
      Atajos: <kbd>j</kbd>/<kbd>k</kbd> siguiente/anterior, <kbd>1</kbd> correcta, <kbd>2</kbd> corregir, <kbd>3</kbd> descartar.
    </p>

    <div
      v-if="ev.loading.value && !ev.loaded.value"
      class="space-y-3"
      aria-busy="true"
      aria-label="Cargando el dataset"
    >
      <USkeleton class="h-10 w-full" />
      <div class="grid gap-4 lg:grid-cols-[20rem_1fr]">
        <USkeleton class="h-80 w-full" />
        <USkeleton class="h-80 w-full" />
      </div>
    </div>
    <UAlert
      v-else-if="ev.error.value && !ev.loaded.value"
      color="error"
      variant="subtle"
      icon="i-lucide-circle-alert"
      title="No se pudo cargar el dataset de evaluación"
      :description="ev.error.value"
      :actions="[{ label: 'Reintentar', color: 'neutral', variant: 'outline', onClick: () => ev.load() }]"
    />
    <UEmpty
      v-else-if="ev.entries.value.length === 0"
      icon="i-lucide-clipboard-check"
      title="Aún no hay ítems importados"
      description="Importa el dataset desde evaluations/rag con «uv run python import_admin.py --apply» (lee candidates.jsonl, document_map.json y las respuestas del chat) y vuelve a cargar."
      variant="naked"
      class="flex-1 justify-center"
      :actions="[{ label: 'Actualizar', icon: 'i-lucide-refresh-cw', color: 'neutral', variant: 'outline', onClick: () => ev.load() }]"
    />
    <template v-else>
      <UAlert
        v-if="ev.error.value"
        color="warning"
        variant="subtle"
        icon="i-lucide-triangle-alert"
        :title="ev.error.value"
      />
      <UAlert
        v-if="ev.skipped.value > 0"
        color="warning"
        variant="subtle"
        icon="i-lucide-triangle-alert"
        :title="`${ev.skipped.value} ítem(s) con formato inválido se omitieron de la lista.`"
      />
      <section
        aria-label="Progreso"
        class="space-y-2"
      >
        <div class="flex flex-wrap gap-x-4 gap-y-1 text-sm">
          <span
            v-for="state in STATES"
            :key="state"
          ><b class="tabular-nums">{{ ev.counts.value[state] }}</b> {{ STATE_PLURALS[state] }}</span>
          <span class="text-muted">· {{ reviewed }} de {{ ev.counts.value.total }} revisados</span>
        </div>
        <div
          class="flex h-2 overflow-hidden rounded-full bg-elevated"
          role="progressbar"
          :aria-valuenow="reviewed"
          aria-valuemin="0"
          :aria-valuemax="ev.counts.value.total"
          aria-label="Ítems revisados"
        >
          <span
            v-for="state in STATES"
            :key="state"
            :class="BAR[state]"
            :style="{ width: pct(ev.counts.value[state]) }"
          />
        </div>
      </section>

      <div class="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <UInput
          :model-value="ev.filters.value.query"
          icon="i-lucide-search"
          placeholder="Buscar id, pregunta, notas…"
          aria-label="Buscar"
          class="w-full"
          @update:model-value="setFilter('query', String($event ?? ''))"
        />
        <USelect
          :model-value="ev.filters.value.split"
          :items="splitItems"
          aria-label="Split"
          class="w-full"
          @update:model-value="setFilter('split', $event)"
        />
        <USelect
          :model-value="ev.filters.value.category"
          :items="categoryItems"
          aria-label="Categoría"
          class="w-full"
          @update:model-value="setFilter('category', $event)"
        />
        <USelect
          :model-value="ev.filters.value.decision"
          :items="decisionItems"
          aria-label="Decisión"
          class="w-full"
          @update:model-value="setFilter('decision', $event)"
        />
      </div>

      <div class="grid items-start gap-4 lg:grid-cols-[20rem_minmax(0,1fr)]">
        <details
          class="rounded-lg ring ring-default lg:sticky lg:top-0"
          :open="listOpen"
          @toggle="listOpen = ($event.target as HTMLDetailsElement).open"
        >
          <summary class="flex min-h-11 cursor-pointer items-center gap-2 px-3 text-sm font-medium lg:min-h-9">
            Ítems
            <span class="text-xs font-normal tabular-nums text-muted">{{ ev.visible.value.length }} de {{ ev.counts.value.total }}</span>
          </summary>
          <p
            v-if="ev.visible.value.length === 0"
            class="border-t border-default p-3 text-sm text-muted"
          >
            Ningún ítem coincide con los filtros.
          </p>
          <ul
            v-else
            class="max-h-[60vh] divide-y divide-default overflow-y-auto border-t border-default lg:max-h-[calc(100dvh-16rem)]"
          >
            <li
              v-for="entry in ev.visible.value"
              :key="entry.id"
            >
              <button
                type="button"
                :data-eval-id="entry.id"
                class="flex min-h-11 w-full items-start gap-2 px-3 py-2 text-start text-sm hover:bg-elevated focus-visible:outline-2 focus-visible:outline-primary aria-[current=true]:bg-primary/10"
                :aria-current="entry.id === ev.selectedId.value ? 'true' : undefined"
                @click="choose(entry.id)"
              >
                <UIcon
                  :name="MARK[stateOf(entry)]"
                  class="mt-0.5 size-4 shrink-0"
                  :class="stateOf(entry) === 'correct' ? 'text-success' : stateOf(entry) === 'fix' ? 'text-info' : stateOf(entry) === 'discard' ? 'text-error' : 'text-dimmed'"
                  :aria-label="DECISION_LABELS[stateOf(entry)]"
                />
                <span class="min-w-0 flex-1">
                  <span class="block text-xs text-muted">{{ entry.id }} · {{ entry.item.split }}</span>
                  <span class="line-clamp-2">{{ effectiveItem(entry).question }}</span>
                </span>
              </button>
            </li>
          </ul>
        </details>

        <div
          ref="detailTop"
          class="min-w-0 scroll-mt-4"
        >
          <EvalItemDetail
            v-if="ev.selected.value"
            :key="ev.selected.value.id"
            ref="detail"
            :entry="ev.selected.value"
            :ev="ev"
          />
          <p
            v-else
            class="text-sm text-muted"
          >
            Elige un ítem de la lista.
          </p>
        </div>
      </div>
    </template>

    <EvalExportModal
      v-model:open="exportOpen"
      :text="exportText"
      :loading="ev.exporting.value"
      :error="exportError"
      @retry="runExport"
    />
  </PanelShell>
</template>
