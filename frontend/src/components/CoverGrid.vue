<script setup lang="ts">
/**
 * Cover grid. Layout is computed in JS (see lib/gridLayout), which lets us
 *  - virtualize rows beyond ~200 covers,
 *  - hit-test the drag marquee (from the gaps, or Shift+drag anywhere) against cached rects once per animation frame,
 *  - keep native CSS sticky section headers (one <section> per date group).
 * Only transform and opacity animate.
 */
import {
  computed,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  nextTick,
  ref,
  shallowRef,
  watch,
} from 'vue'
import type { Book, ConversionStatus } from '@/api'
import type { Selection } from '@/composables/useSelection'
import {
  computeLayout,
  DEFAULT_LAYOUT,
  firstRowAt,
  hitTest,
  normalizeRect,
  type CoverRow,
  type Rect,
} from '@/lib/gridLayout'
import { badgeLabel, latestSent } from '@/lib/send'
import AppIcon from './AppIcon.vue'
import BookCover from './BookCover.vue'

export interface GridSection {
  key: string
  label: string
  count: number
}

const props = defineProps<{
  books: Book[]
  /** ``null`` renders one ungrouped section. */
  sections: GridSection[] | null
  selection: Selection
  /** Height of the sticky toolbar above the grid, in px. */
  stickyTop: number
  morphBookId: number | null
}>()

const emit = defineEmits<{
  open: [book: Book]
  favorite: [book: Book]
  hover: [book: Book]
  read: [book: Book]
  send: [book: Book]
}>()

const VIRTUALIZE_ABOVE = 200
const OVERSCAN = 800
const DRAG_THRESHOLD = 4
const EDGE = 56

const root = ref<HTMLElement | null>(null)
const width = ref(0)
const viewTop = ref(0)
const viewBottom = ref(typeof window === 'undefined' ? 1000 : window.innerHeight)

// --- Layout ------------------------------------------------------------------------------

const sectionList = computed<GridSection[]>(
  () => props.sections ?? [{ key: 'all', label: '', count: props.books.length }],
)
const grouped = computed(() => props.sections !== null)

const layout = computed(() =>
  computeLayout(
    sectionList.value.map((s) => s.count),
    grouped.value,
    {
      ...DEFAULT_LAYOUT,
      // Tighter rhythm on phone widths (or deep browser zoom).
      ...(width.value && width.value < 560 ? { columnGap: 16, rowGap: 22, minCoverWidth: 132 } : {}),
      width: width.value || 800,
    },
  ),
)

// Zoom and resize: when the column count or cover size changes, keep the first visible cover
// at the same spot on screen instead of letting the content jump. Runs before the DOM update
// (old layout still rendered), then scrolls once in the same frame.
watch(layout, (next, prev) => {
  const el = root.value
  if (!el || !prev || (prev.columns === next.columns && prev.coverWidth === next.coverWidth)) return
  const top = -el.getBoundingClientRect().top + props.stickyTop
  if (top <= 0) return
  let i = firstRowAt(prev.rows, top)
  while (i < prev.rows.length && prev.rows[i]!.kind !== 'covers') i++
  const row = prev.rows[i]
  if (!row || row.kind !== 'covers') return
  const offset = row.y - top
  const anchor = row.start
  nextTick(() => {
    const rect = next.rects[anchor]
    if (!rect) return
    window.scrollBy(0, rect.y - offset - top)
    measureViewport()
  })
})

interface SectionBox {
  key: string
  label: string
  top: number
  height: number
  ids: number[]
}

const sectionBoxes = computed<SectionBox[]>(() => {
  const l = layout.value
  const tops: number[] = []
  if (grouped.value) {
    for (const row of l.rows) if (row.kind === 'header') tops.push(row.y)
  } else {
    tops.push(0)
  }
  let offset = 0
  return sectionList.value.map((s, i) => {
    const top = tops[i] ?? 0
    const next = tops[i + 1] ?? l.height
    const ids = props.books.slice(offset, offset + s.count).map((b) => b.id)
    offset += s.count
    return { key: s.key, label: s.label, top, height: next - top, ids }
  })
})

