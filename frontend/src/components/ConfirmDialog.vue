<script setup lang="ts">
import { ref } from 'vue'
import BaseDialog from './BaseDialog.vue'

const props = withDefaults(
  defineProps<{
    title: string
    message: string
    confirmLabel: string
    danger?: boolean
    action: () => Promise<unknown>
  }>(),
  { danger: false },
)
const open = defineModel<boolean>('open', { required: true })
const busy = ref(false)
const error = ref<string | null>(null)

async function confirm() {
  busy.value = true
  error.value = null
  try {
    await props.action()
    open.value = false
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <BaseDialog v-model:open="open" :title="title" :width="420">
    <p class="text-[14px] leading-relaxed text-ink-muted">{{ message }}</p>
    <p v-if="error" class="text-[13px] text-danger">{{ error }}</p>
    <template #footer>
      <button type="button" class="link px-2 text-[15px]" @click="open = false">Cancel</button>
      <button
        type="button"
        class="btn"
        :class="danger ? 'btn-danger' : 'btn-primary'"
        :disabled="busy"
        @click="confirm"
      >
        {{ confirmLabel }}
      </button>
    </template>
  </BaseDialog>
</template>
