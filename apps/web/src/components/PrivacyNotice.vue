<script setup lang="ts">
import { computed } from 'vue'
import UModal from '@nuxt/ui/components/Modal.vue'
import USwitch from '@nuxt/ui/components/Switch.vue'
import { PRIVACY_CONTACT_FALLBACK, PRIVACY_TITLE, privacySections, type PrivacyInfo } from '../data/privacy'

const props = defineProps<{
  privacy: PrivacyInfo
  /** «No guardar mis preguntas» activo. */
  logOff: boolean
}>()

const emit = defineEmits<{ 'update:logOff': [value: boolean] }>()

const open = defineModel<boolean>('open', { default: false })

const sections = computed(() => privacySections(props.privacy))

/** Pantalla completa en móvil (mismo criterio que los modales del panel). */
const MODAL_UI = {
  content: 'max-sm:inset-0 max-sm:top-0 max-sm:left-0 max-sm:translate-x-0 max-sm:translate-y-0 max-sm:h-dvh max-sm:max-h-dvh max-sm:w-full max-sm:max-w-none max-sm:rounded-none max-sm:ring-0 max-sm:shadow-none',
  header: 'pt-[max(1rem,env(safe-area-inset-top))]',
  body: 'overflow-y-auto pb-[max(1rem,env(safe-area-inset-bottom))]',
} as const
</script>

<template>
  <UModal
    v-model:open="open"
    :title="PRIVACY_TITLE"
    description="Aviso de privacidad del asistente (Ley 1581 de 2012 y Decreto 1377 de 2013)."
    :ui="MODAL_UI"
  >
    <template #body>
      <div class="flex flex-col gap-4 text-sm text-default">
        <section
          v-for="section in sections"
          :key="section.id"
          :aria-labelledby="`privacidad-${section.id}`"
        >
          <h3
            :id="`privacidad-${section.id}`"
            class="font-semibold text-highlighted"
          >
            {{ section.title }}
          </h3>
          <p class="mt-1 text-pretty text-muted">
            {{ section.body }}
          </p>
        </section>

        <p
          class="flex flex-col gap-1 text-muted"
        >
          <span>
            Contacto:
            <a
              v-if="privacy.contact_email"
              :href="`mailto:${privacy.contact_email}`"
              class="text-primary underline underline-offset-2"
            >{{ privacy.contact_email }}</a>
            <template v-else>{{ PRIVACY_CONTACT_FALLBACK }}</template>
          </span>
          <a
            v-if="privacy.policy_url"
            :href="privacy.policy_url"
            target="_blank"
            rel="noopener noreferrer"
            class="text-primary underline underline-offset-2"
          >Política de Tratamiento de Datos Personales</a>
        </p>

        <USwitch
          :model-value="logOff"
          label="No guardar mis preguntas"
          description="Solo se registran datos técnicos, sin el texto de la pregunta."
          class="rounded-lg p-3 ring ring-default"
          @update:model-value="emit('update:logOff', $event)"
        />
      </div>
    </template>
  </UModal>
</template>