const virtualized = computed(() => props.books.length > VIRTUALIZE_ABOVE)

const rowsBySection = computed(() => {
  const l = layout.value
  const top = virtualized.value ? viewTop.value - OVERSCAN : -Infinity
  const bottom = virtualized.value ? viewBottom.value + OVERSCAN : Infinity
  const out = new Map<number, CoverRow[]>()
  for (const row of l.rows) {
    if (row.kind !== 'covers') continue
    if (row.y + row.h < top) continue
    if (row.y > bottom) break
    const list = out.get(row.sectionIndex) ?? []
    list.push(row)
    out.set(row.sectionIndex, list)
  }
  return out
})

function coversOf(sectionIndex: number) {
  const rows = rowsBySection.value.get(sectionIndex) ?? []
  const l = layout.value
  const boxTop = sectionBoxes.value[sectionIndex]?.top ?? 0
  const out: { book: Book; rect: Rect; index: number }[] = []
  for (const row of rows) {
    for (let i = row.start; i < row.end; i++) {
      const book = props.books[i]
      const rect = l.rects[i]
      if (book && rect) out.push({ book, index: i, rect: { ...rect, y: rect.y - boxTop } })
    }
  }
  return out
}

// --- Viewport tracking (rAF-throttled) ---------------------------------------------------

let viewportFrame = 0
function measureViewport() {
  viewportFrame = 0
  const el = root.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  viewTop.value = -rect.top
  viewBottom.value = -rect.top + window.innerHeight
}
function onScroll() {
  if (!viewportFrame) viewportFrame = requestAnimationFrame(measureViewport)
}

let resizeObserver: ResizeObserver | null = null
let listening = false
function listen(on: boolean) {
  if (on === listening) return
  listening = on
  const method = on ? 'addEventListener' : 'removeEventListener'
  window[method]('scroll', onScroll, { passive: true } as AddEventListenerOptions)
  window[method]('resize', onScroll, { passive: true } as AddEventListenerOptions)
  window[method]('keydown', onKeydown as EventListener)
}
onMounted(() => {
  if (root.value) {
    resizeObserver = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width
      if (w && Math.abs(w - width.value) > 0.5) width.value = w
    })
    resizeObserver.observe(root.value)
    width.value = root.value.clientWidth
  }
  measureViewport()
  listen(true)
})
// The library view is kept alive while a book is open: stop listening while hidden.
onActivated(() => {
  listen(true)
  measureViewport()
})
onDeactivated(() => {
  listen(false)
  stopMarquee()
  endLongPress()
})
onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  listen(false)
  stopMarquee()
  cancelAnimationFrame(viewportFrame)
})

// --- Selection: clicks -------------------------------------------------------------------

let lastPointerType = 'mouse'
// Touch on a device that can also hover (touch laptops): first tap reveals the overlay.
// Phones and tablets (hover: none) show a permanent caption, so a tap opens the book.
const revealedId = ref<number | null>(null)
const canHover = typeof window !== 'undefined' && window.matchMedia('(hover: hover)').matches

// Long-press (touch) toggles selection, the touch counterpart of Cmd/Ctrl+click.
const LONG_PRESS_MS = 450
let pressTimer: ReturnType<typeof setTimeout> | undefined
let pressStart: { x: number; y: number; id: number } | null = null

function startLongPress(e: PointerEvent) {
  const coverEl = (e.target as HTMLElement).closest<HTMLElement>('[data-cover]')
  if (!coverEl) return
  pressStart = { x: e.clientX, y: e.clientY, id: Number(coverEl.dataset.cover) }
  clearTimeout(pressTimer)
  pressTimer = setTimeout(() => {
    if (!pressStart) return
    props.selection.toggle(pressStart.id)
    navigator.vibrate?.(8)
    suppressClick = true
    pressStart = null
  }, LONG_PRESS_MS)
  window.addEventListener('pointermove', onPressMove, { passive: true })
  window.addEventListener('pointerup', endLongPress)
  window.addEventListener('pointercancel', endLongPress)
}
function onPressMove(e: PointerEvent) {
  if (pressStart && Math.hypot(e.clientX - pressStart.x, e.clientY - pressStart.y) > 8) {
    endLongPress()
  }
}
function endLongPress() {
  clearTimeout(pressTimer)
  pressStart = null
  window.removeEventListener('pointermove', onPressMove)
  window.removeEventListener('pointerup', endLongPress)
  window.removeEventListener('pointercancel', endLongPress)
}

