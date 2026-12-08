<script setup lang="ts">
defineProps<{ label: string; value: string; hint?: string | undefined }>()
</script>

<template>
  <div class="min-w-0 rounded-lg bg-default p-3 ring ring-default sm:p-4">
    <dt class="truncate text-xs text-muted">
      {{ label }}
    </dt>
    <dd class="mt-1 text-xl font-semibold tabular-nums text-highlighted sm:text-2xl">
      {{ value }}
    </dd>
    <dd
      v-if="hint"
      class="mt-0.5 truncate text-xs text-muted"
    >
      {{ hint }}
    </dd>
  </div>
</template>
