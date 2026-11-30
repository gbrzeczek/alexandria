<script setup lang="ts">
// In-app EPUB reader (SPEC §3.6): contents drawer, pages or scroll, text size, Light / Sepia /
// Dark, reading progress persistence, and the original PDF side by side for conversion QA.
import ePub, { type Book as EpubBook, type Location, type Rendition } from 'epubjs'
import {
  DialogContent,
  DialogOverlay,
  DialogPortal,
  DialogRoot,
  DialogTitle,
  PopoverContent,
  PopoverPortal,
  PopoverRoot,
  PopoverTrigger,
} from 'reka-ui'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { booksApi } from '@/api'
import AppIcon from '@/components/AppIcon.vue'
import {
  bookStyles,
  computeReadingProgress,
  currentEntry,
  flattenToc,
  MAX_SIZE,
  MIN_SIZE,
  normalizePrefs,
  themeOf,
  THEMES,
  type ReaderPrefs,
  type TocEntry,
} from '@/lib/reader'
import { neutralizeScripts } from '@/lib/epubContent'
import { setThemeColor, swipeDirection, tapZone, type TurnDirection } from '@/lib/pwa'
import { readPref, writePref } from '@/lib/storage'
import { useBooksStore } from '@/stores/books'
import { useOfflineStore } from '@/stores/offline'

const route = useRoute()
const router = useRouter()
const books = useBooksStore()
const offline = useOfflineStore()

const id = computed(() => Number(route.params.id))
const summary = computed(() => books.details.get(id.value) ?? books.byId.get(id.value) ?? null)
const isPdf = computed(() => summary.value?.format === 'pdf')

const prefs = ref<ReaderPrefs>(normalizePrefs(readPref('reader', null)))
watch(prefs, (p) => writePref('reader', p), { deep: true })
const theme = computed(() => themeOf(prefs.value.theme))
// The status bar (installed app) and browser chrome take the page colour of the reader.
watch(theme, (t) => setThemeColor(t.background), { immediate: true })

const viewer = ref<HTMLElement | null>(null)
const state = ref<'loading' | 'ready' | 'error'>('loading')
const error = ref<string | null>(null)
const toc = ref<TocEntry[]>([])
const location = shallowRef<Location | null>(null)
const tocOpen = ref(false)
const showPdf = ref(false)
const settingsOpen = ref(false)

let book: EpubBook | null = null
let rendition: Rendition | null = null
let openSeq = 0
let locationsReady = false
let pendingSave: { bookId: number; progress: number; cfi: string | null } | null = null
let saveTimer: ReturnType<typeof setTimeout> | undefined
const progress = ref<number | null>(null)

const spineIndex = (href: string) => book?.spine.get(href)?.index
const chapter = computed(() => {
  const loc = location.value
  return loc ? currentEntry(toc.value, loc.start.index, spineIndex) : null
})
const pageLine = computed(() => {
  const loc = location.value
  const parts: string[] = []
  if (loc && prefs.value.flow === 'paginated') {
    const { page, total } = loc.start.displayed
    if (total > 1) parts.push(`Page ${page} of ${total} in this chapter`)
  }
  if (progress.value !== null) {
    parts.push(`${Math.round(progress.value * 100)}%`)
  }
  return parts.join(' · ')
})

function flushProgress(keepalive = false) {
  clearTimeout(saveTimer)
  saveTimer = undefined
  const payload = pendingSave
  if (!payload) return
  pendingSave = null
  // Kept on this device first, so a position read offline reaches the server later.
  offline.recordProgress(payload.bookId, payload.progress, payload.cfi, keepalive).catch(() => {})
}

