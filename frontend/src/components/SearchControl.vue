<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import HintTip from './HintTip.vue'

const model = defineModel<string>({ required: true })
const props = defineProps<{ loading: boolean }>()

const expanded = ref(!!model.value)
const draft = ref(model.value)
const input = ref<HTMLInputElement | null>(null)
let timer: ReturnType<typeof setTimeout> | undefined

watch(draft, (v) => {
  clearTimeout(timer)
  timer = setTimeout(() => (model.value = v.trim()), 120) // debounce (§3.9)
})
watch(model, (v) => {
  if (v !== draft.value.trim()) draft.value = v
  if (v) expanded.value = true
})

async function expand() {
  expanded.value = true
  await nextTick()
  input.value?.focus()
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape') {
    e.stopPropagation()
    if (draft.value) draft.value = ''
    else {
      expanded.value = false
      input.value?.blur()
    }
  }
}

function onBlur() {
  if (!draft.value) expanded.value = false
}

function onGlobalKey(e: KeyboardEvent) {
  const t = e.target as HTMLElement
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable) return
  if (e.key === '/' || ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k')) {
    e.preventDefault()
    expand()
  }
}
onMounted(() => window.addEventListener('keydown', onGlobalKey))
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKey)
  clearTimeout(timer)
})
defineExpose({ expand, props })
</script>

<template>
  <div class="relative flex items-center">
    <div class="search-field" :class="{ 'is-open': expanded }">
      <input
        ref="input"
        v-model="draft"
        type="search"
        class="field font-display w-56 pr-6 text-[17px]"
        placeholder="Title, author, ISBN, notes…"
        aria-label="Search books"
        :tabindex="expanded ? 0 : -1"
        @keydown="onKeydown"
        @blur="onBlur"
      />
      <span
        class="search-busy pointer-events-none absolute right-1 top-1/2 h-1 w-1 -translate-y-1/2 rounded-full bg-accent"
        :class="{ 'is-on': loading && !!draft }"
        aria-hidden="true"
      />
    </div>
    <HintTip text="Search (/)">
      <button
        type="button"
        class="icon-btn"
        :aria-pressed="expanded"
        aria-label="Search"
        @click="expanded && !draft ? (expanded = false) : expand()"
      >
        <AppIcon name="search" />
      </button>
    </HintTip>
  </div>
</template>

<style scoped>
.search-field {
  position: absolute;
  right: 100%;
  margin-right: 6px;
  opacity: 0;
  transform: translateX(8px);
  pointer-events: none;
  transition:
    opacity 120ms var(--ease-calm),
    transform 120ms var(--ease-calm);
}
.search-field.is-open {
  opacity: 1;
  transform: none;
  pointer-events: auto;
  transition-duration: 200ms;
}
.search-busy {
  opacity: 0;
  transition: opacity 120ms var(--ease-calm);
}
.search-busy.is-on {
  opacity: 1;
  animation: pulse 900ms var(--ease-calm) infinite alternate;
}
@keyframes pulse {
  to {
    opacity: 0.25;
  }
}
input[type='search']::-webkit-search-cancel-button {
  display: none;
}
</style>
