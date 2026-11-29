import { defineStore } from 'pinia'
import { ref } from 'vue'

/** Transient UI state shared across views (narrow-width navigation drawer). */
export const useUiStore = defineStore('ui', () => {
  const navOpen = ref(false)
  return { navOpen }
})
