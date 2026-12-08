<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import UAlert from '@nuxt/ui/components/Alert.vue'
import UButton from '@nuxt/ui/components/Button.vue'
import UEmpty from '@nuxt/ui/components/Empty.vue'
import UInput from '@nuxt/ui/components/Input.vue'
import USelect from '@nuxt/ui/components/Select.vue'
import USkeleton from '@nuxt/ui/components/Skeleton.vue'
import USwitch from '@nuxt/ui/components/Switch.vue'
import UTabs from '@nuxt/ui/components/Tabs.vue'
import { useToast } from '@nuxt/ui/composables/useToast'
import PanelShell from './PanelShell.vue'
import FaqEntryRow from './FaqEntryRow.vue'
import ConfirmDialog from './ConfirmDialog.vue'
import DataRightsCard from './DataRightsCard.vue'
import { useFaqCuration } from '../composables/useFaqCuration'
import { FAQ_TABS, QUESTION_MAX, mergeTargets, movePatches, validateQuestion, type FaqAction } from '../lib/faq'
import { formatTimestamp } from '../lib/versions'
import { FAQ_CATEGORIES, type FaqEntry, type FaqStatus } from '../faq-types'
import type { ActionResult } from '../types'
import type { AdminSession } from '../composables/useAdminSession'

const props = defineProps<{ session: AdminSession; draft?: string | null | undefined }>()
const emit = defineEmits<{ draftUsed: [] }>()

const faq = useFaqCuration({ session: props.session })
const toast = useToast()
void faq.load()
void faq.loadPreview()

function notify(result: ActionResult): void {
  if (result.message === 'Sin cambios.') return
  toast.add({ title: result.message, color: result.ok ? 'success' : 'error', icon: result.ok ? 'i-lucide-circle-check' : 'i-lucide-circle-alert' })
}

const tab = ref<FaqStatus>('approved')
const tabItems = computed(() => FAQ_TABS.map(item => ({ label: `${item.label} (${faq.counts.value[item.value]})`, value: item.value })))
const list = computed(() => faq.byStatus(tab.value))

const canMove = (entry: FaqEntry, direction: -1 | 1): boolean => movePatches(list.value, entry.id, direction).length > 0

async function act(entry: FaqEntry, action: FaqAction): Promise<void> {
  notify(await faq.act(entry, action))
  if (action === 'approve' || action === 'hide' || action === 'unhide') void faq.loadPreview()
}

// Nueva pregunta manual (también desde «Crear FAQ» en Vacíos de contenido).
const createOpen = ref(false)
const newText = ref('')
const newCategory = ref<string>('otros')
const newPinned = ref(false)
const newTouched = ref(false)
const newCheck = computed(() => validateQuestion(newText.value))
const categoryItems = FAQ_CATEGORIES.map(category => ({ label: category.label, value: category.id as string }))

watch(() => props.draft, value => {
  if (value) {
    newText.value = value
    newTouched.value = false
    createOpen.value = true
    emit('draftUsed')
  }
}, { immediate: true })

async function create(): Promise<void> {
  newTouched.value = true
  if (!newCheck.value.ok) return
  const result = await faq.create(newText.value, newCategory.value, newPinned.value)
  notify(result)
  if (result.ok) {
    newText.value = ''
    newPinned.value = false
    newTouched.value = false
    createOpen.value = false
    tab.value = 'approved'
    void faq.loadPreview()
  }
}

// Fusión
const mergeOpen = ref(false)
const mergeSource = ref<FaqEntry | null>(null)
const mergeInto = ref<string | undefined>(undefined)
const mergeItems = computed(() => (mergeSource.value
  ? mergeTargets(faq.entries.value, mergeSource.value.id).map(entry => ({ label: entry.question, value: entry.id }))
  : []))
function askMerge(entry: FaqEntry): void {
  mergeSource.value = entry
  mergeInto.value = undefined
  mergeOpen.value = true
}
async function confirmMerge(): Promise<void> {
  if (!mergeSource.value || !mergeInto.value) return
  const result = await faq.merge(mergeSource.value, mergeInto.value)
  mergeOpen.value = false
  notify(result)
  void faq.loadPreview()
}

// Eliminación (solo manuales)
const removeOpen = ref(false)
const removeTarget = ref<FaqEntry | null>(null)
function askRemove(entry: FaqEntry): void {
  removeTarget.value = entry
  removeOpen.value = true
}
async function confirmRemove(): Promise<void> {
  if (!removeTarget.value) return
  const result = await faq.remove(removeTarget.value)
  removeOpen.value = false
  notify(result)
  void faq.loadPreview()
}

