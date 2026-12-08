<script setup lang="ts">
import UDashboardPanel from '@nuxt/ui/components/DashboardPanel.vue'
import UDashboardNavbar from '@nuxt/ui/components/DashboardNavbar.vue'

/** Marco común de las vistas del panel: mismo lenguaje visual que «Documentos». */
defineProps<{ id: string; title: string; announcement?: string | undefined }>()
</script>

<template>
  <UDashboardPanel
    :id="id"
    :ui="{
      root: 'bg-default lg:my-2 lg:me-2 lg:min-h-0 lg:rounded-xl lg:ring lg:ring-default',
      body: 'p-0 sm:p-0 gap-0 sm:gap-0',
    }"
  >
    <template #header>
      <UDashboardNavbar
        as="header"
        :ui="{ root: 'border-b-0 gap-2', title: 'text-sm font-medium text-highlighted', toggle: '-ms-1.5 size-11 justify-center lg:size-auto' }"
      >
        <template #title>
          <h1>{{ title }}</h1>
        </template>
        <template #right>
          <slot name="actions" />
        </template>
      </UDashboardNavbar>
    </template>

    <template #body>
      <p
        class="sr-only"
        aria-live="polite"
      >
        {{ announcement ?? '' }}
      </p>
      <main
        id="contenido"
        class="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-5 px-3 pb-[max(1rem,env(safe-area-inset-bottom))] pt-1 sm:px-6"
      >
        <slot />
      </main>
    </template>
  </UDashboardPanel>
</template>
