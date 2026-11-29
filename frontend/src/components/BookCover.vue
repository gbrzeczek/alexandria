<script setup lang="ts">
// A cover in two stacked copies: an oxblood-duotone base (static CSS filter) and a full-colour
// copy on top whose opacity the parent animates. `filter` itself is never animated (§3.9).
import { computed } from 'vue'
import { booksApi } from '@/api'
import { placeholderFor } from '@/lib/placeholder'

const props = withDefaults(
  defineProps<{
    bookId: number
    title: string
    author: string | null
    hasCover?: boolean
    /** 'duotone': parent controls the colour layer; 'color': always full colour. */
    mode?: 'duotone' | 'color'
  }>(),
  { hasCover: false, mode: 'duotone' },
)

const style = computed(() => placeholderFor(`${props.title}\u0000${props.author ?? ''}`))
const src = computed(() => (props.hasCover ? booksApi.coverUrl(props.bookId) : null))
</script>

<template>
  <div class="cover-art" :style="{ backgroundColor: style.background }" aria-hidden="true">
    <template v-for="layer in mode === 'color' ? ['color'] : ['duo', 'color']" :key="layer">
      <div class="cover-layer" :class="layer === 'duo' ? 'cover-duo' : 'cover-color'">
        <img
          v-if="src"
          :src="src"
          alt=""
          loading="lazy"
          decoding="async"
          draggable="false"
          class="h-full w-full object-cover"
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
.cover-duo + .cover-color {
  opacity: var(--cover-color-opacity, 0);
  transition: opacity var(--duration-hover) var(--ease-calm);
  will-change: opacity;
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
