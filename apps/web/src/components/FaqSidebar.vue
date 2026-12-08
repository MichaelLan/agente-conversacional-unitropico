<script setup lang="ts">
import UDashboardSidebar from '@nuxt/ui/components/DashboardSidebar.vue'
import UDashboardSidebarCollapse from '@nuxt/ui/components/DashboardSidebarCollapse.vue'
import UButton from '@nuxt/ui/components/Button.vue'
import UIcon from '@nuxt/ui/components/Icon.vue'
import USkeleton from '@nuxt/ui/components/Skeleton.vue'
import { cooldownLabel } from '../lib/cooldown'
import { categoryIcon, type FaqCategory } from '../data/faq'
import type { ChatSource } from '../types/chat'

defineProps<{
  /** Pregunta frecuente seleccionada en la conversación actual. */
  active: string | null
  categories: readonly FaqCategory[]
  loading: boolean
  /** Segundos de espera tras un 429 (0 = sin espera). */
  cooldown: number
  /** Origen de la lista («Basadas en las consultas más frecuentes»…); null = sin nota. */
  note: string | null
}>()

const emit = defineEmits<{
  select: [question: string, source: ChatSource]
  reset: []
}>()

const open = defineModel<boolean>('open', { default: false })
const collapsed = defineModel<boolean>('collapsed', { default: false })
</script>

<template>
  <UDashboardSidebar
    id="preguntas-frecuentes"
    v-model:open="open"
    v-model:collapsed="collapsed"
    collapsible
    :default-size="18"
    :min-size="15"
    :max-size="20"
    :collapsed-size="4"
    :ui="{ root: 'border-e-0', body: 'gap-5 pb-4', header: 'gap-2', toggle: '-ms-1.5 size-11 justify-center' }"
  >
    <template #header="{ collapsed: isCollapsed }">
      <UIcon
        name="i-lucide-message-circle"
        class="size-5 shrink-0 text-primary"
        aria-hidden="true"
      />
      <span
        v-if="!isCollapsed"
        class="min-w-0 truncate text-sm font-semibold text-highlighted"
      >Fomento Socioeconómico</span>
      <UDashboardSidebarCollapse
        v-if="!isCollapsed"
        class="ms-auto"
      />
    </template>

    <template #default="{ collapsed: isCollapsed }">
      <UDashboardSidebarCollapse
        v-if="isCollapsed"
        class="self-center"
      />
      <UButton
        v-if="isCollapsed"
        icon="i-lucide-plus"
        aria-label="Nueva conversación"
        color="neutral"
        variant="ghost"
        square
        class="self-center"
        @click="emit('reset')"
      />
      <UButton
        v-else
        icon="i-lucide-plus"
        label="Nueva conversación"
        color="neutral"
        variant="ghost"
        class="-mx-2.5 min-h-11 justify-start lg:min-h-0"
        @click="emit('reset')"
      />

      <nav
        v-if="!isCollapsed"
        aria-labelledby="faq-titulo"
        :aria-busy="loading ? 'true' : undefined"
        class="flex flex-col gap-5"
      >
        <h2
          id="faq-titulo"
          class="-mb-3 text-xs font-medium tracking-wide text-muted uppercase"
        >
          Preguntas frecuentes
        </h2>

        <p
          v-if="cooldown > 0"
          class="rounded-md bg-elevated px-2 py-1.5 text-xs text-muted"
        >
          {{ cooldownLabel(cooldown) }}
        </p>

        <div
          v-if="loading"
          class="flex flex-col gap-3"
          aria-hidden="true"
        >
          <USkeleton
            v-for="index in 6"
            :key="index"
            class="h-4"
            :class="index % 3 === 1 ? 'w-1/2' : 'w-full'"
          />
        </div>

        <p
          v-else-if="categories.length === 0"
          class="text-sm text-muted"
        >
          Aún no hay preguntas frecuentes. Escribe tu pregunta en el cuadro de texto.
        </p>

        <template v-else>
          <section
            v-for="category in categories"
            :key="category.id"
            :aria-labelledby="`faq-${category.id}`"
          >
            <h3
              :id="`faq-${category.id}`"
              class="mb-1 flex items-center gap-1.5 text-xs font-semibold text-highlighted"
            >
              <UIcon
                :name="categoryIcon(category.id)"
                class="size-3.5 shrink-0 text-muted"
                aria-hidden="true"
              />
              {{ category.label }}
            </h3>
            <ul>
              <li
                v-for="question in category.questions"
                :key="question.id"
              >
                <button
                  type="button"
                  :title="question.text"
                  :aria-current="question.text === active ? 'true' : undefined"
                  class="-mx-2 block min-h-11 w-[calc(100%+1rem)] truncate rounded-md px-2 py-3 text-start lg:min-h-0 lg:py-1.5 text-sm text-muted hover:bg-elevated hover:text-highlighted focus-visible:outline-2 focus-visible:outline-primary aria-[current=true]:bg-primary/10 aria-[current=true]:text-primary"
                  @click="emit('select', question.text, 'faq')"
                >
                  {{ question.text }}
                </button>
              </li>
            </ul>
          </section>

          <p
            v-if="note"
            class="flex items-center gap-1.5 text-xs text-muted"
          >
            <UIcon
              name="i-lucide-info"
              class="size-3.5 shrink-0"
              aria-hidden="true"
            />
            {{ note }}
          </p>
        </template>
      </nav>
    </template>
  </UDashboardSidebar>
</template>
