<script setup lang="ts">
// Add or edit a Kindle: name, address and which libraries use it by default.
import { computed, ref, watch } from 'vue'
import type { KindleTarget } from '@/api'
import { useKindleStore } from '@/stores/kindle'
import { useLibrariesStore } from '@/stores/libraries'
import BaseDialog from './BaseDialog.vue'
import InfoTip from './InfoTip.vue'

const props = defineProps<{ target: KindleTarget | null }>()
const open = defineModel<boolean>('open', { required: true })

const kindle = useKindleStore()
const libraries = useLibrariesStore()

const name = ref('')
const email = ref('')
const defaults = ref<number[]>([])
const busy = ref(false)
const error = ref<string | null>(null)

watch(open, (isOpen) => {
  if (!isOpen) return
  name.value = props.target?.name ?? ''
  email.value = props.target?.email ?? ''
  // A new Kindle becomes the default wherever there is none yet (the server does the same).
  defaults.value = libraries.items
    .filter((l) => (props.target ? l.default_kindle_target_id === props.target.id : l.default_kindle_target_id === null))
    .map((l) => l.id)
  error.value = null
})

const valid = computed(() => name.value.trim() && /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.value.trim()))

function toggle(id: number, on: boolean) {
  defaults.value = on ? [...defaults.value, id] : defaults.value.filter((x) => x !== id)
}

async function save() {
  busy.value = true
  error.value = null
  try {
    const input = { name: name.value.trim(), email: email.value.trim() }
    const saved = props.target ? await kindle.update(props.target.id, input) : await kindle.create(input)
    // Default per library: set where ticked, cleared where it was this Kindle and is unticked now.
    for (const lib of libraries.items) {
      const want = defaults.value.includes(lib.id)
      const has = lib.default_kindle_target_id === saved.id
      if (want !== has) await libraries.setDefaultKindle(lib.id, want ? saved.id : null)
    }
    await kindle.load(true)
    open.value = false
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <BaseDialog v-model:open="open" :title="target ? 'Edit Kindle' : 'Add Kindle'" :width="440">
    <form id="kindle-form" class="flex flex-col gap-5" @submit.prevent="save">
      <label class="flex flex-col gap-1">
        <span class="label-caps">Name</span>
        <input v-model="name" class="field text-[15px]" placeholder="Kindle Paperwhite" maxlength="200" data-autofocus required />
      </label>
      <label class="flex flex-col gap-1">
        <span class="label-caps flex items-center">
          Send-to-Kindle address
          <InfoTip
            label="Where to find the address"
            text="On Amazon: Manage Your Content and Devices › Preferences › Personal Document Settings. It ends in @kindle.com."
          />
        </span>
        <input
          v-model="email"
          type="email"
          class="field text-[15px]"
          placeholder="name@kindle.com"
          maxlength="320"
          autocomplete="off"
          spellcheck="false"
          required
        />
      </label>
      <fieldset v-if="libraries.items.length" class="flex flex-col">
        <legend class="label-caps mb-1">Default for</legend>
        <div v-for="lib in libraries.items" :key="lib.id" class="flex min-h-10 items-center gap-3">
          <input
            :id="`default-${lib.id}`"
            type="checkbox"
            class="h-[18px] w-[18px] accent-accent"
            :checked="defaults.includes(lib.id)"
            @change="toggle(lib.id, ($event.target as HTMLInputElement).checked)"
          />
          <label :for="`default-${lib.id}`" class="flex-1 cursor-pointer text-[14px]">{{ lib.name }}</label>
        </div>
      </fieldset>
      <p v-if="error" class="text-[13px] text-danger" role="alert">{{ error }}</p>
    </form>
    <template #footer>
      <button type="button" class="link px-2 text-[15px]" @click="open = false">Cancel</button>
      <button type="submit" form="kindle-form" class="btn btn-primary min-w-24" :disabled="busy || !valid">
        {{ target ? 'Save' : 'Add Kindle' }}
      </button>
    </template>
  </BaseDialog>
</template>
