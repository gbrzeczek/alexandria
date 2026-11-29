<script setup lang="ts">
import { TooltipProvider } from 'reka-ui'
import { onMounted, ref } from 'vue'
import { RouterView } from 'vue-router'
import AppSidebar from '@/components/AppSidebar.vue'
import { useLibrariesStore } from '@/stores/libraries'

const libraries = useLibrariesStore()
const error = ref<string | null>(null)

onMounted(async () => {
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
      <AppSidebar class="shrink-0 max-md:hidden" />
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
</style>