function recordLocation(loc: Location) {
  location.value = loc
  if (!book) return
  const cfi = loc.start.cfi || null
  let locationPercentage: number | null = null
  if (locationsReady && cfi) {
    try {
      const pct = book.locations.percentageFromCfi(cfi)
      if (typeof pct === 'number' && Number.isFinite(pct)) locationPercentage = pct
    } catch {
      /* fall back to spine estimate */
    }
  }
  const spineItems = (book.spine as unknown as { spineItems?: unknown[] }).spineItems
  const p = computeReadingProgress({
    cfi,
    spineIndex: loc.start.index,
    spineLength: spineItems?.length ?? 1,
    displayedPage: loc.start.displayed?.page,
    displayedTotal: loc.start.displayed?.total,
    atStart: loc.atStart,
    atEnd: loc.atEnd,
    locationPercentage,
  })
  progress.value = p
  const bookId = id.value
  books.patchLocal([bookId], { reading_progress: p, reading_cfi: cfi })
  pendingSave = { bookId, progress: p, cfi }
  clearTimeout(saveTimer)
  saveTimer = setTimeout(() => flushProgress(false), 1000)
}

// --- epub.js ---------------------------------------------------------------------------------

const fontsCss = new URL('/fonts/reader.css', window.location.origin).href

function applyStyles() {
  if (!rendition) return
  const t = theme.value
  rendition.themes.register(t.id, {
    ...bookStyles(t),
    'body, p, div, li, blockquote, span, td': { 'font-family': "Literata, Georgia, serif !important" },
    body: { ...bookStyles(t).body, 'line-height': '1.7 !important', padding: '0 4px !important' },
    // Quick margin taps turn pages: never let a double tap zoom the page (iOS).
    html: { 'touch-action': 'manipulation', '-webkit-text-size-adjust': '100%' },
  })
  rendition.themes.select(t.id)
  rendition.themes.fontSize(`${prefs.value.size}px`)
}

function render(target?: string) {
  if (!book || !viewer.value) return
  rendition?.destroy()
  const scrolled = prefs.value.flow === 'scrolled'
  rendition = book.renderTo(viewer.value, {
    width: '100%',
    height: '100%',
    flow: scrolled ? 'scrolled' : 'paginated',
    manager: scrolled ? 'continuous' : 'default',
    spread: 'none',
    // WebKit drops events in documents that may not run scripts, which broke swipes and taps on
    // iOS. Books' own scripts are stripped and blocked by a CSP instead (neutralizeScripts).
    allowScriptedContent: true,
  })
  rendition.hooks.content.register(
    (contents: { addStylesheet: (href: string) => Promise<boolean>; document: Document }) => {
      // Presses inside the book never reach the popover's outside-press check in this document.
      contents.document.addEventListener('pointerdown', onPressStart, { passive: true })
      return contents.addStylesheet(fontsCss)
    },
  )
  rendition.on('relocated', recordLocation)
  rendition.on('keyup', onKey)
  rendition.on('touchstart', onTouchStart)
  rendition.on('touchend', onTouchEnd)
  rendition.on('click', onPageClick)
  applyStyles()
  rendition.display(target).catch(() => rendition?.display())
}

function currentCfi(): string | undefined {
  const loc = location.value
  return loc?.start.cfi
}

async function openBook(bookId: number) {
  flushProgress(false)
  const seq = ++openSeq
  state.value = 'loading'
  error.value = null
  location.value = null
  locationsReady = false
  progress.value = summary.value?.reading_progress ?? null
  const detailPromise = books.fetchDetail(bookId).catch(() => null)
  try {
    // Opening a book saves it for offline reading (or reads the saved copy when offline).
    const detail = await detailPromise
    if (seq !== openSeq) return
    const { data } = await offline.openEpub(bookId, detail)
    if (seq !== openSeq) return
    // A position read on this device that the server does not have yet wins.
    const pending = await offline.pendingProgress(bookId)
    if (seq !== openSeq) return
    book?.destroy()
    book = ePub(data)
    await book.ready
    book.spine.hooks.content.register(neutralizeScripts)
    if (seq !== openSeq) return
    const nav = await book.loaded.navigation
    if (seq !== openSeq) return
    toc.value = flattenToc(nav.toc)
    if (pending) progress.value = pending.progress
    else if (detail?.reading_progress != null) progress.value = detail.reading_progress
    state.value = 'ready'
    await nextTick()
    const savedCfi = (pending ? pending.cfi : (detail?.reading_cfi ?? summary.value?.reading_cfi)) ?? undefined
    if (pending) offline.syncProgress().catch(() => {})
    render(savedCfi)
    const activeBook = book
    activeBook.locations
      .generate(1200)
      .then(() => {
        if (seq !== openSeq || book !== activeBook) return
        locationsReady = true
        if (location.value) recordLocation(location.value)
      })
      .catch(() => {})
  } catch (e) {
    if (seq !== openSeq) return
    state.value = 'error'
    error.value = (e as Error).message || 'Could not open the EPUB'
  }
}

