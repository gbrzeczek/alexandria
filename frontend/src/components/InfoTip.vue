<script setup lang="ts">
// Small ⓘ button holding helper text (SPEC §3.9: explanations live in tooltips, not inline).
import AppIcon from './AppIcon.vue'
import HintTip from './HintTip.vue'

defineProps<{ text: string; label?: string }>()
</script>

<template>
  <HintTip :text="text" side="top">
    <button
      type="button"
      class="-my-2 inline-flex h-8 w-8 cursor-help items-center justify-center align-middle text-ink-faint transition-colors duration-[120ms] hover:text-accent focus-visible:text-accent"
      :aria-label="label ?? 'More information'"
    >
      <AppIcon name="info" :size="15" />
    </button>
  </HintTip>
</template>
