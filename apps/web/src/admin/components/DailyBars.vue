<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, useTemplateRef } from 'vue'
import UButton from '@nuxt/ui/components/Button.vue'
import { SERIES, describeDaily, formatCount, formatDay, layoutBars, topRoundedPath, type SeriesKey } from '../lib/insights'
import type { DailyPoint } from '../insights-types'

const props = defineProps<{ points: readonly DailyPoint[] }>()

/** Paleta categórica validada (orden fijo, sin ciclos). Contraste < 3:1 en 2 tonos: hay tabla. */
const COLORS: Readonly<Record<SeriesKey, string>> = {
  answered: '#257de0',
  abstained: '#f47230',
  unavailable: '#00b894',
}

const HEIGHT = 200
const container = useTemplateRef<HTMLDivElement>('container')
const width = ref(640)
const active = shallowRef<number | null>(null)
const showTable = ref(false)
let observer: ResizeObserver | null = null

onMounted(() => {
  const el = container.value
  if (!el) return
  width.value = Math.max(240, el.clientWidth)
  if (typeof ResizeObserver !== 'undefined') {
    observer = new ResizeObserver(entries => {
      const next = entries[0]?.contentRect.width
      if (next) width.value = Math.max(240, next)
    })
    observer.observe(el)
  }
})
onBeforeUnmount(() => observer?.disconnect())

const layout = computed(() => layoutBars(props.points, { width: width.value, height: HEIGHT }))
const label = computed(() => describeDaily(props.points))
/** Etiquetas del eje X: primera, última y algunas intermedias según el ancho. */
const xLabels = computed(() => {
  const bars = layout.value.bars
  if (bars.length === 0) return []
  const every = Math.max(1, Math.ceil(bars.length / Math.max(2, Math.floor(width.value / 70))))
  return bars.filter((_, i) => i % every === 0 || i === bars.length - 1)
    .map(bar => ({ x: bar.x + bar.width / 2, text: formatDay(bar.date) }))
})
const activeBar = computed(() => (active.value === null ? null : layout.value.bars[active.value] ?? null))
const activePoint = computed(() => (active.value === null ? null : props.points[active.value] ?? null))
const tooltipLeft = computed(() => {
  const bar = activeBar.value
  if (!bar) return 0
  return Math.min(Math.max(bar.x + bar.width / 2, 70), width.value - 70)
})

function onKey(event: KeyboardEvent): void {
  const n = props.points.length
  if (n === 0) return
  const moves: Record<string, number> = { ArrowRight: 1, ArrowLeft: -1, Home: -n, End: n }
  const delta = moves[event.key]
  if (delta === undefined) return
  event.preventDefault()
  const current = active.value ?? (delta > 0 ? -1 : n)
  active.value = Math.min(n - 1, Math.max(0, current + delta))
}

function isTop(bar: { segments: { key: SeriesKey }[] }, key: SeriesKey): boolean {
  return bar.segments[bar.segments.length - 1]?.key === key
}
</script>