async function recompute(): Promise<void> {
  notify(await faq.recompute())
}

const busyAny = computed(() => Object.keys(faq.busy.value).length > 0)
</script>

<template>
  <PanelShell
    id="preguntas-frecuentes"
    title="Preguntas frecuentes"
    :announcement="faq.announcement.value"
  >
    <template #actions>
      <UButton
        color="neutral"
        variant="outline"
        icon="i-lucide-rotate-ccw"
        aria-label="Recalcular ahora"
        class="min-h-11 lg:min-h-0"
        :loading="faq.recomputing.value"
        :disabled="faq.recomputing.value"
        @click="recompute"
      >
        <span class="sr-only sm:not-sr-only">Recalcular ahora</span>
      </UButton>
      <UButton
        color="neutral"
        icon="i-lucide-plus"
        aria-label="Nueva pregunta manual"
        class="min-h-11 lg:min-h-0"
        @click="createOpen = !createOpen"
      >
        <span class="sr-only sm:not-sr-only">Nueva</span>
      </UButton>
    </template>

    <p class="text-sm text-muted">
      <template v-if="faq.publishMode.value === 'auto'">
        Publicación automática: una pregunta aparece en el chat cuando se ha hecho al menos 3 veces,
        por 2 usuarios distintos y con 60 % de respuestas. «En revisión» reúne las que no se publican
        solas porque su texto podría contener datos personales.
      </template>
      <template v-else>
        Publicación con revisión: las preguntas que cumplen el umbral quedan «En revisión» hasta que las publiques.
      </template>
      Puedes ocultarlas, fijarlas, ordenarlas, corregir su texto o fusionar variantes.
    </p>
    <form
      v-if="createOpen"
      class="space-y-3 rounded-lg p-3 ring ring-default sm:p-4"
      aria-labelledby="h-new"
      @submit.prevent="create"
    >
      <h2
        id="h-new"
        class="text-sm font-semibold text-highlighted"
      >
        Nueva pregunta manual
      </h2>
      <div class="grid gap-2 sm:grid-cols-[1fr_14rem]">
        <UInput
          v-model="newText"
          aria-label="Texto de la nueva pregunta"
          placeholder="¿Cuándo abre la convocatoria de alimentación?"
          :maxlength="QUESTION_MAX + 20"
          :color="newTouched && !newCheck.ok ? 'error' : 'primary'"
        />
        <USelect
          v-model="newCategory"
          :items="categoryItems"
          aria-label="Categoría"
        />
      </div>
      <p
        v-if="newTouched && !newCheck.ok"
        class="text-xs text-error"
        aria-live="polite"
      >
        {{ newCheck.message }}
      </p>
      <div class="flex flex-wrap items-center gap-3">
        <USwitch
          v-model="newPinned"
          label="Fijar al inicio"
        />
        <div class="ms-auto flex gap-2">
          <UButton
            color="neutral"
            variant="outline"
            label="Cancelar"
            class="min-h-11 sm:min-h-0"
            @click="createOpen = false"
          />
          <UButton
            type="submit"
            color="neutral"
            label="Publicar"
            class="min-h-11 sm:min-h-0"
            :loading="faq.creating.value"
          />
        </div>
      </div>
    </form>

    <div
      v-if="faq.loading.value && !faq.loaded.value"
      class="space-y-3"
      aria-busy="true"
      aria-label="Cargando preguntas frecuentes"
    >
      <USkeleton
        v-for="n in 4"
        :key="n"
        class="h-20 w-full"
      />
    </div>
    <UAlert
      v-else-if="faq.error.value && !faq.loaded.value"
      color="error"
      variant="subtle"
      icon="i-lucide-circle-alert"
      title="No se pudieron cargar las preguntas frecuentes"
      :description="faq.error.value"
      :actions="[{ label: 'Reintentar', color: 'neutral', variant: 'outline', onClick: () => faq.load() }]"
    />
    <template v-else>
      <UAlert
        v-if="faq.error.value"
        color="warning"
        variant="subtle"
        icon="i-lucide-triangle-alert"
        :title="faq.error.value"
      />
      <UTabs
        v-model="tab"
        :items="tabItems"
        :content="false"
        variant="link"
        color="neutral"
        aria-label="Estado de las preguntas"
        :ui="{ list: 'overflow-x-auto', trigger: 'min-h-11 sm:min-h-0 shrink-0' }"
      />
      <UEmpty
        v-if="list.length === 0"
        icon="i-lucide-list-checks"
        :title="tab === 'approved' ? 'No hay preguntas publicadas' : tab === 'candidate' ? 'Nada pendiente de revisión' : 'No hay preguntas ocultas'"
        :description="tab === 'approved' ? 'Las preguntas aparecerán a medida que el chat reciba consultas, o puedes crear una manual.' : 'Cambia de pestaña para ver el resto.'"
        variant="naked"
      />
      <ul
        v-else
        class="divide-y divide-default rounded-lg ring ring-default"
        :aria-busy="busyAny"
      >
        <FaqEntryRow
          v-for="entry in list"
          :key="entry.id"
          :entry="entry"
          :busy="faq.busy.value[entry.id]"
          :can-move-up="canMove(entry, -1)"
          :can-move-down="canMove(entry, 1)"
          :can-merge="mergeTargets(faq.entries.value, entry.id).length > 0"
          @action="act(entry, $event)"
          @edit="faq.editQuestion(entry, $event).then(notify)"
          @category="faq.setCategory(entry, $event).then(notify)"
          @move="faq.move(entry, $event).then(notify)"
          @merge="askMerge(entry)"
          @remove="askRemove(entry)"
        />
      </ul>
    </template>

    <section
      aria-labelledby="h-preview"
      class="rounded-lg p-3 ring ring-default sm:p-4"
    >
      <div class="flex items-start gap-2">
        <div class="min-w-0 flex-1">
          <h2
            id="h-preview"
            class="text-sm font-semibold text-highlighted"
          >
            Lo que ve el público
          </h2>
          <p class="text-xs text-muted">
            Respuesta de <code>GET /api/faq</code> (caché de hasta 5 minutos).
            <template v-if="faq.preview.value?.generated_at">
              Generada {{ formatTimestamp(faq.preview.value.generated_at) }}.
            </template>
            <template v-if="faq.preview.value?.source === 'seed'">
              Solo preguntas semilla: aún no hay suficiente uso real.
            </template>
            <template v-else-if="faq.preview.value?.source === 'mixed'">
              Uso real completado con preguntas semilla.
            </template>
          </p>
        </div>
        <UButton
          size="sm"
          color="neutral"
          variant="ghost"
          icon="i-lucide-refresh-cw"
          aria-label="Actualizar vista previa"
          class="size-11 justify-center sm:size-8"
          @click="faq.loadPreview()"
        />
      </div>
      <p
        v-if="faq.previewError.value"
        class="mt-2 text-sm text-warning"
      >
        {{ faq.previewError.value }}
      </p>
      <p
        v-else-if="faq.preview.value && faq.preview.value.categories.length === 0"
        class="mt-2 text-sm text-muted"
      >
        La lista pública está vacía.
      </p>
      <div
        v-else-if="faq.preview.value"
        class="mt-3 grid gap-4 sm:grid-cols-2 lg:grid-cols-3"
      >
        <div
          v-for="category in faq.preview.value.categories"
          :key="category.id"
        >
          <h3 class="text-xs font-semibold text-highlighted">
            {{ category.label }}
          </h3>
          <ol class="mt-1 list-decimal space-y-0.5 ps-5 text-sm text-default">
            <li
              v-for="question in category.questions"
              :key="question.id"
              class="wrap-break-word"
            >
              {{ question.text }}
            </li>
          </ol>
        </div>
      </div>
    </section>

    <DataRightsCard
      :session="session"
      :privacy="faq.preview.value?.privacy ?? null"
      :privacy-error="faq.previewError.value"
    />

    <ConfirmDialog
      v-model:open="mergeOpen"
      title="Fusionar preguntas"
      :description="mergeSource?.question"
      confirm-label="Fusionar"
      :confirm-disabled="!mergeInto"
      :busy="mergeSource !== null && faq.busy.value[mergeSource.id] !== undefined"
      @confirm="confirmMerge"
    >
      <div class="space-y-2">
        <p class="text-sm">
          Sus variantes y estadísticas pasarán a la pregunta destino y esta quedará oculta.
        </p>
        <USelect
          :model-value="mergeInto as string"
          :items="mergeItems"
          placeholder="Elige la pregunta destino"
          aria-label="Pregunta destino"
          class="w-full"
          @update:model-value="mergeInto = $event"
        />
      </div>
    </ConfirmDialog>

    <ConfirmDialog
      v-model:open="removeOpen"
      title="Eliminar pregunta manual"
      :description="removeTarget?.question"
      confirm-label="Eliminar"
      danger
      :busy="removeTarget !== null && faq.busy.value[removeTarget.id] !== undefined"
      @confirm="confirmRemove"
    >
      <p class="text-sm">
        La pregunta dejará de mostrarse en el chat. Esta acción no se puede deshacer.
      </p>
    </ConfirmDialog>
  </PanelShell>
</template>
