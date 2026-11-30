<script setup lang="ts">
// Add an OPDS catalogue to Discover (SPEC §3.10). The server queues its first sync, which finds
// out whether the address really is a catalogue; the result shows in Settings › Discover.
import { ref, watch } from 'vue'
import { discoverApi, type DiscoverSource } from '@/api'
import BaseDialog from './BaseDialog.vue'
import InfoTip from './InfoTip.vue'

const open = defineModel<boolean>('open', { required: true })
const emit = defineEmits<{ added: [source: DiscoverSource] }>()

const url = ref('')
const label = ref('')
const busy = ref(false)
const error = ref<string | null>(null)

watch(open, (isOpen) => {
  if (!isOpen) return
  url.value = ''
  label.value = ''
  error.value = null
})

async function submit() {
  if (!url.value.trim()) return
  busy.value = true
  error.value = null
  try {
    const source = await discoverApi.addSource({ url: url.value.trim(), label: label.value.trim() || null })
    emit('added', source)
    open.value = false
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <BaseDialog v-model:open="open" title="Add OPDS catalogue" :width="460">
    <form class="flex flex-col gap-2" @submit.prevent="submit">
      <label for="opds-url" class="label-caps flex items-center">
        Address
        <InfoTip
          label="About OPDS addresses"
          text="The catalogue's OPDS feed, e.g. https://example.org/opds. A start page is fine: the book list is found from it. Only free downloads are listed; catalogues that need a login are not supported yet."
        />
      </label>
      <input
        id="opds-url"
        v-model="url"
        data-autofocus
        type="url"
        inputmode="url"
        class="field text-[15px]"
        placeholder="https://…"
        autocomplete="off"
        maxlength="1000"
      />
      <label for="opds-label" class="label-caps mt-3">Name <span class="normal-case tracking-normal">(optional)</span></label>
      <input id="opds-label" v-model="label" class="field font-display text-[18px]" autocomplete="off" maxlength="200" />
      <p v-if="error" class="pt-1 text-[13px] text-danger" role="alert">{{ error }}</p>
    </form>
    <template #footer>
      <button type="button" class="link px-2 text-[15px]" @click="open = false">Cancel</button>
      <button type="button" class="btn btn-primary" :disabled="busy || !url.trim()" @click="submit">
        Add catalogue
      </button>
    </template>
  </BaseDialog>
</template>