watch(id, (bookId) => openBook(bookId), { immediate: true })

watch(
  () => [prefs.value.theme, prefs.value.size] as const,
  () => applyStyles(),
)
watch(
  () => prefs.value.flow,
  () => render(currentCfi()),
)
watch(showPdf, async () => {
  await nextTick()
  // The reading column changed width without a window resize.
  if (rendition && viewer.value) rendition.resize(viewer.value.clientWidth, viewer.value.clientHeight)
})

function prev() {
  rendition?.prev()
}
function next() {
  rendition?.next()
}

// Swipe across the page, or tap or click its outer margins, to turn it (paginated layout only).
// Inside the book, events come from its iframe through epub.js; around it, from the reading row.
let touchStart: { x: number; y: number; t: number } | null = null
// A press that closes the settings popover only closes it: it neither taps, swipes nor presses
// an arrow (the reading row's click handler, which runs after the arrows', clears it).
let dismissing = false

function onPressStart() {
  dismissing = settingsOpen.value
  if (dismissing) settingsOpen.value = false
}

function onTouchStart(e: TouchEvent) {
  const t = e.touches.length === 1 ? e.touches[0] : undefined
  touchStart = t ? { x: t.clientX, y: t.clientY, t: e.timeStamp } : null
}

function onTouchEnd(e: TouchEvent, contents?: { window?: Window }) {
  const start = touchStart
  touchStart = null
  const t = e.changedTouches[0]
  if (!start || !t || dismissing || prefs.value.flow !== 'paginated') return
  if (contents?.window?.getSelection()?.toString()) return // selecting text
  // Taps arrive as clicks (onPageClick), so a tap turns the page once whatever the pointer.
  const direction = swipeDirection({ dx: t.clientX - start.x, dy: t.clientY - start.y, dt: e.timeStamp - start.t })
  if (direction) turn(direction)
}

/** A click or tap in the outer quarter of the page, or beside it, turns it. */
function onPageClick(e: MouseEvent, contents?: { window?: Window }) {
  if (dismissing) {
    dismissing = false
    return
  }
  if (prefs.value.flow !== 'paginated' || e.button !== 0 || e.defaultPrevented) return
  if ((e.target as Element | null)?.closest?.('a, button')) return
  const win = contents?.window ?? window
  if (win.getSelection()?.toString()) return // finishing a text selection
  // Coordinates inside the book are relative to its iframe, which is wider than the page.
  const frame = contents ? (win.frameElement as HTMLElement | null)?.getBoundingClientRect() : null
  if (contents && !frame) return
  const page = viewer.value?.getBoundingClientRect()
  if (!page) return
  const direction = tapZone((frame?.left ?? 0) + e.clientX, page.left, page.width)
  if (direction) turn(direction)
}

function turn(direction: TurnDirection) {
  if (direction === 'next') next()
  else prev()
}

function go(entry: TocEntry) {
  tocOpen.value = false
  rendition?.display(entry.href)
}

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape' && settingsOpen.value) {
    settingsOpen.value = false // from inside the book, where the popover cannot hear it
    return
  }
  if (tocOpen.value || e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return
  const target = e.target as HTMLElement | null
  if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return
  if (e.key === 'ArrowLeft' || e.key === 'PageUp') prev()
  else if (e.key === 'ArrowRight' || e.key === 'PageDown') next()
}

function onPageHide() {
  flushProgress(true)
}

onMounted(() => {
  window.addEventListener('keyup', onKey)
  window.addEventListener('pagehide', onPageHide)
})
onBeforeUnmount(() => {
  flushProgress(true)
  setThemeColor(null)
  window.removeEventListener('keyup', onKey)
  window.removeEventListener('pagehide', onPageHide)
  rendition?.destroy()
  book?.destroy()
})

function setSize(e: Event) {
  prefs.value = { ...prefs.value, size: Number((e.target as HTMLInputElement).value) }
}

