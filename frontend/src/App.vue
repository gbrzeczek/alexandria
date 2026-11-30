<script setup lang="ts">
import { TooltipProvider } from 'reka-ui'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'
import { setUnauthorizedHandler } from '@/api'
import AppSidebar from '@/components/AppSidebar.vue'
import { useAuthStore } from '@/stores/auth'
import { useJobsStore } from '@/stores/jobs'
import { useLibrariesStore } from '@/stores/libraries'
import { useOfflineStore } from '@/stores/offline'
import { useUiStore } from '@/stores/ui'

const auth = useAuthStore()
const libraries = useLibrariesStore()
const jobs = useJobsStore()
const ui = useUiStore()
const offline = useOfflineStore()
offline.init()
// Back online: book counts and new libraries may have changed meanwhile.
watch(
  () => offline.online,
  (online) => {
    if (online && auth.canAccessApp && libraries.loaded) libraries.refresh().catch(() => {})
  },
)
const route = useRoute()
const router = useRouter()
const error = ref<string | null>(null)

// Narrow widths: the sidebar is a drawer; close it on navigation and Esc.
watch(() => route.fullPath, () => (ui.navOpen = false))
function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape' && ui.navOpen) ui.navOpen = false
}
onMounted(() => {
  window.addEventListener('keydown', onKey)
  setUnauthorizedHandler(() => {
    auth.markUnauthenticated()
    jobs.stop()
    if (route.name !== 'login' && route.name !== 'setup') {
      router.replace({ name: 'login', query: route.fullPath !== '/' ? { redirect: route.fullPath } : undefined })
    }
  })
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey)
  setUnauthorizedHandler(null)
})

watch(
  () => auth.canAccessApp,
  async (ready) => {
    if (!ready) {
      jobs.stop()
      return
    }
    jobs.start() // background conversions: sidebar count and live book statuses
    try {
      await libraries.load()
      error.value = null
    } catch (e) {
      error.value = (e as Error).message
    }
  },
  { immediate: true },
)
</script>

<template>
  <TooltipProvider :delay-duration="300" :skip-delay-duration="200">
    <div class="app-shell flex min-h-dvh">
      <AppSidebar v-if="!route.meta.fullscreen" class="shrink-0" :class="{ 'is-open': ui.navOpen }" />
      <div
        class="nav-scrim fixed inset-0 z-40 bg-ink/25 md:hidden"
        :class="{ 'is-open': ui.navOpen }"
        aria-hidden="true"
        @click="ui.navOpen = false"
      />
      <main class="content min-w-0 flex-1" :class="{ 'is-fullscreen': route.meta.fullscreen }">
        <p v-if="auth.error || error" class="px-14 pt-10 text-[14px] text-danger">
          Could not reach the Alexandria server: {{ auth.error ?? error }}
        </p>
        <RouterView v-else-if="route.meta.public || libraries.loaded" v-slot="{ Component }">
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
/* Keep content clear of the notch (landscape) and the home indicator. The sidebar pads its own
   edge; full-screen views (the reader) handle the insets themselves. */
.content:not(.is-fullscreen) {
  padding-right: var(--safe-right);
  padding-bottom: var(--safe-bottom);
}
@media (max-width: 767px) {
  .content:not(.is-fullscreen) {
    padding-left: var(--safe-left);
  }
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