function onCoverClick(e: MouseEvent, book: Book) {
  e.preventDefault()
  if (suppressClick) {
    suppressClick = false
    return
  }
  if (e.shiftKey) return // handled on pointerup (Shift+click range)
  const sel = props.selection
  if (e.metaKey || e.ctrlKey) {
    sel.toggle(book.id)
    return
  }
  if (sel.active.value) {
    sel.toggle(book.id)
    return
  }
  if (lastPointerType === 'touch' && canHover && revealedId.value !== book.id) {
    revealedId.value = book.id
    return
  }
  emit('open', book)
}

function onCheckClick(e: MouseEvent, book: Book) {
  e.preventDefault()
  e.stopPropagation()
  props.selection.toggle(book.id)
}

function onCoverKeydown(e: KeyboardEvent, book: Book) {
  if (e.key === ' ') {
    e.preventDefault()
    props.selection.toggle(book.id)
  }
}

function onBackgroundClick(e: MouseEvent) {
  if (suppressClick) {
    suppressClick = false
    return
  }
  if (!(e.target as HTMLElement).closest('[data-cover]') && !e.shiftKey) props.selection.clear()
}

function isEditable(target: EventTarget | null) {
  const el = target as HTMLElement | null
  return !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))
}

function onKeydown(e: KeyboardEvent) {
  if (isEditable(e.target) || document.querySelector('[role="dialog"]')) return
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'a') {
    e.preventDefault()
    props.selection.selectAll()
  } else if (e.key === 'Escape' && props.selection.active.value) {
    props.selection.clear()
  }
}

// --- Selection: drag marquee (plain drag from the gaps, Shift+drag from anywhere) ---------------------------------------------------------

interface Drag {
  pointerId: number
  startX: number // grid coordinates
  startY: number
  clientX: number
  clientY: number
  active: boolean
  base: ReadonlySet<number>
  downBookId: number | null
  additive: boolean
}

let drag: Drag | null = null
let dragFrame = 0
let suppressClick = false
const marquee = shallowRef<Rect | null>(null)

function gridPoint(clientX: number, clientY: number) {
  const rect = root.value!.getBoundingClientRect()
  return { x: clientX - rect.left, y: clientY - rect.top }
}

function onPointerDown(e: PointerEvent) {
  lastPointerType = e.pointerType
  if (e.pointerType === 'touch' && !e.shiftKey) {
    startLongPress(e)
    return
  }
  if (e.button !== 0 || !root.value) return
  const target = e.target as HTMLElement
  const coverEl = target.closest<HTMLElement>('[data-cover]')
  // Shift+drag starts anywhere; a plain drag starts in the gaps between covers.
  if (!e.shiftKey && (coverEl || target.closest('header, button, a, input, select'))) return
  if (e.shiftKey) e.preventDefault() // no text selection / link drag
  const p = gridPoint(e.clientX, e.clientY)
  const additive = e.metaKey || e.ctrlKey
  drag = {
    pointerId: e.pointerId,
    startX: p.x,
    startY: p.y,
    clientX: e.clientX,
    clientY: e.clientY,
    active: false,
    base: additive ? new Set(props.selection.selected.value) : new Set(),
    downBookId: coverEl ? Number(coverEl.dataset.cover) : null,
    additive,
  }
  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', onPointerUp)
  window.addEventListener('pointercancel', stopMarquee)
}

