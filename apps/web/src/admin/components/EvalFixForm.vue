<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import UButton from '@nuxt/ui/components/Button.vue'
import UInput from '@nuxt/ui/components/Input.vue'
import USelect from '@nuxt/ui/components/Select.vue'
import UTextarea from '@nuxt/ui/components/Textarea.vue'
import EvalLiteralCheck from './EvalLiteralCheck.vue'
import {
  QUESTION_MAX, formFromRecord, literalCheck, parsePages, recordFromForm, validateForm,
  type EvalDocuments, type EvalRecord, type FixForm, type PageLookup,
} from '../lib/evaluation'

/** Formulario «Corregir»: edita una copia y emite el ítem resultante al guardar. */
const props = defineProps<{
  original: EvalRecord
  initial: EvalRecord
  documents: EvalDocuments
  lookup: PageLookup
  busy: boolean
}>()
const emit = defineEmits<{ save: [record: EvalRecord]; cancel: []; draft: [record: EvalRecord] }>()

const form = ref<FixForm>(formFromRecord(props.initial))
const touched = ref(false)
watch(() => props.initial, value => {
  form.value = formFromRecord(value)
  touched.value = false
})

const draft = computed(() => recordFromForm(form.value, props.original, props.documents))
watch(draft, value => emit('draft', value), { immediate: true })
const errors = computed(() => validateForm(form.value, props.original, props.documents))
const literal = computed(() => literalCheck(form.value.reference_answer, draft.value.gold, props.lookup))

const documentItems = computed(() => Object.entries(props.documents).map(([key, doc]) => ({ label: doc.title, value: key })))
const behaviorItems = [{ label: 'Responder (answer)', value: 'answer' }, { label: 'Abstenerse (abstain)', value: 'abstain' }]
const splitItems = [{ label: 'dev', value: 'dev' }, { label: 'test', value: 'test' }]

const pagesError = (index: number): string | null => {
  const entry = form.value.gold[index]
  return entry ? parsePages(entry.pages, props.documents[entry.document]?.page_count).error : null
}

function addGold(): void {
  const first = Object.keys(props.documents)[0] ?? ''
  form.value.gold.push({ document: first, pages: '', section: '', note: '' })
}

function reset(): void {
  form.value = formFromRecord(props.original)
  touched.value = false
}

function submit(): void {
  touched.value = true
  if (errors.value.length === 0) emit('save', draft.value)
}
</script>

<template>
  <form
    class="space-y-3 rounded-lg p-3 ring ring-default sm:p-4"
    aria-labelledby="h-fix"
    @submit.prevent="submit"
  >
    <h3
      id="h-fix"
      class="text-sm font-semibold text-highlighted"
    >
      Corrección
    </h3>
    <label class="block space-y-1 text-sm">
      <span class="font-medium">Pregunta</span>
      <UTextarea
        v-model="form.question"
        :rows="2"
        autoresize
        :maxlength="QUESTION_MAX + 20"
        class="w-full"
      />
    </label>
    <div class="grid gap-3 sm:grid-cols-2">
      <label class="block space-y-1 text-sm">
        <span class="font-medium">Comportamiento esperado</span>
        <USelect
          v-model="form.expected_behavior"
          :items="behaviorItems"
          class="w-full"
        />
      </label>
      <label class="block space-y-1 text-sm">
        <span class="font-medium">Split</span>
        <USelect
          v-model="form.split"
          :items="splitItems"
          class="w-full"
        />
      </label>
    </div>
    <label class="block space-y-1 text-sm">
      <span class="font-medium">Respuesta de referencia</span>
      <span class="block text-xs text-muted">Copia literal del texto de la página (incluidos sus defectos de OCR). Vacía: se omite.</span>
      <UTextarea
        v-model="form.reference_answer"
        :rows="3"
        autoresize
        class="w-full"
      />
    </label>
    <EvalLiteralCheck
      :check="literal"
      :documents="documents"
    />

    <fieldset class="space-y-2">
      <legend class="text-sm font-medium">
        Evidencia de oro
      </legend>
      <p
        v-if="form.gold.length === 0"
        class="text-xs text-muted"
      >
        Sin entradas (correcto solo para ítems de abstención).
      </p>
      <div
        v-for="(entry, index) in form.gold"
        :key="index"
        class="space-y-2 rounded-md p-3 ring ring-default"
      >
        <label class="block space-y-1 text-sm">
          <span class="font-medium">Documento</span>
          <USelect
            v-model="entry.document"
            :items="documentItems"
            class="w-full"
          />
        </label>
        <div class="grid gap-2 sm:grid-cols-[10rem_1fr]">
          <label class="block space-y-1 text-sm">
            <span class="font-medium">Páginas</span>
            <UInput
              v-model="entry.pages"
              inputmode="numeric"
              placeholder="5, 6"
              :color="pagesError(index) ? 'error' : 'primary'"
              class="w-full"
            />
          </label>
          <label class="block space-y-1 text-sm">
            <span class="font-medium">Sección</span>
            <UInput
              v-model="entry.section"
              placeholder="Artículo 5, numeral 3"
              class="w-full"
            />
          </label>
        </div>
        <p
          v-if="pagesError(index)"
          class="text-xs text-error"
          aria-live="polite"
        >
          {{ pagesError(index) }}
        </p>
        <label class="block space-y-1 text-sm">
          <span class="font-medium">Nota</span>
          <UInput
            v-model="entry.note"
            class="w-full"
          />
        </label>
        <UButton
          size="sm"
          color="neutral"
          variant="ghost"
          icon="i-lucide-trash-2"
          label="Quitar entrada"
          class="min-h-11 sm:min-h-0"
          @click="form.gold.splice(index, 1)"
        />
      </div>
      <UButton
        size="sm"
        color="neutral"
        variant="outline"
        icon="i-lucide-plus"
        label="Añadir entrada de oro"
        class="min-h-11 sm:min-h-0"
        @click="addGold"
      />
    </fieldset>

    <label class="block space-y-1 text-sm">
      <span class="font-medium">Notas</span>
      <UTextarea
        v-model="form.notes"
        :rows="3"
        autoresize
        class="w-full"
      />
    </label>

    <ul
      v-if="touched && errors.length"
      class="list-disc space-y-0.5 ps-5 text-xs text-error"
      aria-live="polite"
    >
      <li
        v-for="message in errors"
        :key="message"
      >
        {{ message }}
      </li>
    </ul>
    <div class="flex flex-wrap gap-2">
      <UButton
        type="submit"
        color="neutral"
        icon="i-lucide-check"
        label="Guardar corrección"
        class="min-h-11 sm:min-h-0"
        :loading="busy"
        :disabled="busy"
      />
      <UButton
        color="neutral"
        variant="outline"
        icon="i-lucide-rotate-ccw"
        label="Restaurar original"
        class="min-h-11 sm:min-h-0"
        @click="reset"
      />
      <UButton
        color="neutral"
        variant="ghost"
        label="Cerrar"
        class="min-h-11 sm:min-h-0"
        @click="emit('cancel')"
      />
    </div>
  </form>
</template>
