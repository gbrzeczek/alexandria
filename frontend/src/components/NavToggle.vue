<script setup lang="ts">
// Opens the sidebar as a drawer below the md breakpoint (phones, or a zoomed-in desktop).
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()
</script>

<template>
  <button
    type="button"
    class="icon-btn -ml-2 shrink-0 md:hidden"
    aria-label="Open navigation"
    :aria-expanded="ui.navOpen"
    @click="ui.navOpen = true"
  >
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" aria-hidden="true">
      <path d="M4 7h16M4 12h16M4 17h10" />
    </svg>
  </button>
</template>
