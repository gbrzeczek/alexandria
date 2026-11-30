import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { librariesApi, type Library } from '@/api'

export const useLibrariesStore = defineStore('libraries', () => {
  const items = ref<Library[]>([])
  const loaded = ref(false)
  const activeSlug = ref<string | null>(null)

  const active = computed(() => items.value.find((l) => l.slug === activeSlug.value) ?? null)

  async function load() {
    items.value = await librariesApi.list()
    loaded.value = true
  }

  function bySlug(slug: string) {
    return items.value.find((l) => l.slug === slug) ?? null
  }

  function byId(id: number) {
    return items.value.find((l) => l.id === id) ?? null
  }

  async function create(name: string) {
    const lib = await librariesApi.create(name)
    items.value = [...items.value, lib]
    return lib
  }

  async function rename(id: number, name: string) {
    const lib = await librariesApi.update(id, { name })
    items.value = items.value.map((l) => (l.id === id ? lib : l))
    return lib
  }

  async function setDefaultKindle(id: number, targetId: number | null) {
    const lib = await librariesApi.update(id, { default_kindle_target_id: targetId })
    items.value = items.value.map((l) => (l.id === id ? lib : l))
    return lib
  }

  /** Reload after a change made elsewhere (e.g. the first Kindle became every default). */
  async function refresh() {
    items.value = await librariesApi.list()
  }

  async function remove(id: number) {
    await librariesApi.remove(id)
    items.value = items.value.filter((l) => l.id !== id)
  }

  function adjustCount(id: number, delta: number) {
    items.value = items.value.map((l) =>
      l.id === id ? { ...l, book_count: Math.max(0, l.book_count + delta) } : l,
    )
  }

  function adjustTrashCount(id: number, delta: number) {
    items.value = items.value.map((l) =>
      l.id === id ? { ...l, trash_count: Math.max(0, l.trash_count + delta) } : l,
    )
  }

  return {
    items,
    loaded,
    activeSlug,
    active,
    load,
    refresh,
    bySlug,
    byId,
    create,
    rename,
    setDefaultKindle,
    remove,
    adjustCount,
    adjustTrashCount,
  }
})