<template>
  <figure class="min-w-0">
    <div class="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1">
      <ul
        class="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted"
        aria-label="Leyenda"
      >
        <li
          v-for="series in SERIES"
          :key="series.key"
          class="flex items-center gap-1.5"
        >
          <span
            class="size-2.5 rounded-sm"
            :style="{ background: COLORS[series.key] }"
            aria-hidden="true"
          />
          {{ series.label }}
        </li>
      </ul>
      <UButton
        size="xs"
        color="neutral"
        variant="link"
        class="ms-auto min-h-11 sm:min-h-0"
        :icon="showTable ? 'i-lucide-chart-column' : 'i-lucide-table'"
        :label="showTable ? 'Ver gráfico' : 'Ver tabla'"
        :aria-pressed="showTable"
        @click="showTable = !showTable"
      />
    </div>

    <div
      v-show="!showTable"
      ref="container"
      class="relative"
    >
      <svg
        role="img"
        :aria-label="label"
        :width="width"
        :height="HEIGHT"
        :viewBox="`0 0 ${width} ${HEIGHT}`"
        class="block max-w-full rounded-sm focus-visible:outline-2 focus-visible:outline-primary"
        tabindex="0"
        @keydown="onKey"
        @blur="active = null"
        @pointerleave="active = null"
      >
        <g aria-hidden="true">
          <g
            v-for="tick in layout.ticks"
            :key="tick.value"
          >
            <line
              :x1="layout.plot.left"
              :x2="width"
              :y1="tick.y"
              :y2="tick.y"
              :stroke="tick.value === 0 ? '#94a3b8' : '#e2e8f0'"
              stroke-width="1"
            />
            <text
              :x="layout.plot.left - 6"
              :y="tick.y"
              text-anchor="end"
              dominant-baseline="middle"
              class="fill-(--ui-text-muted) text-[11px] tabular-nums"
            >{{ formatCount(tick.value) }}</text>
          </g>
          <g
            v-for="(bar, index) in layout.bars"
            :key="bar.date"
            :opacity="active === null || active === index ? 1 : 0.55"
          >
            <template
              v-for="segment in bar.segments"
              :key="segment.key"
            >
              <path
                v-if="isTop(bar, segment.key)"
                :d="topRoundedPath(bar.x, segment.y, bar.width, segment.height, 4)"
                :fill="COLORS[segment.key]"
              />
              <rect
                v-else
                :x="bar.x"
                :y="segment.y"
                :width="bar.width"
                :height="segment.height"
                :fill="COLORS[segment.key]"
              />
            </template>
            <rect
              :x="bar.x - 1"
              :y="layout.plot.top"
              :width="bar.width + 2"
              :height="layout.plot.height"
              fill="transparent"
              @pointerenter="active = index"
              @pointerdown="active = index"
            />
          </g>
          <text
            v-for="item in xLabels"
            :key="item.x"
            :x="item.x"
            :y="HEIGHT - 6"
            text-anchor="middle"
            class="fill-(--ui-text-muted) text-[11px]"
          >{{ item.text }}</text>
        </g>
      </svg>
      <div
        v-if="activeBar && activePoint"
        class="pointer-events-none absolute top-0 z-10 w-36 -translate-x-1/2 rounded-md bg-default p-2 text-xs shadow-md ring ring-default"
        :style="{ left: `${tooltipLeft}px` }"
        role="status"
      >
        <p class="mb-1 font-medium text-highlighted">
          {{ formatDay(activePoint.date) }} · {{ formatCount(activePoint.questions) }} preguntas
        </p>
        <p
          v-for="series in SERIES"
          :key="series.key"
          class="flex items-center gap-1.5 text-muted"
        >
          <span
            class="h-0.5 w-3"
            :style="{ background: COLORS[series.key] }"
            aria-hidden="true"
          />
          <span class="font-semibold tabular-nums text-highlighted">{{ formatCount(activePoint[series.key]) }}</span>
          {{ series.label.toLowerCase() }}
        </p>
      </div>
      <p class="mt-1 text-xs text-muted">
        Días en UTC (Colombia es UTC−5). Usa ← → sobre el gráfico para recorrer los días.
      </p>
    </div>

    <div
      v-if="showTable"
      class="max-h-80 overflow-auto rounded-md ring ring-default"
    >
      <table class="w-full text-sm">
        <caption class="sr-only">
          {{ label }}
        </caption>
        <thead class="sticky top-0 bg-elevated text-xs text-muted">
          <tr>
            <th
              scope="col"
              class="px-3 py-2 text-start font-medium"
            >
              Día (UTC)
            </th>
            <th
              scope="col"
              class="px-3 py-2 text-end font-medium"
            >
              Total
            </th>
            <th
              v-for="series in SERIES"
              :key="series.key"
              scope="col"
              class="px-3 py-2 text-end font-medium"
            >
              {{ series.label }}
            </th>
          </tr>
        </thead>
        <tbody class="divide-y divide-default tabular-nums">
          <tr
            v-for="point in points"
            :key="point.date"
          >
            <th
              scope="row"
              class="px-3 py-1.5 text-start font-normal"
            >
              {{ point.date }}
            </th>
            <td class="px-3 py-1.5 text-end">
              {{ formatCount(point.questions) }}
            </td>
            <td
              v-for="series in SERIES"
              :key="series.key"
              class="px-3 py-1.5 text-end"
            >
              {{ formatCount(point[series.key]) }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </figure>
</template>
