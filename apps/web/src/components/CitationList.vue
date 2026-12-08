<script setup lang="ts">
import { computed } from 'vue'
import UCollapsible from '@nuxt/ui/components/Collapsible.vue'
import UIcon from '@nuxt/ui/components/Icon.vue'
import type { Citation } from '../types/chat'
import { formatPages, groupCitations } from '../lib/format'

const props = defineProps<{ citations: readonly Citation[] }>()

/** Una entrada por PDF (versión de documento), con páginas fusionadas y citas limpias. */
const groups = computed(() => groupCitations(props.citations))
</script>

<template>
  <section
    aria-label="Fuentes"
    class="mt-3 text-xs text-muted"
  >
    <ol class="lg:space-y-1">
      <li
        v-for="group in groups"
        :key="group.key"
        class="flex flex-wrap items-start gap-x-2"
      >
        <UCollapsible class="min-w-0 flex-1">
          <template #default="{ open }">
            <button
              type="button"
              class="group flex min-h-11 max-w-full items-center gap-1.5 rounded-sm py-1.5 text-start lg:min-h-0 lg:items-start lg:py-0.5 hover:text-highlighted focus-visible:outline-2 focus-visible:outline-primary"
            >
              <UIcon
                name="i-lucide-chevron-right"
                class="size-3.5 shrink-0 transition-transform lg:mt-px"
                :class="{ 'rotate-90': open }"
                aria-hidden="true"
              />
              <span class="min-w-0 wrap-break-word">
                <span class="font-medium">{{ group.title }}</span>
                <span v-if="group.versionLabel"> · Versión {{ group.versionLabel }}</span>
                <span> · {{ group.pages }}</span>
              </span>
            </button>
          </template>
          <template #content>
            <ul class="my-1.5 ms-5 space-y-2">
              <li
                v-for="excerpt in group.excerpts"
                :key="excerpt.key"
              >
                <p class="text-muted">
                  {{ excerpt.section ? `${excerpt.section} · ${excerpt.pages}` : excerpt.pages }}
                  <a
                    v-if="excerpt.href"
                    :href="excerpt.href"
                    target="_blank"
                    rel="noopener"
                    class="ms-1 text-primary underline underline-offset-2 hover:text-highlighted focus-visible:outline-2 focus-visible:outline-primary"
                    :aria-label="`Abrir ${group.title} en ${excerpt.pages} (PDF, nueva pestaña)`"
                  >Ver en el PDF</a>
                </p>
                <blockquote class="mt-0.5 border-s border-accented ps-3 whitespace-pre-line wrap-break-word text-toned">
                  {{ excerpt.quote }}
                </blockquote>
              </li>
            </ul>
          </template>
        </UCollapsible>
        <a
          v-if="group.href"
          :href="group.href"
          target="_blank"
          rel="noopener"
          class="inline-flex min-h-11 shrink-0 items-center gap-1 rounded-sm py-1.5 text-primary hover:text-highlighted focus-visible:outline-2 focus-visible:outline-primary lg:min-h-0 lg:py-0.5"
          :aria-label="`Abrir PDF de ${group.title} en ${formatPages(group.firstPage, group.firstPage)} (nueva pestaña)`"
        >
          <UIcon
            name="i-lucide-file-text"
            class="size-3.5"
            aria-hidden="true"
          />
          Abrir PDF ({{ formatPages(group.firstPage, group.firstPage) }})
        </a>
      </li>
    </ol>
  </section>
</template>
