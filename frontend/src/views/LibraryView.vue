<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import type { Book, BookQuery } from '@/api'
import AddBooksDialog from '@/components/AddBooksDialog.vue'
import AppIcon from '@/components/AppIcon.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import CoverGrid, { type GridSection } from '@/components/CoverGrid.vue'
import FilterMenu from '@/components/FilterMenu.vue'
import MoveCopyDialog, { type MoveCopyMode } from '@/components/MoveCopyDialog.vue'
import NavToggle from '@/components/NavToggle.vue'
import SearchControl from '@/components/SearchControl.vue'
import SelectionBar from '@/components/SelectionBar.vue'
import SendDialog from '@/components/SendDialog.vue'
import SortMenu from '@/components/SortMenu.vue'
import { useSelection } from '@/composables/useSelection'
import { plural } from '@/lib/format'
import { groupByDateAdded } from '@/lib/grouping'
import { emptyFilters, useBooksStore, type Filters } from '@/stores/books'
import { useFoldersStore } from '@/stores/folders'
import { useJobsStore } from '@/stores/jobs'
import { useLibrariesStore } from '@/stores/libraries'
import { usePrefsStore } from '@/stores/prefs'

defineOptions({ name: 'LibraryView' })

const route = useRoute()
const router = useRouter()
const libraries = useLibrariesStore()
const folders = useFoldersStore()
const books = useBooksStore()
const jobs = useJobsStore()
const prefs = usePrefsStore()

const search = ref('')
const filters = ref<Filters>(emptyFilters())

// --- Route → view ----------------------------------------------------------------------------

// This view stays alive (KeepAlive) while a book is open, and `useRoute()` is global: only follow
// routes that belong to this view, so opening a book does not reset or redirect the grid.
const OWN_ROUTES = new Set(['library', 'favorites', 'folder'])
const own = ref({ name: 'library', slug: '', folderId: null as number | null })
watch(
  () => [route.name, route.params.slug, route.params.folderId] as const,
  ([name, slug, folder]) => {
    if (!OWN_ROUTES.has(String(name))) return
    own.value = {
      name: String(name),
      slug: String(slug ?? ''),
      folderId: name === 'folder' ? Number(folder) : null,
    }
  },
  { immediate: true },
)

const library = computed(() => libraries.bySlug(own.value.slug))
const folderId = computed(() => own.value.folderId)
const favoritesOnly = computed(() => own.value.name === 'favorites')
const folderPath = computed(() =>
  library.value ? folders.pathOf(library.value.id, folderId.value) : [],
)
const title = computed(() => {
  if (favoritesOnly.value) return 'Favorites'
  return folderPath.value.at(-1)?.name ?? library.value?.name ?? ''
})

watch(
  library,
  (lib) => {
    if (!lib) {
      if (libraries.loaded) router.replace({ name: 'home' })
      return
    }
    libraries.activeSlug = lib.slug
    folders.load(lib.id).catch(() => {})
  },
  { immediate: true },
)

const query = computed<BookQuery>(() => ({
  folder_id: folderId.value,
  favorite: favoritesOnly.value ? true : undefined,
  q: search.value || undefined,
  format: filters.value.formats,
  language: filters.value.languages,
  sent: filters.value.sent ?? undefined,
  sort: prefs.view.sort,
  order: prefs.view.order,
}))

const viewKey = computed(
  () =>
    `${library.value?.id}:${own.value.name}:${folderId.value}|${JSON.stringify(query.value)}`,
)

function reload() {
  if (library.value) books.load(library.value.id, query.value, viewKey.value)
}

watch(viewKey, () => reload(), { immediate: true })

// Search and filters reset when moving between libraries/folders.
watch([() => library.value?.id, folderId, favoritesOnly], () => {
  selection.clear()
})
watch(
  () => library.value?.id,
  () => {
    search.value = ''
    filters.value = emptyFilters()
  },
)

// --- Grid data -------------------------------------------------------------------------------

const grouped = computed(() => prefs.view.grouped && prefs.view.sort === 'created_at')
const groupedSections = computed(() => (grouped.value ? groupByDateAdded(books.items) : null))
const gridBooks = computed<Book[]>(() =>
  groupedSections.value ? groupedSections.value.flatMap((s) => s.items) : books.items,
)
const gridSections = computed<GridSection[] | null>(
  () =>
    groupedSections.value?.map((s) => ({ key: s.key, label: s.label, count: s.items.length })) ??
    null,
)
const orderedIds = computed(() => gridBooks.value.map((b) => b.id))
const selection = useSelection(orderedIds)

