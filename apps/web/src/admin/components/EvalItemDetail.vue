<script setup lang="ts">
import { computed, ref, shallowRef } from 'vue'
import UBadge from '@nuxt/ui/components/Badge.vue'
import UButton from '@nuxt/ui/components/Button.vue'
import UIcon from '@nuxt/ui/components/Icon.vue'
import UKbd from '@nuxt/ui/components/Kbd.vue'
import UTextarea from '@nuxt/ui/components/Textarea.vue'
import { useToast } from '@nuxt/ui/composables/useToast'
import EvalFixForm from './EvalFixForm.vue'
import EvalLiteralCheck from './EvalLiteralCheck.vue'
import EvalPageText from './EvalPageText.vue'
import {
  COMMENT_MAX, DECISIONS, DECISION_LABELS, categoryLabel, chatVerdict, citationHitsGold, effectiveItem, highlightTerms,
  literalCheck, pageGroups, stateOf, type Decision, type EvalEntry, type EvalRecord,
} from '../lib/evaluation'
import { formatTimestamp } from '../lib/versions'
import type { ActionResult } from '../types'
import type { UseEvalReview } from '../composables/useEvalReview'

/** Detalle de un ítem: decisión, corrección, comentario, oro con texto de página y chat. */
const props = defineProps<{ entry: EvalEntry; ev: UseEvalReview }>()

const toast = useToast()
function notify(result: ActionResult): void {
  if (result.message === 'Sin cambios.') return
  toast.add({ title: result.message, color: result.ok ? 'success' : 'error', icon: result.ok ? 'i-lucide-circle-check' : 'i-lucide-circle-alert' })
}

const state = computed(() => stateOf(props.entry))
const item = computed(() => props.entry.item)
const effective = computed(() => effectiveItem(props.entry))
const busy = computed(() => props.ev.busy.value[props.entry.id] !== undefined)
const documents = computed(() => props.ev.documents.value)
const lookup = (document: string, page: number): string | undefined => props.ev.pageText(document, page)

const editing = ref(false)
const draft = shallowRef<EvalRecord | null>(null)
const comment = ref(props.entry.review?.comment ?? '')
const commentChanged = computed(() => (comment.value.trim() || null) !== (props.entry.review?.comment ?? null))

/** Registro cuyas páginas se muestran: el borrador mientras se corrige. */
const shown = computed(() => (editing.value && draft.value ? draft.value : effective.value))
const terms = computed(() => highlightTerms(shown.value))
const groups = computed(() => pageGroups(shown.value.gold, documents.value))
const literal = computed(() => literalCheck(effective.value.reference_answer, effective.value.gold, lookup))
const verdict = computed(() => chatVerdict(props.entry.chat, effective.value))

/** Páginas citadas por el chat que no están entre las mostradas (oro ±1). */
const extraPages = computed(() => {
  const seen = new Set(groups.value.flatMap(g => g.slots.map(s => `${g.document}:${s.page}`)))
  const out: { document: string; page: number }[] = []
  for (const citation of props.entry.chat?.citations ?? []) {
    if (citation.document === null || citation.page_start === null || !documents.value[citation.document]) continue
    const end = Math.min(citation.page_end ?? citation.page_start, citation.page_start + 10)
    for (let page = citation.page_start; page <= end; page += 1) {
      const key = `${citation.document}:${page}`
      if (!seen.has(key)) {
        seen.add(key)
        out.push({ document: citation.document, page })
      }
    }
  }
  return out
})

const titleOf = (key: string): string => documents.value[key]?.title ?? key

/** `set` (atajos): fija la decisión sin alternar; si no, el botón alterna. */
async function decide(decision: Decision, set = false): Promise<void> {
  if (busy.value) return
  if (decision === 'fix') {
    editing.value = set ? true : !editing.value
    return
  }
  editing.value = false
  const action = set ? props.ev.setDecision : props.ev.toggle
  notify(await action(props.entry.id, decision, comment.value))
}

async function saveFix(record: EvalRecord): Promise<void> {
  const result = await props.ev.save(props.entry.id, 'fix', record, comment.value)
  notify(result)
  if (result.ok) editing.value = false
}

async function clearDecision(): Promise<void> {
  editing.value = false
  notify(await props.ev.clear(props.entry.id))
}

async function saveComment(): Promise<void> {
  notify(await props.ev.saveComment(props.entry.id, comment.value))
}

defineExpose({ decide, editing })

const ICONS: Readonly<Record<Decision, string>> = { correct: 'i-lucide-check', fix: 'i-lucide-pencil', discard: 'i-lucide-x' }
</script>