function onPointerMove(e: PointerEvent) {
  if (!drag || e.pointerId !== drag.pointerId) return
  drag.clientX = e.clientX
  drag.clientY = e.clientY
  if (!drag.active) {
    const p = gridPoint(e.clientX, e.clientY)
    if (Math.hypot(p.x - drag.startX, p.y - drag.startY) < DRAG_THRESHOLD) return
    drag.active = true
  }
  if (!dragFrame) dragFrame = requestAnimationFrame(tick)
}

function tick() {
  dragFrame = 0
  if (!drag?.active) return
  // Auto-scroll near the top/bottom edge of the viewport.
  const topEdge = props.stickyTop + EDGE
  const bottomEdge = window.innerHeight - EDGE
  let dy = 0
  if (drag.clientY < topEdge) dy = -Math.min(28, Math.ceil((topEdge - drag.clientY) / 3))
  else if (drag.clientY > bottomEdge) dy = Math.min(28, Math.ceil((drag.clientY - bottomEdge) / 3))
  if (dy) window.scrollBy(0, dy)

  const p = gridPoint(drag.clientX, drag.clientY)
  const area = normalizeRect(drag.startX, drag.startY, p.x, p.y)
  marquee.value = area
  const next = new Set(drag.base)
  for (const i of hitTest(layout.value, area)) {
    const book = props.books[i]
    if (book) next.add(book.id)
  }
  if (!sameSet(next, props.selection.selected.value)) props.selection.set(next)
  if (dy) dragFrame = requestAnimationFrame(tick) // keep scrolling while held at the edge
}

function onPointerUp(e: PointerEvent) {
  if (!drag || e.pointerId !== drag.pointerId) return
  const d = drag
  stopMarquee()
  if (d.active) {
    // The click event (if any) fires right after pointerup; clear the flag if it doesn't.
    suppressClick = true
    setTimeout(() => (suppressClick = false), 0)
  } else if (d.downBookId !== null) {
    props.selection.range(d.downBookId, d.additive)
  }
}

function stopMarquee() {
  drag = null
  marquee.value = null
  cancelAnimationFrame(dragFrame)
  dragFrame = 0
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', onPointerUp)
  window.removeEventListener('pointercancel', stopMarquee)
}

function sameSet(a: ReadonlySet<number>, b: ReadonlySet<number>) {
  if (a.size !== b.size) return false
  for (const v of a) if (!b.has(v)) return false
  return true
}

function selectSection(box: SectionBox) {
  const all = box.ids.every((id) => props.selection.has(id))
  const next = new Set(props.selection.selected.value)
  for (const id of box.ids) {
    if (all) next.delete(id)
    else next.add(id)
  }
  props.selection.set(next)
}

// --- Hover prefetch ------------------------------------------------------------------------

let hoverTimer: ReturnType<typeof setTimeout> | undefined
function onCoverEnter(book: Book) {
  clearTimeout(hoverTimer)
  hoverTimer = setTimeout(() => emit('hover', book), 60)
}
function onCoverLeave() {
  clearTimeout(hoverTimer)
}

watch(
  () => props.books,
  () => {
    if (revealedId.value !== null && !props.books.some((b) => b.id === revealedId.value)) {
      revealedId.value = null
    }
  },
)

// Covers without a usable EPUB get a quiet marker (top-left) and a line in the overlay.
const STATUS_LABEL: Partial<Record<ConversionStatus, string>> = {
  pending: 'Not converted yet',
  queued: 'Waiting to convert',
  converting: 'Converting…',
  failed: 'Conversion failed',
}

defineExpose({ layout })
</script>

