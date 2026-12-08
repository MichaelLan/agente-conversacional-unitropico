<script setup lang="ts">
import { computed } from 'vue'
import UAlert from '@nuxt/ui/components/Alert.vue'
import UButton from '@nuxt/ui/components/Button.vue'
import UEmpty from '@nuxt/ui/components/Empty.vue'
import USelect from '@nuxt/ui/components/Select.vue'
import USkeleton from '@nuxt/ui/components/Skeleton.vue'
import { useToast } from '@nuxt/ui/composables/useToast'
import PanelShell from './PanelShell.vue'
import KpiTile from './KpiTile.vue'
import DailyBars from './DailyBars.vue'
import { useInsights } from '../composables/useInsights'
import {
  abstainedHint, fillDays, formatCount, formatMs, formatPercent, rates, reasonLabel, runLabel, todayUtc,
} from '../lib/insights'
import { ANALYTICS_WINDOWS, type AnalyticsDays, type QuestionGroup } from '../insights-types'
import type { AdminSession } from '../composables/useAdminSession'

const props = defineProps<{ session: AdminSession }>()
const emit = defineEmits<{ createFaq: [text: string] }>()

const insights = useInsights({ session: props.session })
const toast = useToast()
void insights.load()

const windowItems = ANALYTICS_WINDOWS.map(days => ({ label: `Últimos ${days} días`, value: days }))
const period = computed({
  get: () => insights.days.value,
  set: (value: AnalyticsDays) => { void insights.setDays(value) },
})

const summary = computed(() => insights.summary.value)
const r = computed(() => (summary.value ? rates(summary.value.totals) : null))
const daily = computed(() => (summary.value
  ? fillDays(summary.value.daily, summary.value.window_days || insights.days.value, todayUtc())
  : []))
const reasonMax = computed(() => Math.max(1, ...(summary.value?.reasons.map(item => item.count) ?? [])))
const docMax = computed(() => Math.max(1, ...(summary.value?.top_documents.map(item => item.citations) ?? [])))
const empty = computed(() => summary.value !== null && summary.value.totals.questions === 0)

const groupText = (group: QuestionGroup): string => group.example ?? group.signature
const answeredShare = (group: QuestionGroup): string => formatPercent(group.count > 0 ? group.answered / group.count : null)

async function recompute(): Promise<void> {
  const result = await insights.recompute()
  toast.add({ title: result.message, color: result.ok ? 'success' : 'error', icon: result.ok ? 'i-lucide-circle-check' : 'i-lucide-circle-alert' })
}
</script>