<template>
  <article
    class="space-y-5"
    :aria-labelledby="`q-${entry.id}`"
  >
    <div class="flex flex-wrap items-center gap-1.5">
      <UBadge
        color="neutral"
        variant="outline"
        :label="entry.id"
      />
      <UBadge
        color="neutral"
        variant="soft"
        :label="categoryLabel(item.category)"
      />
      <UBadge
        color="neutral"
        variant="soft"
        :label="`split ${effective.split}`"
      />
      <UBadge
        color="neutral"
        variant="soft"
        :label="`espera: ${effective.expected_behavior === 'abstain' ? 'abstenerse' : 'responder'}${effective.expected_reason ? ` (${effective.expected_reason})` : ''}`"
      />
      <UBadge
        v-for="flag in effective.flags ?? []"
        :key="flag"
        color="warning"
        variant="soft"
        :label="flag"
      />
      <UBadge
        :color="state === 'correct' ? 'success' : state === 'fix' ? 'info' : state === 'discard' ? 'error' : 'neutral'"
        variant="subtle"
        :label="DECISION_LABELS[state]"
        class="ms-auto"
      />
    </div>

    <div
      v-if="item.history?.length"
      class="space-y-1 rounded-md bg-elevated/50 p-3 text-sm"
    >
      <p
        v-for="(turn, index) in item.history"
        :key="index"
      >
        <span class="font-medium">{{ turn.role === 'user' ? 'Estudiante' : 'Asistente' }}:</span> {{ turn.content }}
      </p>
    </div>
    <h2
      :id="`q-${entry.id}`"
      class="text-base font-semibold text-highlighted sm:text-lg"
    >
      {{ effective.question }}
    </h2>
    <p
      v-if="state === 'fix' && effective.question !== item.question"
      class="text-xs text-muted"
    >
      Original: {{ item.question }}
    </p>

    <section
      aria-labelledby="h-decision"
      class="space-y-2"
    >
      <h3
        id="h-decision"
        class="text-sm font-semibold text-highlighted"
      >
        Decisión
      </h3>
      <div
        class="flex flex-wrap gap-2"
        role="group"
        aria-label="Decisión"
      >
        <UButton
          v-for="(decision, index) in DECISIONS"
          :key="decision"
          :icon="ICONS[decision]"
          :color="state === decision ? (decision === 'discard' ? 'error' : decision === 'fix' ? 'info' : 'success') : 'neutral'"
          :variant="state === decision ? 'solid' : 'outline'"
          :aria-pressed="state === decision"
          :disabled="busy"
          class="min-h-11 sm:min-h-0"
          @click="decide(decision)"
        >
          {{ DECISION_LABELS[decision] }}
          <UKbd
            :value="String(index + 1)"
            class="hidden sm:inline-flex"
          />
        </UButton>
        <UButton
          v-if="entry.review"
          color="neutral"
          variant="ghost"
          icon="i-lucide-rotate-ccw"
          label="Quitar decisión"
          class="min-h-11 sm:min-h-0"
          :disabled="busy"
          @click="clearDecision"
        />
      </div>
      <p
        v-if="entry.review"
        class="text-xs text-muted"
      >
        Revisado {{ formatTimestamp(entry.review.reviewed_at) }}
      </p>
    </section>

    <EvalFixForm
      v-if="editing"
      :original="item"
      :initial="entry.review?.edited_item ?? item"
      :documents="documents"
      :lookup="lookup"
      :busy="busy"
      @save="saveFix"
      @cancel="editing = false"
      @draft="draft = $event"
    />

    <div class="space-y-1">
      <label
        :for="`comment-${entry.id}`"
        class="text-sm font-medium"
      >Comentario (no se exporta)</label>
      <UTextarea
        :id="`comment-${entry.id}`"
        v-model="comment"
        :rows="2"
        autoresize
        :maxlength="COMMENT_MAX"
        class="w-full"
      />
      <div class="flex flex-wrap items-center gap-2 text-xs text-muted">
        <span>Se guarda con la decisión.</span>
        <UButton
          v-if="entry.review && commentChanged"
          size="xs"
          color="neutral"
          variant="outline"
          label="Guardar comentario"
          :loading="busy"
          @click="saveComment"
        />
      </div>
    </div>

    <section
      aria-labelledby="h-ref"
      class="space-y-2"
    >
      <h3
        id="h-ref"
        class="text-sm font-semibold text-highlighted"
      >
        Respuesta de referencia
      </h3>
      <template v-if="effective.reference_answer">
        <blockquote class="rounded-md border-s-2 border-primary bg-elevated/50 px-3 py-2 text-sm">
          {{ effective.reference_answer }}
        </blockquote>
        <EvalLiteralCheck
          :check="literal"
          :documents="documents"
        />
      </template>
      <p
        v-else
        class="text-sm text-muted"
      >
        Sin respuesta de referencia: se resaltan las palabras de las notas de oro.
      </p>
      <h3 class="pt-1 text-sm font-semibold text-highlighted">
        Notas
      </h3>
      <p class="text-sm whitespace-pre-wrap">
        {{ effective.notes || '—' }}
      </p>
    </section>

    <section
      aria-labelledby="h-chat"
      class="space-y-2"
    >
      <h3
        id="h-chat"
        class="text-sm font-semibold text-highlighted"
      >
        Respuesta actual del chat
      </h3>
      <p
        class="flex items-start gap-1.5 text-sm"
        :class="verdict.ok ? 'text-success' : 'text-error'"
      >
        <UIcon
          :name="verdict.ok ? 'i-lucide-circle-check' : 'i-lucide-circle-alert'"
          class="mt-0.5 size-4 shrink-0"
          aria-hidden="true"
        />
        {{ verdict.message }}
      </p>
      <template v-if="entry.chat">
        <p class="text-xs text-muted">
          Estado: {{ entry.chat.status ?? '—' }}<template v-if="entry.chat.reason">
            · motivo: {{ entry.chat.reason }}
          </template> · capturada {{ formatTimestamp(entry.chat.captured_at) }}
        </p>
        <p
          v-if="entry.chat.answer || entry.chat.referral"
          class="rounded-md bg-elevated/50 px-3 py-2 text-sm whitespace-pre-wrap"
        >
          {{ entry.chat.answer ?? entry.chat.referral }}
        </p>
        <ul class="space-y-2">
          <li
            v-for="(citation, index) in entry.chat.citations"
            :key="index"
            class="rounded-md p-3 text-sm ring ring-default"
          >
            <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span class="font-medium">{{ citation.document_title ?? '—' }}</span>
              <span class="text-xs text-muted">
                pp. {{ citation.page_start ?? '?' }}<template v-if="citation.page_end && citation.page_end !== citation.page_start">–{{ citation.page_end }}</template>
                <template v-if="citation.section"> · {{ citation.section }}</template>
              </span>
              <UBadge
                size="sm"
                variant="subtle"
                :color="citationHitsGold(citation, effective.gold) ? 'success' : citation.document ? 'warning' : 'neutral'"
                :label="citationHitsGold(citation, effective.gold) ? 'En oro' : citation.document ? 'Fuera del oro' : 'Documento sin mapear'"
                class="ms-auto"
              />
            </div>
            <q
              v-if="citation.quote"
              class="mt-1 block text-xs text-muted italic"
            >{{ citation.quote }}</q>
          </li>
        </ul>
      </template>
    </section>

    <section
      aria-labelledby="h-gold"
      class="space-y-3"
    >
      <h3
        id="h-gold"
        class="text-sm font-semibold text-highlighted"
      >
        Evidencia de oro<template v-if="editing">
          (borrador)
        </template>
      </h3>
      <p
        v-if="shown.gold.length === 0"
        class="text-sm text-muted"
      >
        Sin oro (ítem de abstención).
      </p>
      <ul
        v-else
        class="space-y-1 text-sm"
      >
        <li
          v-for="(gold, index) in shown.gold"
          :key="index"
        >
          <span class="font-medium">{{ titleOf(gold.document) }}</span>
          <span class="text-muted"> · pp. {{ gold.pages.join(', ') || '—' }}<template v-if="gold.section"> · {{ gold.section }}</template></span>
          <span
            v-if="gold.note"
            class="block text-xs text-muted"
          >{{ gold.note }}</span>
        </li>
      </ul>
      <p class="text-xs text-muted">
        Resaltado: palabras y cifras de la {{ shown.reference_answer ? 'respuesta de referencia' : 'nota de oro' }};
        subrayado en verde: coincidencia literal de la referencia.
      </p>
      <div
        v-for="group in groups"
        :key="group.document"
        class="space-y-2"
      >
        <h4 class="text-xs font-semibold text-highlighted">
          {{ titleOf(group.document) }}
        </h4>
        <EvalPageText
          v-for="slot in group.slots"
          :key="`${group.document}:${slot.page}`"
          :page="slot.page"
          :gold="slot.gold"
          :label="slot.gold ? 'oro' : 'vecina'"
          :state="ev.pageState(group.document, slot.page)"
          :terms="terms"
          :reference="shown.reference_answer ?? null"
          @load="ev.loadPage(group.document, slot.page)"
        />
      </div>
      <div
        v-if="extraPages.length"
        class="space-y-2"
      >
        <h4 class="text-xs font-semibold text-highlighted">
          Páginas citadas por el chat fuera del oro
        </h4>
        <EvalPageText
          v-for="extra in extraPages"
          :key="`x:${extra.document}:${extra.page}`"
          :page="extra.page"
          :gold="false"
          :label="titleOf(extra.document)"
          :state="ev.pageState(extra.document, extra.page)"
          :terms="terms"
          :reference="shown.reference_answer ?? null"
          @load="ev.loadPage(extra.document, extra.page)"
        />
      </div>
    </section>
  </article>
</template>
