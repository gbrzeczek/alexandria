<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import BaseDialog from './BaseDialog.vue'

const props = defineProps<{
  title: string
  label: string
  initial?: string
  confirmLabel: string
  action: (value: string) => Promise<unknown>
}>()
const open = defineModel<boolean>('open', { required: true })
const value = ref('')
const busy = ref(false)
const error = ref<string | null>(null)
const input = ref<HTMLInputElement | null>(null)

watch(open, async (isOpen) => {
  if (!isOpen) return
  value.value = props.initial ?? ''
  error.value = null
  await nextTick()
  input.value?.select()
})

async function submit() {
  const v = value.value.trim()
  if (!v) return
  busy.value = true
  error.value = null
  try {
    await props.action(v)
    open.value = false
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <BaseDialog v-model:open="open" :title="title" :width="400">
    <form class="flex flex-col gap-2" @submit.prevent="submit">
      <label for="prompt-input" class="label-caps">{{ label }}</label>
      <input
        id="prompt-input"
        ref="input"
        v-model="value"
        data-autofocus
        class="field font-display text-[18px]"
        autocomplete="off"
        maxlength="200"
      />
      <p v-if="error" class="pt-1 text-[13px] text-danger">{{ error }}</p>
    </form>
    <template #footer>
      <button type="button" class="link px-2 text-[15px]" @click="open = false">Cancel</button>
      <button type="button" class="btn btn-primary" :disabled="busy || !value.trim()" @click="submit">
        {{ confirmLabel }}
      </button>
    </template>
  </BaseDialog>
</template>