<template>
  <div
    ref="root"
    class="cover-grid relative select-none"
    :class="{ 'is-selecting': selection.active.value, 'is-marquee': marquee !== null }"
    :style="{ height: `${layout.height}px`, '--sticky-top': `${stickyTop}px` }"
    @pointerdown="onPointerDown"
    @click="onBackgroundClick"
  >
    <section
      v-for="(box, sIndex) in sectionBoxes"
      :key="box.key"
      class="absolute inset-x-0"
      :style="{ top: `${box.top}px`, height: `${box.height}px` }"
      :aria-label="box.label || undefined"
    >
      <header
        v-if="grouped"
        class="section-header sticky z-10 -mx-4 flex h-16 items-center gap-3 bg-ground px-4"
      >
        <h2 class="font-display text-[22px] leading-none text-ink">{{ box.label }}</h2>
        <span class="text-[12px] text-ink-muted tabular-nums">{{ box.ids.length }}</span>
        <span class="flex-1" />
        <button
          type="button"
          class="link text-[14px] opacity-0 transition-opacity duration-[120ms] focus-visible:opacity-100"
          :class="{ 'opacity-100': selection.active.value }"
          @click.stop="selectSection(box)"
        >
          {{ box.ids.every((id) => selection.has(id)) ? 'Deselect' : 'Select' }}
        </button>
      </header>

      <a
        v-for="{ book, rect } in coversOf(sIndex)"
        :key="book.id"
        :href="`/books/${book.id}`"
        :data-cover="book.id"
        draggable="false"
        class="cover absolute left-0 top-0 block outline-none"
        :class="{
          'is-selected': selection.has(book.id),
          'is-revealed': revealedId === book.id,
        }"
        :style="{
          width: `${rect.w}px`,
          height: `${rect.h}px`,
          transform: `translate3d(${rect.x}px, ${rect.y}px, 0)`,
        }"
        :aria-label="`${book.title}${book.author ? `, ${book.author}` : ''}${STATUS_LABEL[book.conversion_status] ? `. ${STATUS_LABEL[book.conversion_status]}` : ''}`"
        :aria-selected="selection.active.value ? selection.has(book.id) : undefined"
        @click="onCoverClick($event, book)"
        @keydown="onCoverKeydown($event, book)"
        @pointerenter="onCoverEnter(book)"
        @pointerleave="onCoverLeave"
        @focus="emit('hover', book)"
      >
        <div
          class="cover-lift relative h-full w-full"
          :style="morphBookId === book.id ? { viewTransitionName: 'book-cover' } : undefined"
        >
          <BookCover
            :book-id="book.id"
            :title="book.title"
            :author="book.author"
            :has-cover="book.has_cover"
            :cover-version="book.cover_version"
            :cover-color="book.cover_color"
            :progress="book.reading_progress"
          />
          <div class="cover-overlay" aria-hidden="true">
            <div class="min-w-0 flex-1">
              <div class="font-display line-clamp-2 text-[15px] leading-tight text-on-accent">
                {{ book.title }}
              </div>
              <div v-if="book.author" class="mt-0.5 truncate text-[11px] text-on-accent/75">
                {{ book.author }}
              </div>
              <div
                v-if="STATUS_LABEL[book.conversion_status]"
                class="font-display mt-1 truncate text-[12px] italic text-on-accent/80"
              >
                {{ STATUS_LABEL[book.conversion_status] }}
              </div>
              <div v-else-if="latestSent(book)" class="font-display mt-1 truncate text-[12px] italic text-on-accent/80">
                {{ badgeLabel(latestSent(book)!) }}
              </div>
            </div>
            <div class="quick -mr-1.5 -mb-1 flex shrink-0 items-center">
              <button
                v-if="book.conversion_status === 'ready'"
                type="button"
                tabindex="-1"
                class="quick-btn"
                aria-label="Read"
                title="Read"
                @click.stop.prevent="emit('read', book)"
              >
                <AppIcon name="book" :size="16" />
              </button>
              <button
                v-if="book.conversion_status === 'ready'"
                type="button"
                tabindex="-1"
                class="quick-btn"
                aria-label="Send to Kindle"
                title="Send to Kindle"
                @click.stop.prevent="emit('send', book)"
              >
                <AppIcon name="send" :size="15" />
              </button>
              <button
                type="button"
                tabindex="-1"
                class="fav quick-btn"
                :aria-label="book.is_favorite ? 'Remove from favorites' : 'Add to favorites'"
                @click.stop.prevent="emit('favorite', book)"
              >
                <AppIcon name="heart" :size="16" :filled="book.is_favorite" />
              </button>
            </div>
          </div>
          <span
            v-if="STATUS_LABEL[book.conversion_status]"
            class="conv-mark"
            :class="`is-${book.conversion_status}`"
            aria-hidden="true"
          />
          <span v-if="book.is_favorite" class="fav-mark" aria-hidden="true">
            <AppIcon name="heart" :size="11" filled />
          </span>
          <span class="cover-ring" aria-hidden="true" />
          <button
            type="button"
            tabindex="-1"
            class="cover-check"
            :aria-label="selection.has(book.id) ? 'Deselect' : 'Select'"
            @click="onCheckClick($event, book)"
          >
            <AppIcon name="check" :size="13" />
          </button>
        </div>
      </a>
    </section>

    <div
      v-if="marquee"
      class="marquee pointer-events-none absolute left-0 top-0 z-20"
      :style="{
        width: `${marquee.w}px`,
        height: `${marquee.h}px`,
        transform: `translate3d(${marquee.x}px, ${marquee.y}px, 0)`,
      }"
    />
  </div>
