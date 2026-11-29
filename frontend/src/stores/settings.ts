import { defineStore } from 'pinia'
import { ref } from 'vue'
import { settingsApi, type AppSettings, type SettingsPatch } from '@/api'

export const useSettingsStore = defineStore('settings', () => {
  const data = ref<AppSettings | null>(null)
  let inflight: Promise<AppSettings> | null = null

  function load(force = false): Promise<AppSettings> {
    if (data.value && !force) return Promise.resolve(data.value)
    inflight ??= settingsApi
      .get()
      .then((s) => (data.value = s))
      .finally(() => (inflight = null))
    return inflight
  }

  async function update(patch: SettingsPatch) {
    data.value = await settingsApi.update(patch)
    return data.value
  }

  return { data, load, update }
})