function back() {
  if (window.history.state?.back) router.back()
  else router.push({ name: 'book', params: { id: id.value } })
}
</script>

<template>
  <div
    class="reader flex h-dvh flex-col"
    :style="{
      '--r-bg': theme.background,
      '--r-text': theme.text,
      '--r-muted': theme.muted,
      '--r-line': theme.line,
      '--r-accent': theme.accent,
    }"
  >
    <header class="reader-bar flex flex-wrap items-center gap-x-2 gap-y-1 px-4 py-1.5 max-sm:px-2">
      <button type="button" class="bar-btn min-w-0 max-w-[30%] !pl-1" aria-label="Back to the book" @click="back">
        <AppIcon name="chevron" :size="18" class="rotate-180" />
        <span class="truncate">{{ summary?.title ?? 'Back' }}</span>
      </button>
      <button type="button" class="bar-btn" aria-label="Contents" :disabled="!toc.length" @click="tocOpen = true">
        <AppIcon name="contents" :size="18" />
        <span class="max-sm:sr-only">Contents</span>
      </button>
      <div class="font-display min-w-0 flex-1 truncate text-center text-[14px] italic text-[var(--r-muted)] max-md:hidden">
        {{ chapter?.label ?? '' }}
      </div>
      <span class="flex-1 md:hidden" />
      <button
        v-if="isPdf"
        type="button"
        class="bar-btn"
        :aria-pressed="showPdf"
        aria-label="Compare with original PDF"
        @click="showPdf = !showPdf"
      >
        Original PDF
      </button>
      <PopoverRoot v-model:open="settingsOpen">
        <PopoverTrigger class="aa-btn font-display" aria-label="Reading settings">Aa</PopoverTrigger>
        <PopoverPortal>
          <PopoverContent
            align="end"
            :side-offset="6"
            class="anim-pop panel z-40 flex w-[280px] flex-col gap-[18px] p-[18px] text-ink"
          >
            <div>
              <label for="reader-size" class="label-caps flex justify-between">
                <span>Text size</span><span class="tabular-nums">{{ prefs.size }} px</span>
              </label>
              <div class="mt-2 flex items-center gap-2.5">
                <span aria-hidden="true" class="font-display text-[13px]">A</span>
                <input
                  id="reader-size"
                  type="range"
                  :min="MIN_SIZE"
                  :max="MAX_SIZE"
                  :value="prefs.size"
                  class="flex-1 accent-accent"
                  @input="setSize"
                />
                <span aria-hidden="true" class="font-display text-[20px]">A</span>
              </div>
            </div>
            <div>
              <div id="reader-theme" class="label-caps mb-2">Theme</div>
              <div class="grid grid-cols-3 gap-2" role="group" aria-labelledby="reader-theme">
                <button
                  v-for="t in THEMES"
                  :key="t.id"
                  type="button"
                  class="theme-btn"
                  :class="{ 'is-on': prefs.theme === t.id }"
                  :style="{ background: t.background, color: t.text }"
                  :aria-pressed="prefs.theme === t.id"
                  @click="prefs = { ...prefs, theme: t.id }"
                >
                  {{ t.label }}
                </button>
              </div>
            </div>
            <div>
              <div id="reader-layout" class="label-caps mb-2">Layout</div>
              <div class="segmented grid grid-cols-2" role="group" aria-labelledby="reader-layout">
                <button
                  type="button"
                  :aria-pressed="prefs.flow === 'paginated'"
                  @click="prefs = { ...prefs, flow: 'paginated' }"
                >
                  Pages
                </button>
                <button
                  type="button"
                  :aria-pressed="prefs.flow === 'scrolled'"
                  @click="prefs = { ...prefs, flow: 'scrolled' }"
                >
                  Scroll
                </button>
              </div>
            </div>
            <div v-if="isPdf" class="flex items-center gap-2.5 text-[14px]">
              <input id="reader-pdf" v-model="showPdf" type="checkbox" class="h-[18px] w-[18px] accent-accent" />
              <label for="reader-pdf" class="flex-1 cursor-pointer">Show original PDF side by side</label>
            </div>
          </PopoverContent>
        </PopoverPortal>
      </PopoverRoot>
    </header>

    <div class="flex min-h-0 flex-1" :class="{ 'with-pdf': showPdf }">
      <section class="epub-pane relative flex min-h-0 min-w-0 flex-1 flex-col" aria-label="EPUB">
        <div
          class="flex min-h-0 flex-1 items-stretch justify-center gap-2 px-3 pb-2 pt-8 max-sm:px-4 max-sm:pt-4"
          @pointerdown="onPressStart"
          @click="onPageClick($event)"
          @touchstart.passive="onTouchStart"
          @touchend.passive="onTouchEnd($event)"
        >
          <button
            v-if="prefs.flow === 'paginated'"
            type="button"
            class="page-btn"
            aria-label="Previous page"
            :disabled="!location || location.atStart"
            @click="dismissing || prev()"
          >
            <AppIcon name="chevron" :size="22" class="rotate-180" />
          </button>
          <div ref="viewer" class="viewer min-h-0 min-w-0 flex-[0_1_680px]" :class="{ 'opacity-0': state !== 'ready' }" />
          <button
            v-if="prefs.flow === 'paginated'"
            type="button"
            class="page-btn"
            aria-label="Next page"
            :disabled="!location || location.atEnd"
            @click="dismissing || next()"
          >
            <AppIcon name="chevron" :size="22" />
          </button>
        </div>
        <footer class="h-10 text-center text-[12px] leading-10 text-[var(--r-muted)] tabular-nums" aria-live="polite">
          {{ pageLine }}
        </footer>

        <div v-if="state === 'loading'" class="absolute inset-0 flex items-center justify-center">
          <p class="font-display text-[18px] italic text-[var(--r-muted)]">Opening the book…</p>
        </div>
        <div v-else-if="state === 'error'" class="absolute inset-0 flex flex-col items-center justify-center gap-3">
          <p class="font-display text-[20px]">{{ error }}</p>
          <RouterLink :to="{ name: 'book', params: { id } }" class="link text-[16px]">Back to the book</RouterLink>
        </div>
      </section>

      <section v-if="showPdf && isPdf" class="pdf-pane min-h-0 min-w-0 flex-1" aria-label="Original PDF">
        <iframe
          :src="`${booksApi.originalUrl(id)}?inline=true#view=FitH`"
          title="Original PDF"
          class="h-full w-full border-0"
        />
      </section>
    </div>

    <DialogRoot v-model:open="tocOpen">
      <DialogPortal>
        <DialogOverlay class="anim-fade fixed inset-0 z-40 bg-ink/25" />
        <DialogContent class="toc-drawer fixed inset-y-0 left-0 z-50 flex w-[min(340px,86vw)] flex-col text-ink focus:outline-none" aria-describedby="">
          <div class="flex items-center gap-3 px-6 pb-3 pt-5">
            <DialogTitle class="font-display flex-1 text-[22px] font-normal">Contents</DialogTitle>
            <button type="button" class="icon-btn -mr-2 !text-ink-muted" aria-label="Close" @click="tocOpen = false">
              <AppIcon name="close" />
            </button>
          </div>
          <nav class="min-h-0 flex-1 overflow-y-auto px-3 pb-6" aria-label="Table of contents">
            <button
              v-for="(entry, i) in toc"
              :key="`${i}-${entry.href}`"
              type="button"
              class="toc-item"
              :class="{ 'is-current': chapter === entry }"
              :style="{ paddingLeft: `${12 + entry.depth * 16}px` }"
              :aria-current="chapter === entry ? 'location' : undefined"
              @click="go(entry)"
            >
              <span class="toc-dot" aria-hidden="true" />
              <span class="min-w-0 flex-1">{{ entry.label }}</span>
            </button>
          </nav>
        </DialogContent>
      </DialogPortal>
    </DialogRoot>
  </div>
