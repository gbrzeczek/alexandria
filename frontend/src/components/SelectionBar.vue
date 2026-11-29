<script setup lang="ts">
import AppIcon from './AppIcon.vue'
import HintTip from './HintTip.vue'

defineProps<{ count: number; allFavorite: boolean; canCopy: boolean }>()
defineEmits<{
  move: []
  copy: []
  favorite: []
  enrich: []
  delete: []
  clear: []
}>()
</script>

<template>
  <Transition name="bar">
    <div
      v-if="count > 0"
      class="selection-bar fixed bottom-6 z-30 flex items-center gap-1 rounded-[3px] bg-ink py-1.5 pl-4 pr-1.5 text-[13px] text-ground shadow-[0_18px_40px_-18px_rgb(31_27_22/0.6)]"
      role="toolbar"
      aria-label="Selected books"
    >
      <span class="mr-2 whitespace-nowrap tabular-nums">{{ count }} selected</span>
      <HintTip text="Sending to Kindle arrives in a later version" side="top">
        <span tabindex="0" class="bar-btn opacity-45" aria-disabled="true">
          <AppIcon name="send" :size="16" />Send to Kindle
        </span>
      </HintTip>
      <button type="button" class="bar-btn" @click="$emit('move')">
        <AppIcon name="folder" :size="16" />Move to folder
      </button>
      <HintTip v-if="!canCopy" text="Create another library first" side="top">
        <span tabindex="0" class="bar-btn opacity-45" aria-disabled="true">
          <AppIcon name="copy" :size="16" />Copy to library
        </span>
      </HintTip>
      <button v-else type="button" class="bar-btn" @click="$emit('copy')">
        <AppIcon name="copy" :size="16" />Copy to library
      </button>
      <button type="button" class="bar-btn" @click="$emit('favorite')">
        <AppIcon name="heart" :size="16" :filled="allFavorite" />
        {{ allFavorite ? 'Unfavorite' : 'Favorite' }}
      </button>
      <button type="button" class="bar-btn" @click="$emit('enrich')">
        <AppIcon name="search" :size="16" />Find metadata
      </button>
      <button type="button" class="bar-btn hover:!text-[#f0a49b]" @click="$emit('delete')">
        <AppIcon name="trash" :size="16" />Delete
      </button>
      <span class="mx-1 h-5 w-px bg-ground/20" aria-hidden="true" />
      <HintTip text="Clear selection (Esc)" side="top">
        <button type="button" class="bar-btn !px-2" aria-label="Clear selection" @click="$emit('clear')">
          <AppIcon name="close" :size="16" />
        </button>
      </HintTip>
    </div>
  </Transition>
</template>

<style scoped>
.selection-bar {
  left: calc(var(--sidebar-w, 0px) + (100vw - var(--sidebar-w, 0px)) / 2);
  transform: translateX(-50%);
}
.bar-btn {
  display: inline-flex;
  min-height: 36px;
  align-items: center;
  gap: 7px;
  padding: 0 11px;
  border-radius: 2px;
  white-space: nowrap;
  transition:
    background-color var(--duration-hover) var(--ease-calm),
    color var(--duration-hover) var(--ease-calm);
}
button.bar-btn:hover {
  background: rgb(243 234 218 / 0.1);
}
.bar-enter-active {
  transition:
    transform 220ms var(--ease-calm),
    opacity 200ms var(--ease-calm);
}
.bar-leave-active {
  transition:
    transform 140ms var(--ease-calm),
    opacity 120ms var(--ease-calm);
}
.bar-enter-from,
.bar-leave-to {
  opacity: 0;
  transform: translate(-50%, 16px);
}
@media (max-width: 900px) {
  .bar-btn {
    font-size: 0;
    gap: 0;
  }
}
</style>