<template>
  <PanelShell
    id="analitica"
    title="Analítica"
    :announcement="insights.announcement.value"
  >
    <template #actions>
      <USelect
        v-model="period"
        :items="windowItems"
        aria-label="Periodo"
        class="w-40"
      />
      <UButton
        color="neutral"
        variant="ghost"
        icon="i-lucide-refresh-cw"
        aria-label="Actualizar analítica"
        class="size-11 justify-center lg:size-auto lg:px-2.5"
        :loading="insights.loading.value"
        @click="insights.load()"
      />
    </template>

    <div
      v-if="insights.loading.value && summary === null"
      class="space-y-3"
      aria-busy="true"
      aria-label="Cargando analítica"
    >
      <div class="grid grid-cols-2 gap-3 md:grid-cols-4">
        <USkeleton
          v-for="n in 8"
          :key="n"
          class="h-20"
        />
      </div>
      <USkeleton class="h-56 w-full" />
    </div>

    <UAlert
      v-else-if="insights.error.value && summary === null"
      color="error"
      variant="subtle"
      icon="i-lucide-circle-alert"
      title="No se pudo cargar la analítica"
      :description="insights.error.value"
      :actions="[{ label: 'Reintentar', color: 'neutral', variant: 'outline', onClick: () => insights.load() }]"
    />

    <template v-else-if="summary && r">
      <UAlert
        v-if="insights.error.value"
        color="warning"
        variant="subtle"
        icon="i-lucide-triangle-alert"
        title="Los datos pueden estar desactualizados"
        :description="insights.error.value"
      />

      <dl class="grid grid-cols-2 gap-3 md:grid-cols-4">
        <KpiTile
          label="Preguntas"
          :value="formatCount(summary.totals.questions)"
          :hint="summary.totals.opted_out > 0 ? `${formatCount(summary.totals.opted_out)} sin guardar texto` : undefined"
        />
        <KpiTile
          label="Respondidas"
          :value="formatPercent(r.answered)"
          :hint="`${formatCount(summary.totals.answered)} con citas`"
        />
        <KpiTile
          label="Sin respuesta"
          :value="formatPercent(r.abstained)"
          :hint="abstainedHint(summary.totals)"
        />
        <KpiTile
          label="No disponible"
          :value="formatPercent(r.unavailable)"
          :hint="`${formatCount(summary.totals.unavailable)} fallos del servicio`"
        />
        <KpiTile
          label="Satisfacción"
          :value="formatPercent(r.satisfaction)"
          :hint="`${formatCount(summary.totals.feedback_up)} útiles · ${formatCount(summary.totals.feedback_down)} no útiles`"
        />
        <KpiTile
          label="Respuestas valoradas"
          :value="formatPercent(r.feedbackShare)"
          hint="valoraciones / preguntas"
        />
        <KpiTile
          label="Latencia p50"
          :value="formatMs(summary.latency_ms.p50)"
          :hint="`p95: ${formatMs(summary.latency_ms.p95)}`"
        />
        <KpiTile
          label="Tokens por respuesta"
          :value="summary.tokens ? formatCount(summary.tokens.per_answer_avg === null ? null : Math.round(summary.tokens.per_answer_avg)) : '—'"
          :hint="summary.tokens ? `${formatCount(summary.tokens.total)} en total` : 'sin datos de consumo'"
        />
      </dl>

      <UEmpty
        v-if="empty"
        icon="i-lucide-chart-no-axes-column"
        title="Sin preguntas en este periodo"
        description="Cuando el asistente reciba consultas, aquí verás su evolución, los vacíos de contenido y los documentos más citados."
        variant="naked"
      />

      <template v-else>
        <section
          aria-labelledby="h-daily"
          class="rounded-lg p-3 ring ring-default sm:p-4"
        >
          <h2
            id="h-daily"
            class="mb-3 text-sm font-semibold text-highlighted"
          >
            Preguntas por día
          </h2>
          <DailyBars :points="daily" />
        </section>

        <div class="grid gap-5 lg:grid-cols-2">
          <section
            aria-labelledby="h-reasons"
            class="rounded-lg p-3 ring ring-default sm:p-4"
          >
            <h2
              id="h-reasons"
              class="mb-3 text-sm font-semibold text-highlighted"
            >
              Motivos sin respuesta
            </h2>
            <p
              v-if="summary.reasons.length === 0"
              class="text-sm text-muted"
            >
              Todas las preguntas del periodo recibieron respuesta.
            </p>
            <ul
              v-else
              class="space-y-2.5"
            >
              <li
                v-for="item in summary.reasons"
                :key="item.reason"
              >
                <div class="flex justify-between gap-3 text-sm">
                  <span class="min-w-0 wrap-break-word">{{ reasonLabel(item.reason) }}</span>
                  <span class="shrink-0 tabular-nums text-muted">
                    {{ formatCount(item.count) }} · {{ formatPercent(summary.totals.questions ? item.count / summary.totals.questions : null) }}
                  </span>
                </div>
                <div
                  class="mt-1 h-1.5 rounded-full bg-elevated"
                  aria-hidden="true"
                >
                  <div
                    class="h-full rounded-full bg-[#f47230]"
                    :style="{ width: `${(item.count / reasonMax) * 100}%` }"
                  />
                </div>
              </li>
            </ul>
          </section>

          <section
            aria-labelledby="h-docs"
            class="rounded-lg p-3 ring ring-default sm:p-4"
          >
            <h2
              id="h-docs"
              class="mb-3 text-sm font-semibold text-highlighted"
            >
              Documentos más citados
            </h2>
            <p
              v-if="summary.top_documents.length === 0"
              class="text-sm text-muted"
            >
              Aún no hay respuestas con citas en este periodo.
            </p>
            <ol
              v-else
              class="space-y-2.5"
            >
              <li
                v-for="doc in summary.top_documents"
                :key="doc.document_id"
              >
                <div class="flex justify-between gap-3 text-sm">
                  <span class="min-w-0 wrap-break-word">{{ doc.title ?? `Documento ${doc.document_id}` }}</span>
                  <span class="shrink-0 tabular-nums text-muted">{{ formatCount(doc.citations) }} citas</span>
                </div>
                <div
                  class="mt-1 h-1.5 rounded-full bg-elevated"
                  aria-hidden="true"
                >
                  <div
                    class="h-full rounded-full bg-[#257de0]"
                    :style="{ width: `${(doc.citations / docMax) * 100}%` }"
                  />
                </div>
              </li>
            </ol>
          </section>
        </div>

        <div class="grid gap-5 lg:grid-cols-2">
          <section
            v-for="block in [
              { id: 'h-top', title: 'Preguntas más frecuentes', groups: insights.topQuestions.value, gap: false,
                empty: 'Aún no hay preguntas repetidas en este periodo.' },
              { id: 'h-gaps', title: 'Vacíos de contenido', groups: insights.gaps.value, gap: true,
                empty: 'No hay preguntas sin respuesta: el corpus cubre lo que se ha preguntado.' },
            ]"
            :key="block.id"
            :aria-labelledby="block.id"
            class="rounded-lg p-3 ring ring-default sm:p-4"
          >
            <h2
              :id="block.id"
              class="text-sm font-semibold text-highlighted"
            >
              {{ block.title }}
            </h2>
            <p
              v-if="block.gap"
              class="mb-2 text-xs text-muted"
            >
              Preguntas que el asistente no pudo responder: indican documentos o secciones que faltan.
            </p>
            <p
              v-if="block.groups.length === 0"
              class="mt-2 text-sm text-muted"
            >
              {{ block.empty }}
            </p>
            <ol
              v-else
              class="mt-2 divide-y divide-default"
            >
              <li
                v-for="group in block.groups"
                :key="group.signature"
                class="flex items-start gap-3 py-2"
              >
                <div class="min-w-0 flex-1">
                  <p class="text-sm wrap-break-word text-default">
                    {{ groupText(group) }}
                  </p>
                  <p class="mt-0.5 text-xs text-muted">
                    {{ formatCount(group.count) }} veces · {{ formatCount(group.distinct_clients) }} usuarios ·
                    <template v-if="block.gap">
                      {{ reasonLabel(group.top_reason) }}
                    </template>
                    <template v-else>
                      {{ answeredShare(group) }} respondidas
                    </template>
                    <template v-if="group.faq_id">
                      · en preguntas frecuentes
                    </template>
                  </p>
                </div>
                <UButton
                  v-if="block.gap && group.faq_id === null && group.example"
                  size="xs"
                  color="neutral"
                  variant="outline"
                  icon="i-lucide-plus"
                  class="min-h-11 shrink-0 sm:min-h-0"
                  :aria-label="`Crear pregunta frecuente manual: ${groupText(group)}`"
                  @click="emit('createFaq', group.example ?? '')"
                >
                  <span class="hidden sm:inline">Crear FAQ</span>
                </UButton>
              </li>
            </ol>
          </section>
        </div>
      </template>

      <section
        aria-labelledby="h-run"
        class="flex flex-col gap-3 rounded-lg p-3 ring ring-default sm:flex-row sm:items-center sm:p-4"
      >
        <div class="min-w-0 flex-1">
          <h2
            id="h-run"
            class="text-sm font-semibold text-highlighted"
          >
            Mantenimiento
          </h2>
          <p class="text-sm text-muted">
            {{ runLabel(summary.last_run) }}
          </p>
          <p class="text-xs text-muted">
            Se ejecuta solo cada 6 horas: purga por retención y recálculo de preguntas frecuentes.
          </p>
        </div>
        <UButton
          color="neutral"
          variant="outline"
          icon="i-lucide-rotate-ccw"
          label="Recalcular ahora"
          class="min-h-11 justify-center sm:min-h-0"
          :loading="insights.recomputing.value"
          :disabled="insights.recomputing.value"
          @click="recompute"
        />
      </section>
    </template>
  </PanelShell>
</template>
