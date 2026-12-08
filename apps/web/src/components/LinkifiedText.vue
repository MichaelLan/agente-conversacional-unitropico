<script setup lang="ts">
import { computed } from 'vue'
import { linkify } from '../lib/format'

const props = defineProps<{ text: string }>()

/** Trozos de texto y enlaces (URL, correo, teléfono); se interpolan escapados, nunca como HTML. */
const segments = computed(() => linkify(props.text))
</script>

<template>
  <template
    v-for="(segment, index) in segments"
    :key="index"
  >
    <a
      v-if="segment.type === 'link'"
      :href="segment.href"
      :target="segment.kind === 'url' ? '_blank' : undefined"
      :rel="segment.kind === 'url' ? 'noopener noreferrer' : undefined"
      class="break-all text-primary underline underline-offset-2 hover:text-highlighted focus-visible:outline-2 focus-visible:outline-primary"
    >{{ segment.value }}</a>
    <span
      v-else
      v-text="segment.value"
    />
  </template>
</template>
