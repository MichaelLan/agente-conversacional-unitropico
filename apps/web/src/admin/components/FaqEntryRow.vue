<script setup lang="ts">
import { computed, ref } from 'vue'
import UBadge from '@nuxt/ui/components/Badge.vue'
import UButton from '@nuxt/ui/components/Button.vue'
import UDropdownMenu from '@nuxt/ui/components/DropdownMenu.vue'
import UInput from '@nuxt/ui/components/Input.vue'
import USelect from '@nuxt/ui/components/Select.vue'
import type { DropdownMenuItem } from '@nuxt/ui'
import { ACTION_LABELS, QUESTION_MAX, SOURCE_BADGES, actionsFor, canDelete, validateQuestion, type FaqAction } from '../lib/faq'
import { formatCount, formatPercent } from '../lib/insights'
import { formatTimestamp } from '../lib/versions'
import { FAQ_CATEGORIES, type FaqEntry } from '../faq-types'

const props = defineProps<{
  entry: FaqEntry
  busy: string | undefined
  canMoveUp: boolean
  canMoveDown: boolean
  canMerge: boolean
}>()
const emit = defineEmits<{
  action: [action: FaqAction]
  edit: [text: string]
  category: [id: string]
  move: [direction: -1 | 1]
  merge: []
  remove: []
}>()

const ACTION_ICONS: Readonly<Record<FaqAction, string>> = {
  approve: 'i-lucide-globe',
  hide: 'i-lucide-eye-off',
  unhide: 'i-lucide-eye',
  pin: 'i-lucide-pin',
  unpin: 'i-lucide-pin-off',
}

const editing = ref(false)
const draft = ref('')
const check = computed(() => validateQuestion(draft.value))
const locked = computed(() => props.busy !== undefined)
const categoryItems = FAQ_CATEGORIES.map(category => ({ label: category.label, value: category.id as string }))
const category = computed({
  get: () => props.entry.category,
  set: (value: string) => { if (value !== props.entry.category) emit('category', value) },
})

const hasUsage = computed(() => props.entry.ask_count > 0 || props.entry.clicks > 0)

function startEdit(): void {
  draft.value = props.entry.question
  editing.value = true
}
function save(): void {
  if (!check.value.ok) return
  emit('edit', check.value.value)
  editing.value = false
}

const menu = computed<DropdownMenuItem[][]>(() => {
  const main = actionsFor(props.entry).map(action => ({
    label: ACTION_LABELS[action],
    icon: ACTION_ICONS[action],
    disabled: locked.value,
    onSelect: () => emit('action', action),
  }))
  const more: DropdownMenuItem[] = [
    { label: 'Editar texto', icon: 'i-lucide-pencil', disabled: locked.value, onSelect: startEdit },
  ]
  if (props.canMerge) more.push({ label: 'Fusionar con…', icon: 'i-lucide-merge', disabled: locked.value, onSelect: () => emit('merge') })
  if (canDelete(props.entry)) more.push({ label: 'Eliminar', icon: 'i-lucide-trash-2', color: 'error', disabled: locked.value, onSelect: () => emit('remove') })
  return [main, more]
})
</script>

<template>
  <li
    class="flex flex-col gap-2 p-3 sm:flex-row sm:items-start"
    :aria-busy="locked"
  >
    <div class="min-w-0 flex-1 space-y-1.5">
      <div class="flex flex-wrap items-center gap-1.5">
        <UBadge
          :color="SOURCE_BADGES[entry.source].color"
          variant="subtle"
          size="sm"
          :label="SOURCE_BADGES[entry.source].label"
        />
        <UBadge
          v-if="entry.pinned"
          color="neutral"
          variant="outline"
          size="sm"
          icon="i-lucide-pin"
          label="Fijada"
        />
        <UBadge
          v-if="entry.edited"
          color="neutral"
          variant="outline"
          size="sm"
          label="Texto editado"
        />
        <span
          v-if="busy"
          class="text-xs text-muted"
        >{{ busy }}…</span>
      </div>

      <form
        v-if="editing"
        class="space-y-1"
        @submit.prevent="save"
      >
        <UInput
          v-model="draft"
          :maxlength="QUESTION_MAX + 20"
          aria-label="Texto de la pregunta"
          class="w-full"
          autofocus
          @keydown.esc="editing = false"
        />
        <p
          class="text-xs"
          :class="check.ok ? 'text-muted' : 'text-error'"
          aria-live="polite"
        >
          {{ check.ok ? `${[...check.value].length}/${QUESTION_MAX} caracteres` : check.message }}
        </p>
        <div class="flex gap-2">
          <UButton
            type="submit"
            size="sm"
            color="neutral"
            label="Guardar"
            class="min-h-11 sm:min-h-0"
            :disabled="!check.ok"
          />
          <UButton
            size="sm"
            color="neutral"
            variant="outline"
            label="Cancelar"
            class="min-h-11 sm:min-h-0"
            @click="editing = false"
          />
        </div>
      </form>
      <p
        v-else
        class="text-sm font-medium wrap-break-word text-highlighted"
      >
        {{ entry.question }}
      </p>
      <p
        v-if="entry.edited && entry.auto_question && entry.auto_question !== entry.question"
        class="text-xs wrap-break-word text-muted"
      >
        Texto automático: {{ entry.auto_question }}
      </p>

      <p class="text-xs text-muted">
        <template v-if="hasUsage">
          {{ formatCount(entry.ask_count) }} veces · {{ formatCount(entry.distinct_clients) }} usuarios ·
          {{ formatPercent(entry.answered_rate) }} respondidas ·
          {{ formatCount(entry.up_votes) }} útiles / {{ formatCount(entry.down_votes) }} no útiles ·
          {{ formatCount(entry.clicks) }} clics
          <template v-if="entry.last_asked_at">
            · última {{ formatTimestamp(entry.last_asked_at) }}
          </template>
        </template>
        <template v-else>
          Sin uso registrado en la ventana de 90 días.
        </template>
        <template v-if="entry.aliases.length">
          · {{ entry.aliases.length }} {{ entry.aliases.length === 1 ? 'variante fusionada' : 'variantes fusionadas' }}
        </template>
      </p>
    </div>

    <div class="flex shrink-0 items-center gap-1">
      <USelect
        v-model="category"
        :items="categoryItems"
        :disabled="locked"
        :aria-label="`Categoría de «${entry.question}»`"
        size="sm"
        class="w-44 min-w-0 max-sm:flex-1"
      />
      <UButton
        color="neutral"
        variant="ghost"
        icon="i-lucide-arrow-up"
        :aria-label="`Subir «${entry.question}»`"
        class="size-11 justify-center sm:size-8"
        :disabled="locked || !canMoveUp"
        @click="emit('move', -1)"
      />
      <UButton
        color="neutral"
        variant="ghost"
        icon="i-lucide-arrow-down"
        :aria-label="`Bajar «${entry.question}»`"
        class="size-11 justify-center sm:size-8"
        :disabled="locked || !canMoveDown"
        @click="emit('move', 1)"
      />
      <UDropdownMenu
        :items="menu"
        :content="{ align: 'end' }"
      >
        <UButton
          color="neutral"
          variant="ghost"
          icon="i-lucide-ellipsis-vertical"
          :aria-label="`Acciones de «${entry.question}»`"
          class="size-11 justify-center sm:size-8"
          :loading="locked"
        />
      </UDropdownMenu>
    </div>
  </li>
</template>
