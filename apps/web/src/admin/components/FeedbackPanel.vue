<script setup lang="ts">
import { computed, ref } from 'vue'
import UAlert from '@nuxt/ui/components/Alert.vue'
import UBadge from '@nuxt/ui/components/Badge.vue'
import UButton from '@nuxt/ui/components/Button.vue'
import UEmpty from '@nuxt/ui/components/Empty.vue'
import UInput from '@nuxt/ui/components/Input.vue'
import USelect from '@nuxt/ui/components/Select.vue'
import USkeleton from '@nuxt/ui/components/Skeleton.vue'
import { useToast } from '@nuxt/ui/composables/useToast'
import PanelShell from './PanelShell.vue'
import ConfirmDialog from './ConfirmDialog.vue'
import { useFeedback } from '../composables/useInsights'
import {
  FEEDBACK_REASON_LABELS, SOURCE_LABELS, feedbackReasonLabel, formatMs, interactionStatusLabel, reasonLabel,
} from '../lib/insights'
import { formatTimestamp } from '../lib/versions'
import { ANALYTICS_WINDOWS, type AnalyticsDays, type Interaction, type RatingFilter } from '../insights-types'
import type { AdminSession } from '../composables/useAdminSession'

const props = defineProps<{ session: AdminSession }>()
const feedback = useFeedback({ session: props.session })
const toast = useToast()
void feedback.load()

const RATING_ITEMS: { label: string; value: RatingFilter }[] = [
  { label: 'No útiles', value: 'down' },
  { label: 'Útiles', value: 'up' },
  { label: 'Con valoración', value: 'any' },
  { label: 'Sin valoración', value: 'none' },
  { label: 'Todos los registros', value: 'all' },
]
const windowItems = ANALYTICS_WINDOWS.map(days => ({ label: `Últimos ${days} días`, value: days }))
const ALL = '__all'
const reasonItems = [{ label: 'Todos los motivos', value: ALL }, ...Object.entries(FEEDBACK_REASON_LABELS).map(([value, label]) => ({ label, value }))]
const reason = ref<string>(ALL)

const rating = computed({
  get: () => feedback.rating.value,
  set: (value: RatingFilter) => { feedback.rating.value = value; void feedback.load() },
})
const period = computed({
  get: () => feedback.days.value,
  set: (value: AnalyticsDays) => { feedback.days.value = value; void feedback.load() },
})
const search = ref('')
function submitSearch(): void {
  feedback.q.value = search.value
  void feedback.load()
}

const visible = computed(() => feedback.items.value.filter(item =>
  reason.value === ALL || item.feedback?.reason === reason.value))

const confirmOpen = ref(false)
const pending = ref<Interaction | null>(null)
function askDelete(item: Interaction): void {
  pending.value = item
  confirmOpen.value = true
}
async function confirmDelete(): Promise<void> {
  const item = pending.value
  if (item === null) return
  const result = await feedback.remove(item.id)
  confirmOpen.value = false
  toast.add({ title: result.message, color: result.ok ? 'success' : 'error', icon: result.ok ? 'i-lucide-circle-check' : 'i-lucide-circle-alert' })
}
</script>