const knownFormats = computed(() => [...new Set(books.items.map((b) => b.format))])
const knownLanguages = computed(() =>
  [...new Set(books.items.map((b) => b.language).filter((l): l is string => !!l))],
)
const filtered = computed(
  () => !!search.value || filters.value.formats.length + filters.value.languages.length > 0 || filters.value.sent !== null,
)

// --- Sticky toolbar height ---------------------------------------------------------------------

const toolbar = ref<HTMLElement | null>(null)
const toolbarHeight = ref(88)
onMounted(() => {
  if (!toolbar.value) return
  new ResizeObserver(([entry]) => {
    if (entry) toolbarHeight.value = Math.round(entry.borderBoxSize[0]?.blockSize ?? entry.contentRect.height)
  }).observe(toolbar.value)
})

// --- Actions -----------------------------------------------------------------------------------

const status = ref<string | null>(null)
let statusTimer: ReturnType<typeof setTimeout> | undefined
function announce(message: string) {
  status.value = message
  clearTimeout(statusTimer)
  statusTimer = setTimeout(() => (status.value = null), 4000)
}

function openBook(book: Book) {
  books.morphBookId = book.id
  router.push({ name: 'book', params: { id: book.id } })
}

async function toggleFavorite(book: Book) {
  try {
    await books.setFavorite([book.id], !book.is_favorite)
    if (favoritesOnly.value && book.is_favorite) books.removeLocal([book.id])
  } catch (e) {
    announce((e as Error).message)
  }
}

const allFavorite = computed(
  () => selection.ids.value.length > 0 && selection.ids.value.every((id) => books.byId.get(id)?.is_favorite),
)

async function bulkFavorite() {
  const ids = selection.ids.value
  const value = !allFavorite.value
  try {
    await books.setFavorite(ids, value)
    announce(`${value ? 'Added' : 'Removed'} ${plural(ids.length, 'book', 'books')} ${value ? 'to' : 'from'} favorites`)
    if (favoritesOnly.value && !value) books.removeLocal(ids)
  } catch (e) {
    announce((e as Error).message)
  }
}

async function bulkEnrich() {
  if (!library.value) return
  const ids = selection.ids.value
  try {
    const res = await books.bulk(library.value.id, { book_ids: ids, action: 'enrich' })
    jobs.poke()
    const queued = res.affected.length
    announce(
      queued
        ? `Looking up metadata for ${plural(queued, 'book', 'books')}; sure matches are applied on their own`
        : 'Those books are already being looked up',
    )
  } catch (e) {
    announce((e as Error).message)
  }
}

const sendState = ref({ open: false, ids: [] as number[] })
const sendBooks = computed(() =>
  sendState.value.ids.map((id) => books.byId.get(id)).filter((b): b is Book => !!b),
)
function openSend(ids: number[]) {
  sendState.value = { open: true, ids }
}

const moveCopy = ref({ open: false, mode: 'move' as MoveCopyMode, ids: [] as number[] })
function openMoveCopy(mode: MoveCopyMode) {
  moveCopy.value = { open: true, mode, ids: selection.ids.value }
}
function afterMoveCopy(message: string) {
  announce(message)
  if (library.value) folders.load(library.value.id).catch(() => {})
  if (moveCopy.value.mode === 'move' && folderId.value !== null) reload()
}

const confirmDelete = ref(false)
const deleteIds = ref<number[]>([])
function askDelete() {
  deleteIds.value = selection.ids.value
  confirmDelete.value = true
}
async function doDelete() {
  if (!library.value) return
  const res = await books.bulk(library.value.id, { book_ids: deleteIds.value, action: 'delete' })
  selection.clear()
  announce(`Moved ${plural(res.affected.length, 'book', 'books')} to trash`)
  folders.load(library.value.id).catch(() => {})
}

// --- Add books (dialog + drop anywhere) --------------------------------------------------------

const addOpen = ref(false)
const pendingFiles = ref<File[]>([])
const dropping = ref(false)
let dragDepth = 0

function openAdd(files: File[] = []) {
  pendingFiles.value = files
  addOpen.value = true
}

let refreshTimer: ReturnType<typeof setTimeout> | undefined
function onBookAdded() {
  clearTimeout(refreshTimer)
  refreshTimer = setTimeout(() => {
    reload()
    if (library.value) folders.load(library.value.id).catch(() => {})
  }, 250)
}

