import { defineStore } from 'pinia'
import { ref } from 'vue'
import { kindleApi, type KindleTarget, type KindleTargetInput } from '@/api'
import { useLibrariesStore } from './libraries'

/** Kindle targets (shared by every library). */
export const useKindleStore = defineStore('kindle', () => {
  const targets = ref<KindleTarget[]>([])
  const loaded = ref(false)
  let inflight: Promise<KindleTarget[]> | null = null

  function load(force = false): Promise<KindleTarget[]> {
    if (loaded.value && !force) return Promise.resolve(targets.value)
    inflight ??= kindleApi
      .targets()
      .then((list) => {
        targets.value = list
        loaded.value = true
        return list
      })
      .finally(() => (inflight = null))
    return inflight
  }

  function byId(id: number | null | undefined) {
    return targets.value.find((t) => t.id === id) ?? null
  }

  async function create(input: KindleTargetInput) {
    const target = await kindleApi.createTarget(input)
    // The first Kindle becomes the default of every library without one.
    if (!targets.value.length) await useLibrariesStore().refresh()
    await load(true)
    return target
  }

  async function update(id: number, input: Partial<KindleTargetInput>) {
    const target = await kindleApi.updateTarget(id, input)
    targets.value = targets.value.map((t) => (t.id === id ? target : t))
    return target
  }

  async function remove(id: number) {
    await kindleApi.removeTarget(id)
    targets.value = targets.value.filter((t) => t.id !== id)
    await useLibrariesStore().refresh()
  }

  return { targets, loaded, load, byId, create, update, remove }
})
