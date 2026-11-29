import { defineStore } from 'pinia'
import { ref, watch } from 'vue'
import type { SortField, SortOrder } from '@/api'
import { readPref, writePref } from '@/lib/storage'

export interface ViewPrefs {
  sort: SortField
  order: SortOrder
  grouped: boolean
}

const DEFAULT_ORDER: Record<SortField, SortOrder> = {
  created_at: 'desc',
  title: 'asc',
  author: 'asc',
  published_year: 'desc',
  last_sent: 'desc',
}

export const usePrefsStore = defineStore('prefs', () => {
  const view = ref<ViewPrefs>(readPref('view', { sort: 'created_at', order: 'desc', grouped: true }))
  watch(view, (v) => writePref('view', v), { deep: true })

  function setSort(sort: SortField) {
    view.value = { ...view.value, sort, order: DEFAULT_ORDER[sort] }
  }

  return { view, setSort }
})
