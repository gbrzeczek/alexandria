<script setup lang="ts">
import { PopoverContent, PopoverPortal, PopoverRoot, PopoverTrigger } from 'reka-ui'
import { computed } from 'vue'
import { languageName } from '@/lib/format'
import type { Filters } from '@/stores/books'
import AppIcon from './AppIcon.vue'
import HintTip from './HintTip.vue'

const props = defineProps<{ formats: string[]; languages: string[] }>()
const filters = defineModel<Filters>({ required: true })

const activeCount = computed(
  () => filters.value.formats.length + filters.value.languages.length + (filters.value.sent === null ? 0 : 1),
)

function toggle(key: 'formats' | 'languages', value: string) {
  const list = filters.value[key]
  const next = list.includes(value) ? list.filter((v) => v !== value) : [...list, value]
  filters.value = { ...filters.value, [key]: next }
}

function setSent(value: boolean | null) {
  filters.value = { ...filters.value, sent: value }
}

function reset() {
  filters.value = { formats: [], languages: [], sent: null }
}

const knownFormats = computed(() => [...new Set([...props.formats, ...filters.value.formats])].sort())
const knownLanguages = computed(() => [...new Set([...props.languages, ...filters.value.languages])].sort())
</script>

<template>
  <PopoverRoot>
    <HintTip text="Filter">
      <PopoverTrigger class="icon-btn relative" aria-label="Filter">
        <AppIcon name="filter" />
        <span
          v-if="activeCount"
          class="absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full bg-accent"
          aria-hidden="true"
        />
      </PopoverTrigger>
    </HintTip>
    <PopoverPortal>
      <PopoverContent align="end" :side-offset="6" class="anim-pop panel z-40 w-64 p-1.5 focus:outline-none">
        <div class="label-caps px-3 pb-1 pt-2">Format</div>
        <p v-if="!knownFormats.length" class="px-3 pb-2 text-[13px] text-ink-muted">No books yet</p>
        <label v-for="f in knownFormats" :key="f" class="menu-item hover:bg-ground-sunk">
          <input
            type="checkbox"
            class="h-4 w-4 accent-accent"
            :checked="filters.formats.includes(f)"
            @change="toggle('formats', f)"
          />
          {{ f.toUpperCase() }}
        </label>

        <template v-if="knownLanguages.length">
          <div class="label-caps px-3 pb-1 pt-3">Language</div>
          <label v-for="l in knownLanguages" :key="l" class="menu-item hover:bg-ground-sunk">
            <input
              type="checkbox"
              class="h-4 w-4 accent-accent"
              :checked="filters.languages.includes(l)"
              @change="toggle('languages', l)"
            />
            {{ languageName(l) }}
          </label>
        </template>

        <div class="label-caps px-3 pb-1 pt-3">Kindle</div>
        <label v-for="opt in [null, true, false]" :key="String(opt)" class="menu-item hover:bg-ground-sunk">
          <input
            type="radio"
            name="sent"
            class="h-4 w-4 accent-accent"
            :checked="filters.sent === opt"
            @change="setSent(opt)"
          />
          {{ opt === null ? 'Any' : opt ? 'Sent' : 'Not sent yet' }}
        </label>

        <template v-if="activeCount">
          <div class="my-1.5 h-px bg-line" />
          <button type="button" class="link px-3 py-1.5 text-[14px]" @click="reset">Clear filters</button>
        </template>
      </PopoverContent>
    </PopoverPortal>
  </PopoverRoot>
</template>
