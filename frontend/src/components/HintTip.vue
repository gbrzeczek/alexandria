<script setup lang="ts">
// Tooltip around any trigger (icon buttons etc.). Opens after ~300 ms on hover and right away
// on keyboard focus (TooltipProvider in App.vue); Esc closes.
import { TooltipArrow, TooltipContent, TooltipPortal, TooltipRoot, TooltipTrigger } from 'reka-ui'

withDefaults(defineProps<{ text: string; side?: 'top' | 'bottom' | 'left' | 'right' }>(), {
  side: 'bottom',
})
</script>

<template>
  <TooltipRoot>
    <TooltipTrigger as-child>
      <slot />
    </TooltipTrigger>
    <TooltipPortal>
      <TooltipContent
        :side="side"
        :side-offset="6"
        class="anim-pop z-50 max-w-[260px] rounded-[2px] bg-ink px-2.5 py-2 text-[12px] leading-[1.5] text-ground"
      >
        {{ text }}
        <TooltipArrow class="fill-ink" :width="8" :height="4" />
      </TooltipContent>
    </TooltipPortal>
  </TooltipRoot>
</template>
