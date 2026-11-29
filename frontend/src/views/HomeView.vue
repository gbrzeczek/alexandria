<script setup lang="ts">
import { ref, watchEffect } from 'vue'
import { useRouter } from 'vue-router'
import { useLibrariesStore } from '@/stores/libraries'

const router = useRouter()
const libraries = useLibrariesStore()
const name = ref('')
const busy = ref(false)
const error = ref<string | null>(null)

watchEffect(() => {
  const first = libraries.items[0]
  if (first) router.replace({ name: 'library', params: { slug: first.slug } })
})

async function create() {
  if (!name.value.trim()) return
  busy.value = true
  try {
    await libraries.create(name.value.trim())
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section v-if="!libraries.items.length" class="mx-auto flex max-w-md flex-col gap-6 px-6 pt-[18vh]">
    <h1 class="font-display text-[44px] leading-none text-ink">Welcome to Alexandria</h1>
    <p class="font-reading text-[16px] leading-relaxed text-ink-muted">
      Start with a library. You can keep several, for example one for home and one for work, each
      with its own folders.
    </p>
    <form class="flex items-end gap-4" @submit.prevent="create">
      <label class="flex flex-1 flex-col gap-1.5">
        <span class="label-caps">Library name</span>
        <input v-model="name" class="field font-display text-[19px]" placeholder="Domowa" autofocus />
      </label>
      <button type="submit" class="btn btn-primary" :disabled="busy || !name.trim()">
        Create library
      </button>
    </form>
    <p v-if="error" class="text-[13px] text-danger">{{ error }}</p>
  </section>
</template>
