<script setup lang="ts">
// A cover in two stacked copies: an oxblood-duotone base (static CSS filter) and a full-colour
// copy on top whose opacity the parent animates. `filter` itself is never animated (§3.9).
// While a real cover loads, each layer shows its dominant colour (inside the duotone filter, so
// the hue does not jump) and the image fades in with opacity only.
import { computed, ref, watch } from 'vue'
import { booksApi } from '@/api'
import { placeholderFor } from '@/lib/placeholder'
import { useOfflineStore } from '@/stores/offline'

const props = withDefaults(
  defineProps<{
    bookId: number
    title: string
    author: string | null
    hasCover?: boolean
    coverVersion?: string | null
    coverColor?: string | null
    /** Reading progress in [0, 1]; shown as a discrete bar at the bottom edge when > 0. */
    progress?: number | null
    /** 'duotone': parent controls the colour layer; 'color': always full colour. */
    mode?: 'duotone' | 'color'
    /** Eager for the book page's large cover, lazy in the grid. */
    loading?: 'lazy' | 'eager'
  }>(),
  { hasCover: false, coverVersion: null, coverColor: null, progress: null, mode: 'duotone', loading: 'lazy' },
)

const progressFraction = computed(() => {
  const p = props.progress
  if (typeof p !== 'number' || !Number.isFinite(p) || p <= 0) return null
  return Math.min(1, Math.max(0, p))
})

const style = computed(() => placeholderFor(`${props.title}\u0000${props.author ?? ''}`))
const failed = ref(false)
const loaded = ref(false)
// Images straight from the browser cache appear at once; only real loads fade in.
const instant = ref(false)
let startedAt = performance.now()
const offline = useOfflineStore()
// A book saved for offline reading shows its saved cover (no request, works offline).
const src = computed(() =>
  props.hasCover && !failed.value
    ? (offline.coverUrl(props.bookId, props.coverVersion) ?? booksApi.coverUrl(props.bookId, props.coverVersion))
    : null,
)
watch(src, () => {
  loaded.value = false
  instant.value = false
  startedAt = performance.now()
})
watch(
  () => props.coverVersion,
  () => (failed.value = false),
)

function onLoad() {
  if (!loaded.value && performance.now() - startedAt < 60) instant.value = true
  loaded.value = true
}
</script>

<template>
  <div
    class="cover-art"
    :style="{ backgroundColor: src ? (coverColor ?? style.background) : style.background }"
    aria-hidden="true"
  >
    <template v-for="layer in mode === 'color' ? ['color'] : ['duo', 'color']" :key="layer">
      <div
        class="cover-layer"
        :class="layer === 'duo' ? 'cover-duo' : 'cover-color'"
        :style="src ? { backgroundColor: coverColor ?? style.background } : undefined"
      >
        <img
          v-if="src"
          :key="src"
          :src="src"
          alt=""
          :loading="loading"
          decoding="async"
          draggable="false"
          class="cover-img h-full w-full object-cover"
          :class="{ 'is-loaded': loaded, 'no-fade': instant }"
          @load="onLoad"
          @error="failed = true"
        />
        <div
          v-else
          class="ph"
          :class="`ph-${style.ornament}`"
          :style="{ '--ph-bg': style.background, '--ph-orn': style.ornamentColor, '--ph-ink': style.textColor }"
        >
          <span class="ph-ornament" aria-hidden="true" />
          <span class="ph-title">{{ title }}</span>
          <span v-if="author" class="ph-author">{{ author }}</span>
        </div>
      </div>
    </template>
    <div v-if="progressFraction !== null" class="cover-progress" aria-hidden="true">
      <div class="cover-progress-fill" :style="{ transform: `scaleX(${progressFraction})` }" />
    </div>
  </div>
</template>

<style scoped>
.cover-art {
  position: relative;
  width: 100%;
  height: 100%;
  overflow: hidden;
  border-radius: 1px;
  container-type: inline-size;
  box-shadow:
    0 0 0 0.5px rgb(31 27 22 / 0.18),
    0 14px 30px -20px rgb(31 27 22 / 0.5);
}
.cover-layer {
  position: absolute;
  inset: 0;
}
.cover-duo {
  filter: var(--cover-duotone);
}
.cover-img {
  opacity: 0;
  transition: opacity 240ms var(--ease-calm);
}
.cover-img.is-loaded {
  opacity: 1;
}
.cover-img.no-fade {
  transition: none;
}
@media (prefers-reduced-motion: reduce) {
  .cover-img {
    transition: none;
  }
}
.cover-duo + .cover-color {
  opacity: var(--cover-color-opacity, 0);
  transition: opacity var(--cover-color-transition, 140ms ease-out);
  will-change: opacity;
}
.cover-progress {
  position: absolute;
  inset-inline: 0;
  bottom: 0;
  z-index: 2;
  height: 3px;
  pointer-events: none;
  background: rgb(31 27 22 / 0.32);
}
.cover-progress-fill {
  width: 100%;
  height: 100%;
  background: var(--color-accent);
  transform-origin: left center;
}

.ph {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  justify-content: flex-start;
  gap: 4cqw;
  padding: 11cqw 9cqw;
  background: var(--ph-bg);
  color: var(--ph-ink);
  overflow: hidden;
}
.ph-ornament {
  position: absolute;
  pointer-events: none;
}
.ph-sun .ph-ornament {
  width: 62cqw;
  height: 62cqw;
  border-radius: 50%;
  background: var(--ph-orn);
  bottom: 10cqw;
  right: -14cqw;
}
.ph-band .ph-ornament {
  left: 0;
  right: 0;
  bottom: 30cqw;
  height: 30cqw;
  background: var(--ph-orn);
}
.ph-frame .ph-ornament {
  inset: 7cqw;
  border: 1.2cqw solid var(--ph-orn);
}
.ph-arch .ph-ornament {
  left: 14cqw;
  right: 14cqw;
  bottom: 0;
  height: 70cqw;
  border-radius: 40cqw 40cqw 0 0;
  background: var(--ph-orn);
  opacity: 0.85;
}
.ph-rule .ph-ornament {
  left: 9cqw;
  right: 9cqw;
  bottom: 18cqw;
  height: 0.9cqw;
  background: var(--ph-orn);
  box-shadow: 0 3cqw 0 var(--ph-orn);
}
.ph-title {
  position: relative;
  font-family: var(--font-display);
  font-size: 12.5cqw;
  line-height: 1.05;
  display: -webkit-box;
  -webkit-line-clamp: 4;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
}
.ph-author {
  position: relative;
  font-family: var(--font-ui);
  font-size: 6cqw;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  opacity: 0.85;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ph-frame .ph-title,
.ph-frame .ph-author {
  margin-inline: 4cqw;
}
.ph-frame {
  padding-top: 16cqw;
}
</style>
