<script setup lang="ts">
import {
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogOverlay,
  DialogPortal,
  DialogRoot,
  DialogTitle,
} from 'reka-ui'
import AppIcon from './AppIcon.vue'

withDefaults(defineProps<{ title: string; description?: string; width?: number }>(), { width: 440 })
const open = defineModel<boolean>('open', { required: true })

// Focus the element marked `data-autofocus` (or the panel itself) instead of the first
// focusable element, which is often an ⓘ button whose tooltip would pop open.
function onOpenAutoFocus(event: Event) {
  event.preventDefault()
  const content = (event.target as HTMLElement | null) ?? null
  const target = content?.querySelector<HTMLElement>('[data-autofocus]') ?? content
  requestAnimationFrame(() => target?.focus())
}
</script>

<template>
  <DialogRoot v-model:open="open">
    <DialogPortal>
      <DialogOverlay class="anim-fade fixed inset-0 z-40 bg-ink/25" />
      <DialogContent
        @open-auto-focus="onOpenAutoFocus"
        class="anim-pop panel fixed left-1/2 top-[max(12dvh,calc(var(--safe-top)+16px))] z-50 flex max-h-[min(80dvh,calc(100dvh-var(--safe-top)-var(--safe-bottom)-32px))] w-[calc(100vw-32px)] -translate-x-1/2 flex-col gap-5 px-7 py-6 text-ink focus:outline-none"
        :style="{ maxWidth: `${width}px` }"
        v-bind="description ? {} : { 'aria-describedby': undefined }"
      >
        <div class="flex items-center gap-3">
          <DialogTitle class="font-display flex-1 text-[24px] font-normal leading-tight">
            {{ title }}
            <slot name="title-extra" />
          </DialogTitle>
          <DialogClose
            class="-mr-2 flex h-9 w-9 items-center justify-center text-ink-muted transition-colors duration-[120ms] hover:text-ink"
            aria-label="Close"
          >
            <AppIcon name="close" />
          </DialogClose>
        </div>
        <DialogDescription v-if="description" class="-mt-3 text-[14px] text-ink-muted">
          {{ description }}
        </DialogDescription>
        <slot />
        <div v-if="$slots.footer" class="flex items-center justify-end gap-3.5">
          <slot name="footer" />
        </div>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>