<template>
  <PanelShell
    id="comentarios"
    title="Comentarios"
    :announcement="feedback.announcement.value"
  >
    <template #actions>
      <UButton
        color="neutral"
        variant="ghost"
        icon="i-lucide-refresh-cw"
        aria-label="Actualizar comentarios"
        class="size-11 justify-center lg:size-auto lg:px-2.5"
        :loading="feedback.loading.value"
        @click="feedback.load()"
      />
    </template>

    <form
      class="grid gap-2 sm:grid-cols-2 lg:grid-cols-[repeat(3,minmax(0,11rem))_1fr]"
      role="search"
      aria-label="Filtrar comentarios"
      @submit.prevent="submitSearch"
    >
      <USelect
        v-model="rating"
        :items="RATING_ITEMS"
        aria-label="Valoración"
      />
      <USelect
        v-model="reason"
        :items="reasonItems"
        aria-label="Motivo"
        :disabled="rating === 'up' || rating === 'none'"
      />
      <USelect
        v-model="period"
        :items="windowItems"
        aria-label="Periodo"
      />
      <div class="flex gap-2">
        <UInput
          v-model="search"
          type="search"
          placeholder="Buscar en las preguntas"
          aria-label="Buscar en las preguntas"
          maxlength="100"
          icon="i-lucide-search"
          class="min-w-0 flex-1"
        />
        <UButton
          type="submit"
          color="neutral"
          label="Buscar"
          class="min-h-11 sm:min-h-0"
        />
      </div>
    </form>

    <div
      v-if="feedback.loading.value && !feedback.loaded.value"
      class="space-y-3"
      aria-busy="true"
      aria-label="Cargando comentarios"
    >
      <USkeleton
        v-for="n in 4"
        :key="n"
        class="h-20 w-full"
      />
    </div>
    <UAlert
      v-else-if="feedback.error.value && !feedback.loaded.value"
      color="error"
      variant="subtle"
      icon="i-lucide-circle-alert"
      title="No se pudieron cargar los comentarios"
      :description="feedback.error.value"
      :actions="[{ label: 'Reintentar', color: 'neutral', variant: 'outline', onClick: () => feedback.load() }]"
    />
    <template v-else>
      <UAlert
        v-if="feedback.error.value"
        color="warning"
        variant="subtle"
        icon="i-lucide-triangle-alert"
        :title="feedback.error.value"
      />
      <UEmpty
        v-if="visible.length === 0"
        icon="i-lucide-message-square-dashed"
        title="No hay registros con estos filtros"
        description="Prueba con otra valoración, otro periodo o una búsqueda distinta."
        variant="naked"
        class="flex-1 justify-center"
      />
      <ul
        v-else
        class="divide-y divide-default rounded-lg ring ring-default"
      >
        <li
          v-for="item in visible"
          :key="item.id"
          class="flex items-start gap-3 p-3"
        >
          <div class="min-w-0 flex-1 space-y-1">
            <p class="text-sm wrap-break-word text-default">
              <template v-if="item.question">
                {{ item.question }}
              </template>
              <span
                v-else
                class="italic text-muted"
              >Texto no guardado (el usuario desactivó el registro de preguntas)</span>
            </p>
            <p
              v-if="item.retrieval_question && item.retrieval_question !== item.question"
              class="text-xs wrap-break-word text-muted"
            >
              Reformulada: {{ item.retrieval_question }}
            </p>
            <div class="flex flex-wrap items-center gap-1.5 text-xs text-muted">
              <UBadge
                v-if="item.feedback"
                :color="item.feedback.rating === 1 ? 'success' : 'error'"
                variant="subtle"
                size="sm"
                :icon="item.feedback.rating === 1 ? 'i-lucide-thumbs-up' : 'i-lucide-thumbs-down'"
                :label="item.feedback.rating === 1 ? 'Útil' : feedbackReasonLabel(item.feedback.reason)"
              />
              <UBadge
                color="neutral"
                variant="outline"
                size="sm"
                :label="interactionStatusLabel(item.status)"
              />
              <span v-if="item.status === 'abstained'">{{ reasonLabel(item.reason) }}</span>
              <span>· {{ item.citation_count }} {{ item.citation_count === 1 ? 'cita' : 'citas' }}</span>
              <span v-if="item.cited_document_ids.length">({{ item.cited_document_ids.length }} doc.)</span>
              <span>· {{ formatMs(item.latency_ms) }}</span>
              <span v-if="item.is_followup">· seguimiento</span>
              <span v-if="item.source !== 'typed'">· {{ SOURCE_LABELS[item.source] ?? item.source }}</span>
            </div>
            <p class="text-xs text-muted">
              {{ formatTimestamp(item.created_at) }} · <span class="font-mono">{{ item.id }}</span>
            </p>
          </div>
          <UButton
            color="neutral"
            variant="ghost"
            icon="i-lucide-trash-2"
            :aria-label="`Eliminar registro ${item.id}`"
            class="size-11 shrink-0 justify-center sm:size-auto"
            :loading="feedback.deleting.value === item.id"
            @click="askDelete(item)"
          />
        </li>
      </ul>
      <UButton
        v-if="feedback.nextCursor.value"
        color="neutral"
        variant="outline"
        label="Cargar más"
        class="min-h-11 self-center sm:min-h-0"
        :loading="feedback.loadingMore.value"
        @click="feedback.loadMore()"
      />
      <p
        v-if="reason !== ALL && feedback.nextCursor.value"
        class="text-xs text-muted"
      >
        El filtro por motivo se aplica a los registros cargados.
      </p>
    </template>

    <ConfirmDialog
      v-model:open="confirmOpen"
      title="Eliminar registro"
      :description="pending ? `Identificador ${pending.id}` : undefined"
      confirm-label="Eliminar definitivamente"
      danger
      :busy="feedback.deleting.value !== null"
      @confirm="confirmDelete"
    >
      <p class="text-sm">
        Se borrarán la pregunta y su valoración. Úsalo para atender solicitudes de supresión
        de datos (Habeas Data). Esta acción no se puede deshacer; las métricas agregadas
        del periodo se ajustarán en el próximo recálculo.
      </p>
    </ConfirmDialog>
  </PanelShell>
</template>
