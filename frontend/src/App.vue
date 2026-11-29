<script setup lang="ts">
import { TooltipProvider } from 'reka-ui'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterView, useRoute } from 'vue-router'
import AppSidebar from '@/components/AppSidebar.vue'
import { useJobsStore } from '@/stores/jobs'
import { useLibrariesStore } from '@/stores/libraries'
import { useUiStore } from '@/stores/ui'

const libraries = useLibrariesStore()
const jobs = useJobsStore()
const ui = useUiStore()
const route = useRoute()
const error = ref<string | null>(null)

// Narrow widths: the sidebar is a drawer; close it on navigation and Esc.
watch(() => route.fullPath, () => (ui.navOpen = false))
function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape' && ui.navOpen) ui.navOpen = false
}
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))

onMounted(async () => {
  jobs.start() // background conversions: sidebar count and live book statuses
  try {
    await libraries.load()
  } catch (e) {
    error.value = (e as Error).message
  }
})
</script>

<template>
  <TooltipProvider :delay-duration="300" :skip-delay-duration="200">
    <div class="app-shell flex min-h-screen">
      <AppSidebar v-if="!route.meta.fullscreen" class="shrink-0" :class="{ 'is-open': ui.navOpen }" />
      <div
        class="nav-scrim fixed inset-0 z-40 bg-ink/25 md:hidden"
        :class="{ 'is-open': ui.navOpen }"
        aria-hidden="true"
        @click="ui.navOpen = false"
      />
      <main class="content min-w-0 flex-1">
        <p v-if="error" class="px-14 pt-10 text-[14px] text-danger">
          Could not reach the Alexandria server: {{ error }}
        </p>
        <RouterView v-else-if="libraries.loaded" v-slot="{ Component }">
          <KeepAlive include="LibraryView">
            <component :is="Component" />
          </KeepAlive>
        </RouterView>
      </main>
    </div>
  </TooltipProvider>
</template>

<style>
:root {
  --sidebar-w: 232px;
}
@media (max-width: 767px) {
  :root {
    --sidebar-w: 0px;
  }
}
.content {
  view-transition-name: content;
}
.nav-scrim {
  opacity: 0;
  pointer-events: none;
  transition: opacity 160ms var(--ease-calm);
}
.nav-scrim.is-open {
  opacity: 1;
  pointer-events: auto;
  transition-duration: 220ms;
}
</style>
