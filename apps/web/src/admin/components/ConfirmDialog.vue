<script setup lang="ts">
import UModal from '@nuxt/ui/components/Modal.vue'
import UButton from '@nuxt/ui/components/Button.vue'

/** Confirmación genérica para acciones irreversibles (eliminar, fusionar). */
defineProps<{ title: string; description?: string | undefined; confirmLabel: string; busy?: boolean; danger?: boolean; confirmDisabled?: boolean }>()
const open = defineModel<boolean>('open', { required: true })
const emit = defineEmits<{ confirm: [] }>()
</script>

<template>
  <UModal
    v-model:open="open"
    :title="title"
    v-bind="description ? { description } : {}"
  >
    <template #body>
      <slot />
    </template>
    <template #footer>
      <div class="flex w-full flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <UButton
          color="neutral"
          variant="outline"
          label="Cancelar"
          class="min-h-11 justify-center sm:min-h-0"
          @click="open = false"
        />
        <UButton
          :color="danger ? 'error' : 'neutral'"
          class="min-h-11 justify-center sm:min-h-0"
          :label="confirmLabel"
          :loading="busy"
          :disabled="busy || confirmDisabled"
          @click="emit('confirm')"
        />
      </div>
    </template>
  </UModal>
</template>
