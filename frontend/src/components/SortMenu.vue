<script setup lang="ts">
import { PopoverContent, PopoverPortal, PopoverRoot, PopoverTrigger } from 'reka-ui'
import type { SortField } from '@/api'
import { usePrefsStore } from '@/stores/prefs'
import AppIcon from './AppIcon.vue'
import HintTip from './HintTip.vue'

const prefs = usePrefsStore()

const FIELDS: { value: SortField; label: string }[] = [
  { value: 'created_at', label: 'Date added' },
  { value: 'title', label: 'Title' },
  { value: 'author', label: 'Author' },
  { value: 'published_year', label: 'Publication year' },
  { value: 'last_sent', label: 'Last sent' },
]

function toggleOrder() {
  prefs.view = { ...prefs.view, order: prefs.view.order === 'asc' ? 'desc' : 'asc' }
}
</script>

<template>
  <PopoverRoot>
    <HintTip text="Sort and group">
      <PopoverTrigger class="icon-btn" aria-label="Sort and group">
        <AppIcon name="sort" />
      </PopoverTrigger>
    </HintTip>
    <PopoverPortal>
      <PopoverContent
        align="end"
        :side-offset="6"
        class="anim-pop panel z-40 w-60 p-1.5 focus:outline-none"
      >
        <div class="label-caps px-3 pb-1 pt-2">Sort by</div>
        <div role="radiogroup" aria-label="Sort by">
          <button
            v-for="f in FIELDS"
            :key="f.value"
            type="button"
            role="radio"
            :aria-checked="prefs.view.sort === f.value"
            class="menu-item w-full hover:bg-ground-sunk"
            @click="prefs.setSort(f.value)"
          >
            <span class="flex w-4 justify-center text-accent">
              <AppIcon v-if="prefs.view.sort === f.value" name="check" :size="14" />
            </span>
            {{ f.label }}
          </button>
        </div>
        <div class="my-1.5 h-px bg-line" />
        <button type="button" class="menu-item w-full hover:bg-ground-sunk" @click="toggleOrder">
          <span class="flex w-4 justify-center text-accent">
            <AppIcon :name="prefs.view.order === 'asc' ? 'arrow-up' : 'arrow-down'" :size="14" />
          </span>
          {{ prefs.view.order === 'asc' ? 'Ascending' : 'Descending' }}
        </button>
        <label
          class="menu-item w-full hover:bg-ground-sunk"
          :class="{ 'opacity-45': prefs.view.sort !== 'created_at' }"
        >
          <input
            v-model="prefs.view.grouped"
            type="checkbox"
            class="h-4 w-4 accent-accent"
            :disabled="prefs.view.sort !== 'created_at'"
          />
          Group by date added
        </label>
      </PopoverContent>
    </PopoverPortal>
  </PopoverRoot>
</template>
