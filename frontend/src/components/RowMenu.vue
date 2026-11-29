<script setup lang="ts">
// "…" action menu shown on hover of a sidebar row.
import {
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuPortal,
  DropdownMenuRoot,
  DropdownMenuTrigger,
} from 'reka-ui'
import AppIcon from './AppIcon.vue'

export interface MenuAction {
  label: string
  danger?: boolean
  run: () => void
}

defineProps<{ label: string; actions: MenuAction[] }>()
</script>

<template>
  <DropdownMenuRoot>
    <DropdownMenuTrigger
      class="row-menu flex h-7 w-7 items-center justify-center rounded-[2px] text-ink-muted hover:bg-line/60 hover:text-ink data-[state=open]:opacity-100"
      :aria-label="label"
    >
      <AppIcon name="more" :size="16" />
    </DropdownMenuTrigger>
    <DropdownMenuPortal>
      <DropdownMenuContent align="start" :side-offset="4" class="anim-pop panel z-40 min-w-44 p-1.5">
        <DropdownMenuItem
          v-for="a in actions"
          :key="a.label"
          class="menu-item"
          :class="{ 'text-danger': a.danger }"
          @select="a.run"
        >
          {{ a.label }}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenuPortal>
  </DropdownMenuRoot>
</template>