</template>

<style scoped>
.section-header {
  top: var(--sticky-top);
}
.section-header:hover .link {
  opacity: 1;
}
.cover {
  contain: layout style;
  -webkit-touch-callout: none;
  -webkit-user-select: none;
  user-select: none;
}
.cover-lift {
  transition: transform var(--duration-hover) var(--ease-calm);
}
.cover:hover .cover-lift,
.cover:focus-visible .cover-lift,
.cover.is-revealed .cover-lift {
  transform: translateY(-2px);
  --cover-color-opacity: 1;
}
.cover.is-selected .cover-lift {
  --cover-color-opacity: 1;
}
.cover:focus-visible .cover-ring {
  box-shadow: 0 0 0 1.5px var(--color-accent);
  opacity: 1;
}

/* Ink overlay with title/author slides up from the bottom edge. */
.cover-overlay {
  position: absolute;
  inset: auto 0 0 0;
  display: flex;
  align-items: flex-end;
  gap: 6px;
  padding: 28px 10px 10px;
  background: linear-gradient(to top, rgb(31 27 22 / 0.92) 55%, rgb(31 27 22 / 0));
  transform: translateY(101%);
  opacity: 0;
  /* Hidden, it hangs below the cover: it must not catch the pointer, or hovering just below a
     cover would reveal it, slide it away from the pointer and loop. */
  pointer-events: none;
  transition:
    transform 140ms var(--ease-calm),
    opacity 120ms var(--ease-calm);
  overflow: hidden;
}
.cover:hover .cover-overlay,
.cover:focus-visible .cover-overlay,
.cover.is-revealed .cover-overlay {
  transform: translateY(0);
  opacity: 1;
  pointer-events: auto;
  transition-duration: 200ms, 160ms;
}
.cover-grid.is-marquee .cover-overlay,
.cover-grid.is-selecting .cover-overlay {
  transform: translateY(101%);
  opacity: 0;
  pointer-events: none;
}
.cover-grid.is-marquee .cover-lift {
  transform: none;
}
.cover {
  -webkit-touch-callout: none;
  -webkit-tap-highlight-color: transparent;
}
.quick-btn {
  display: flex;
  width: 28px;
  height: 32px;
  align-items: center;
  justify-content: center;
  border-radius: 2px;
  color: var(--color-on-accent);
  opacity: 0.85;
  transition:
    opacity var(--duration-hover) var(--ease-calm),
    background-color var(--duration-hover) var(--ease-calm);
}
.quick-btn:hover {
  opacity: 1;
  background: rgb(251 245 236 / 0.12);
}