function hasFiles(e: DragEvent) {
  return !!e.dataTransfer && [...e.dataTransfer.types].includes('Files')
}
function onDragEnter(e: DragEvent) {
  if (!hasFiles(e) || addOpen.value) return
  dragDepth++
  dropping.value = true
}
function onDragLeave(e: DragEvent) {
  if (!hasFiles(e)) return
  dragDepth = Math.max(0, dragDepth - 1)
  if (!dragDepth) dropping.value = false
}
function onDrop(e: DragEvent) {
  dragDepth = 0
  dropping.value = false
  const files = e.dataTransfer ? [...e.dataTransfer.files] : []
  if (files.length) openAdd(files)
}

// Books added in the background (a clip or a download started elsewhere) reload the grid; while
// a book is open this view is kept alive but hidden, so it reloads when shown again.
let shown = true
let stale = false
watch(
  () => jobs.booksAdded,
  () => {
    libraries.refresh().catch(() => {})
    if (shown) onBookAdded()
    else stale = true
  },
)
// Back in the installed app after a while: the server may have more than we show.
let hiddenAt = 0
function onVisibility() {
  if (document.hidden) hiddenAt = Date.now()
  else if (shown && hiddenAt && Date.now() - hiddenAt > 30_000) onBookAdded()
}
onMounted(() => document.addEventListener('visibilitychange', onVisibility))
onBeforeUnmount(() => document.removeEventListener('visibilitychange', onVisibility))

onActivated(() => {
  shown = true
  if (library.value) libraries.activeSlug = library.value.slug
  if (stale) {
    stale = false
    onBookAdded()
  }
})
onDeactivated(() => (shown = false))
</script>

<template>
  <div
    class="library-view relative min-h-screen px-14 pb-32 max-md:px-4"
    @dragenter.prevent="onDragEnter"
    @dragover.prevent
    @dragleave="onDragLeave"
    @drop.prevent="onDrop"
  >
    <header
      ref="toolbar"
      class="sticky top-0 z-20 -mx-14 flex flex-wrap items-end gap-x-6 gap-y-2 max-sm:gap-x-2 bg-ground px-14 pb-4 pt-7 max-md:-mx-4 max-md:px-4 max-md:pt-4"
    >
      <NavToggle class="mb-1.5 self-end" />
      <div class="min-w-0 flex-1">
        <nav v-if="folderPath.length > 0 && library" class="mb-1.5 flex gap-2 text-[13px] text-ink-muted" aria-label="Breadcrumb">
          <RouterLink :to="{ name: 'library', params: { slug: library.slug } }" class="hover:text-ink">
            {{ library.name }}
          </RouterLink>
          <template v-for="f in folderPath.slice(0, -1)" :key="f.id">
            <span aria-hidden="true">/</span>
            <RouterLink :to="{ name: 'folder', params: { slug: library.slug, folderId: f.id } }" class="hover:text-ink">
              {{ f.name }}
            </RouterLink>
          </template>
        </nav>
        <div class="flex items-baseline gap-3">
          <h1 class="page-title font-display truncate text-[40px] leading-[1.1] text-ink max-sm:text-[30px]">{{ title }}</h1>
          <span class="whitespace-nowrap text-[13px] tabular-nums text-ink-muted max-sm:hidden">
            {{ books.loading && !books.items.length ? '' : plural(books.items.length, 'book', 'books') }}
          </span>
        </div>
      </div>
      <div class="flex items-center gap-1 pb-1 max-sm:gap-0">
        <SearchControl v-model="search" :loading="books.loading" />
        <FilterMenu v-model="filters" :formats="knownFormats" :languages="knownLanguages" />
        <SortMenu />
        <button type="button" class="btn btn-primary ml-3 max-sm:px-3" aria-label="Add books" @click="openAdd()">
          <AppIcon name="plus" :size="16" /><span class="max-sm:hidden">Add books</span>
        </button>
      </div>
    </header>

    <p v-if="books.error" class="pt-8 text-[14px] text-danger">{{ books.error }}</p>
    <p v-else-if="books.fromDevice && gridBooks.length" class="offline-note pt-5 text-[14px] text-ink-muted" role="status">
      Offline: showing the books saved on this device.
    </p>

    <div class="pt-6">
      <CoverGrid
        v-if="gridBooks.length"
        :books="gridBooks"
        :sections="gridSections"
        :selection="selection"
        :sticky-top="toolbarHeight"
        :morph-book-id="books.morphBookId"
        @open="openBook"
        @favorite="toggleFavorite"
        @read="(b: Book) => router.push({ name: 'reader', params: { id: b.id } })"
        @send="(b: Book) => openSend([b.id])"
        @hover="books.prefetch($event.id)"
      />
      <div v-else-if="!books.loading" class="empty mx-auto max-w-md pt-[12vh] text-center">
        <template v-if="books.fromDevice && !filtered">
          <p class="font-display text-[26px] text-ink">You are offline</p>
          <p class="mt-2 text-[14px] text-ink-muted">
            None of the books here are saved on this device. Every book you open in the reader is saved
            for reading offline.
          </p>
        </template>
        <template v-else-if="filtered">
          <p class="font-display text-[26px] text-ink">Nothing matches{{ search ? ` “${search}”` : '' }}</p>
          <p class="mt-2 text-[14px] text-ink-muted">Try fewer words or clear the filters.</p>
        </template>
        <template v-else-if="favoritesOnly">
          <p class="font-display text-[26px] text-ink">No favorites yet</p>
          <p class="mt-2 text-[14px] text-ink-muted">Hover a cover and tap the heart to keep it here.</p>
        </template>
        <template v-else>
          <p class="font-display text-[28px] text-ink">An empty shelf</p>
          <p class="mt-2 text-[14px] text-ink-muted">Drop ebooks anywhere on this page, or</p>
          <button type="button" class="btn btn-primary mt-5" @click="openAdd()">Add books</button>
        </template>
      </div>
    </div>

    <Transition name="drop">
      <div v-if="dropping" class="drop-overlay pointer-events-none fixed inset-0 z-30 flex items-center justify-center">
        <div class="panel px-10 py-8 text-center">
          <div class="font-display text-[24px]">Drop to add to {{ library?.name }}</div>
          <div v-if="folderPath.length" class="mt-1 text-[13px] text-ink-muted">into {{ title }}</div>
        </div>
      </div>
    </Transition>

    <SelectionBar
      :count="selection.count.value"
      :all-favorite="allFavorite"
      :can-copy="libraries.items.length > 1"
      @send="openSend(selection.ids.value)"
      @move="openMoveCopy('move')"
      @copy="openMoveCopy('copy')"
      @favorite="bulkFavorite"
      @enrich="bulkEnrich"
      @delete="askDelete"
      @clear="selection.clear()"
    />

    <Transition name="toast">
      <p
        v-if="status"
        class="toast fixed z-30 rounded-[2px] bg-ink px-3.5 py-2 text-[13px] text-ground"
        :class="{ 'is-raised': selection.active.value }"
        role="status"
      >
        {{ status }}
      </p>
    </Transition>

    <template v-if="library">
      <AddBooksDialog
        v-model:open="addOpen"
        :library-id="library.id"
        :folder-id="folderId"
        :pending="pendingFiles"
        @added="onBookAdded"
        @clipped="onBookAdded"
      />
      <SendDialog v-model:open="sendState.open" :books="sendBooks" :library-id="library.id" @sent="announce" />
      <MoveCopyDialog
        v-model:open="moveCopy.open"
        :library-id="library.id"
        :book-ids="moveCopy.ids"
        :initial-mode="moveCopy.mode"
        @done="afterMoveCopy"
      />
      <ConfirmDialog
        v-model:open="confirmDelete"
        :title="`Move ${plural(deleteIds.length, 'book', 'books')} to trash?`"
        message="They stay in Trash for 14 days before permanent removal. You can restore them any time before then."
        confirm-label="Move to trash"
        danger
        :action="doDelete"
      />
    </template>
  </div>