</template>

<style scoped>
.reader {
  /* Full screen on phones: keep the bars clear of the notch and the home indicator. */
  padding: var(--safe-top) var(--safe-right) var(--safe-bottom) var(--safe-left);
  background: var(--r-bg);
  color: var(--r-text);
  transition:
    background-color 200ms var(--ease-calm),
    color 200ms var(--ease-calm);
}
.reader-bar {
  border-bottom: 0.5px solid var(--r-line);
}
.bar-btn {
  display: inline-flex;
  min-height: 44px;
  align-items: center;
  gap: 8px;
  padding: 0 12px;
  border-radius: 2px;
  font-size: 14px;
  color: var(--r-muted);
  transition: color var(--duration-hover) var(--ease-calm);
}
.bar-btn:first-child {
  color: var(--r-text);
}
.bar-btn:hover:not(:disabled),
.bar-btn[aria-pressed='true'] {
  color: var(--r-accent);
}
.bar-btn:disabled {
  opacity: 0.45;
}
.aa-btn {
  width: 44px;
  height: 44px;
  border-radius: 2px;
  font-size: 17px;
  color: var(--r-accent);
  transition: background-color var(--duration-hover) var(--ease-calm);
}
.aa-btn:hover,
.aa-btn[data-state='open'] {
  background: color-mix(in srgb, var(--r-line) 70%, transparent);
}
.page-btn {
  display: flex;
  flex: 0 0 44px;
  align-items: center;
  justify-content: center;
  color: var(--r-muted);
  opacity: 0.7;
  transition:
    color var(--duration-hover) var(--ease-calm),
    opacity var(--duration-hover) var(--ease-calm);
}
.page-btn:hover:not(:disabled) {
  color: var(--r-accent);
  opacity: 1;
}
.page-btn:disabled {
  opacity: 0.2;
  cursor: default;
}
/* Phones: swipes and margin taps turn the page, so the text gets the arrows' width. */
@media (pointer: coarse) and (max-width: 640px) {
  .page-btn {
    display: none;
  }
}
.viewer {
  transition: opacity 200ms var(--ease-calm);
}
.with-pdf .epub-pane {
  border-right: 0.5px solid var(--r-line);
}
/* Narrow screens: the PDF takes the place of the EPUB instead of squeezing both. */
@media (max-width: 899px) {
  .with-pdf .epub-pane {
    display: none;
  }
}
.theme-btn {
  min-height: 44px;
  border-radius: 2px;
  border: 0.5px solid var(--color-line);
  font-size: 13px;
  transition: border-color var(--duration-hover) var(--ease-calm);
}
.theme-btn.is-on {
  border: 1.5px solid var(--color-accent);
}
.segmented {
  border: 0.5px solid var(--color-line-strong);
  border-radius: 2px;
  overflow: hidden;
}
.segmented button {
  min-height: 40px;
  font-size: 13px;
  color: var(--color-ink-muted);
  transition:
    background-color var(--duration-hover) var(--ease-calm),
    color var(--duration-hover) var(--ease-calm);
}
.segmented button[aria-pressed='true'] {
  background: var(--color-ink);
  color: var(--color-ground);
}
.toc-drawer {
  width: calc(min(340px, 86vw) + var(--safe-left));
  padding: var(--safe-top) 0 var(--safe-bottom) var(--safe-left);
  background: var(--color-ground-raised);
  border-right: 0.5px solid var(--color-line);
  box-shadow: 0 0 40px -12px rgb(31 27 22 / 0.4);
}
.toc-drawer[data-state='open'] {
  animation: drawer-in 220ms var(--ease-calm);
}
.toc-drawer[data-state='closed'] {
  animation: drawer-out 140ms var(--ease-calm);
}
@keyframes drawer-in {
  from {
    transform: translateX(-100%);
  }
}
@keyframes drawer-out {
  to {
    transform: translateX(-100%);
  }
}
.toc-item {
  display: flex;
  width: 100%;
  min-height: 40px;
  align-items: center;
  gap: 10px;
  padding: 6px 12px;
  border-radius: 2px;
  text-align: left;
  font-family: var(--font-display);
  font-size: 16px;
  font-size-adjust: 0.46;
  line-height: 1.3;
  color: var(--color-ink);
  transition: background-color var(--duration-hover) var(--ease-calm);
}
.toc-item:hover {
  background: var(--color-ground-sunk);
}
.toc-dot {
  width: 5px;
  height: 5px;
  flex-shrink: 0;
  border-radius: 50%;
  background: var(--color-accent);
  opacity: 0;
}
.toc-item.is-current .toc-dot {
  opacity: 1;
}
</style>