/* Phones and tablets: no hover, so a quiet caption stays on the bottom edge. */
@media (hover: none) {
  .cover-overlay,
  .cover-grid.is-selecting .cover-overlay {
    transform: none;
    opacity: 1;
    pointer-events: auto;
    padding: 34px 8px 7px 9px;
    background: linear-gradient(
      to top,
      rgb(31 27 22 / 0.86) 0%,
      rgb(31 27 22 / 0.62) 45%,
      rgb(31 27 22 / 0) 100%
    );
  }
  .cover-overlay .font-display {
    font-size: 14px;
    line-height: 1.15;
  }
  /* The caption keeps only the favorite; reading and sending live on the book page. */
  .quick-btn:not(.fav) {
    display: none;
  }
  .cover-lift,
  .cover:hover .cover-lift {
    transform: none;
  }
  .cover .fav-mark {
    display: none;
  }
  /* Sticky :hover after a tap must not reveal check circles outside selection mode. */
  .cover-grid:not(.is-selecting) .cover:hover .cover-check {
    opacity: 0;
  }
}
.fav:hover {
  opacity: 1;
}

/* Conversion marker: a small dot on a smoked disc, top-left. Pulses (opacity only) while converting. */
.conv-mark {
  position: absolute;
  left: 7px;
  top: 7px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: rgb(31 27 22 / 0.45);
  pointer-events: none;
}
.conv-mark::after {
  content: '';
  position: absolute;
  inset: 5px;
  border-radius: 50%;
  border: 1.2px solid rgb(251 245 236 / 0.9);
}
.conv-mark.is-converting::after {
  background: var(--color-on-accent);
  animation: conv-pulse 1.4s var(--ease-calm) infinite alternate;
}
.conv-mark.is-failed {
  background: rgb(31 27 22 / 0.55);
}
.conv-mark.is-failed::after {
  inset: 4px;
  border: 0;
  background: #e0644f;
}
@keyframes conv-pulse {
  from {
    opacity: 1;
  }
  to {
    opacity: 0.35;
  }
}
.cover:hover .conv-mark,
.cover.is-revealed .conv-mark {
  opacity: 0;
}
.conv-mark {
  transition: opacity var(--duration-hover) var(--ease-calm);
}
.fav-mark {
  position: absolute;
  left: 7px;
  bottom: 7px;
  display: flex;
  width: 20px;
  height: 20px;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  color: var(--color-on-accent);
  background: rgb(31 27 22 / 0.45);
  transition: opacity var(--duration-hover) var(--ease-calm);
}
.cover:hover .fav-mark,
.cover.is-revealed .fav-mark {
  opacity: 0;
}

/* Selection: oxblood ring + check badge; empty circles on the rest while selecting. */
.cover-ring {
  position: absolute;
  inset: -4px;
  border-radius: 3px;
  box-shadow: 0 0 0 2px var(--color-accent);
  opacity: 0;
  pointer-events: none;
}
.cover.is-selected .cover-ring {
  opacity: 1;
}
.cover-check {
  position: absolute;
  right: 7px;
  top: 7px;
  display: flex;
  width: 22px;
  height: 22px;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  border: 1.5px solid rgb(251 245 236 / 0.95);
  background: rgb(31 27 22 / 0.28);
  color: transparent;
  opacity: 0;
  transform: scale(0.85);
  transition:
    opacity var(--duration-hover) var(--ease-calm),
    transform var(--duration-hover) var(--ease-calm);
}
.cover:hover .cover-check,
.cover-grid.is-selecting .cover-check {
  opacity: 1;
  transform: scale(1);
}
.cover.is-selected .cover-check {
  opacity: 1;
  transform: scale(1);
  border-color: var(--color-on-accent);
  background: var(--color-accent);
  color: var(--color-on-accent);
}

.marquee {
  border: 1px solid color-mix(in srgb, var(--color-accent) 70%, transparent);
  background: color-mix(in srgb, var(--color-accent) 9%, transparent);
  border-radius: 1px;
  contain: strict;
}

@media (prefers-reduced-motion: reduce) {
  .cover:hover .cover-lift,
  .cover:focus-visible .cover-lift,
  .cover.is-revealed .cover-lift {
    transform: none;
  }
  .cover-overlay,
  .cover:hover .cover-overlay {
    transform: none;
  }
}
</style>