</template>

<style scoped>
@media (max-width: 767px) {
  header {
    --gutter: 16px;
  }
}
.page-title {
  position: relative;
  padding-bottom: 6px;
}
.page-title::after {
  content: '';
  position: absolute;
  left: 0;
  bottom: 0;
  width: 40px;
  height: 1px;
  background: var(--color-accent);
}
header::after {
  content: '';
  position: absolute;
  left: var(--gutter, 56px);
  right: var(--gutter, 56px);
  bottom: 0;
  height: 0.5px;
  background: var(--color-line);
}
.drop-overlay {
  background: color-mix(in srgb, var(--color-ground) 70%, transparent);
}
.drop-enter-active,
.toast-enter-active {
  transition:
    opacity 200ms var(--ease-calm),
    transform 200ms var(--ease-calm);
}
.drop-leave-active,
.toast-leave-active {
  transition:
    opacity 120ms var(--ease-calm),
    transform 120ms var(--ease-calm);
}
.drop-enter-from,
.drop-leave-to {
  opacity: 0;
}
.toast {
  bottom: calc(1.75rem + var(--safe-bottom));
  left: calc(var(--sidebar-w) + var(--safe-left) + 16px);
  margin-left: min(40px, 3vw);
  transition: transform 200ms var(--ease-calm);
}
.toast.is-raised {
  transform: translateY(-60px);
}
.toast-enter-from,
.toast-leave-to {
  opacity: 0;
  transform: translateY(8px);
}
</style>
