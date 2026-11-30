<script setup lang="ts">
// Per-library Trash: soft-deleted books kept for 14 days before automatic cleanup.
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { booksApi, type Book } from '@/api'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import NavToggle from '@/components/NavToggle.vue'
import { formatRelative, plural } from '@/lib/format'
import { useFoldersStore } from '@/stores/folders'
import { useLibrariesStore } from '@/stores/libraries'

const route = useRoute()
const libraries = useLibrariesStore()
const folders = useFoldersStore()

const slug = computed(() => String(route.params.slug ?? ''))
const library = computed(() => libraries.bySlug(slug.value))

const items = ref<Book[]>([])
const total = ref(0)
const retentionDays = ref(14)
const loading = ref(false)
const error = ref<string | null>(null)
const notice = ref<string | null>(null)
const busy = ref(new Set<number>())

let noticeTimer: number | null = null
function announce(message: string) {
  notice.value = message
  if (noticeTimer) window.clearTimeout(noticeTimer)
  noticeTimer = window.setTimeout(() => (notice.value = null), 3600)
}

let controller: AbortController | null = null
async function load() {
  const lib = library.value
  if (!lib) return
  libraries.activeSlug = lib.slug
  controller?.abort()
  controller = new AbortController()
  loading.value = true
  error.value = null
  try {
    const page = await booksApi.listTrash(lib.id, 1, 200, controller.signal)
    items.value = page.items
    total.value = page.total
    retentionDays.value = page.retention_days
  } catch (e) {
    if ((e as Error).name !== 'AbortError') error.value = (e as Error).message
  } finally {
    loading.value = false
  }
}

watch(
  () => library.value?.id,
  (id) => {
    if (id != null) load()
  },
  { immediate: true },
)

function daysRemaining(deletedAt: string | null): string {
  if (!deletedAt) return ''
  const deletedMs = new Date(deletedAt).getTime()
  const expiresMs = deletedMs + retentionDays.value * 86_400_000
  const remainingMs = expiresMs - Date.now()
  if (remainingMs <= 0) return 'Removing soon'
  const days = Math.ceil(remainingMs / 86_400_000)
  return `${plural(days, 'day', 'days')} left`
}

async function restore(book: Book) {
  if (!library.value) return
  busy.value = new Set([...busy.value, book.id])
  error.value = null
  try {
    await booksApi.restore(book.id)
    items.value = items.value.filter((b) => b.id !== book.id)
    total.value = Math.max(0, total.value - 1)
    libraries.adjustCount(library.value.id, 1)
    libraries.adjustTrashCount(library.value.id, -1)
    folders.load(library.value.id).catch(() => {})
    announce(`Restored ${book.title}`)
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    const next = new Set(busy.value)
    next.delete(book.id)
    busy.value = next
  }
}

const purging = ref<Book | null>(null)
const purgeOpen = computed({
  get: () => purging.value !== null,
  set: (v) => {
    if (!v) purging.value = null
  },
})

async function doPurge() {
  const book = purging.value
  const lib = library.value
  if (!book || !lib) return
  await booksApi.remove(book.id, true)
  items.value = items.value.filter((b) => b.id !== book.id)
  total.value = Math.max(0, total.value - 1)
  libraries.adjustTrashCount(lib.id, -1)
  announce(`Permanently deleted ${book.title}`)
}

const emptyOpen = ref(false)
async function doEmpty() {
  const lib = library.value
  if (!lib) return
  const res = await booksApi.emptyTrash(lib.id)
  items.value = []
  total.value = 0
  libraries.adjustTrashCount(lib.id, -res.purged)
  announce(`Permanently deleted ${plural(res.purged, 'book', 'books')}`)
}
</script>

<template>
  <div class="mx-auto max-w-4xl px-5 pb-16 pt-7 md:px-10 md:pt-10">
    <header class="mb-6 flex flex-wrap items-end justify-between gap-4 border-b border-accent pb-3">
      <div class="flex items-center gap-3">
        <NavToggle />
        <div>
          <h1 class="font-display text-[32px] leading-none text-ink">Trash</h1>
          <p class="mt-1.5 text-[13px] text-ink-muted">
            Deleted books stay here for {{ plural(retentionDays, 'day', 'days') }} before permanent
            removal.
          </p>
        </div>
      </div>
      <button
        v-if="items.length > 0"
        type="button"
        class="btn btn-secondary text-danger"
        @click="emptyOpen = true"
      >
        Empty trash
      </button>
    </header>

    <p v-if="error" role="alert" class="mb-4 text-[13px] text-danger">{{ error }}</p>
    <p v-if="notice" role="status" class="mb-4 text-[13px] text-ink-muted">{{ notice }}</p>

    <div v-if="loading && !items.length" class="py-12 text-[14px] text-ink-muted">Loading…</div>

    <div v-else-if="!items.length" class="py-16 text-center">
      <p class="font-display text-[22px] text-ink">Trash is empty</p>
      <p class="mt-1 text-[13px] text-ink-muted">
        Books you delete from {{ library?.name ?? 'this library' }} will appear here for
        {{ plural(retentionDays, 'day', 'days') }}.
      </p>
    </div>

    <ul v-else class="divide-y divide-line">
      <li
        v-for="book in items"
        :key="book.id"
        class="flex flex-wrap items-center gap-4 py-3.5 sm:flex-nowrap"
      >
        <div
          class="h-[60px] w-[40px] shrink-0 overflow-hidden rounded-[2px] border border-line bg-ground-sunk"
          :style="book.cover_color ? { backgroundColor: book.cover_color } : undefined"
        >
          <img
            v-if="book.has_cover"
            :src="booksApi.coverUrl(book.id, book.cover_version)"
            alt=""
            loading="lazy"
            decoding="async"
            class="h-full w-full object-cover"
          />
        </div>

        <div class="min-w-0 flex-1">
          <div class="truncate font-display text-[19px] leading-snug text-ink">
            {{ book.title }}
          </div>
          <div class="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px] text-ink-muted">
            <span v-if="book.author" class="truncate">{{ book.author }}</span>
            <span v-if="book.author" aria-hidden="true">·</span>
            <span class="uppercase">{{ book.format }}</span>
            <span v-if="book.deleted_at" aria-hidden="true">·</span>
            <span v-if="book.deleted_at">Deleted {{ formatRelative(book.deleted_at) }}</span>
            <span v-if="book.deleted_at" aria-hidden="true">·</span>
            <span v-if="book.deleted_at" class="text-ink">{{ daysRemaining(book.deleted_at) }}</span>
          </div>
        </div>

        <div class="flex shrink-0 items-center gap-2">
          <button
            type="button"
            class="btn btn-secondary"
            :disabled="busy.has(book.id)"
            @click="restore(book)"
          >
            {{ busy.has(book.id) ? 'Restoring…' : 'Restore' }}
          </button>
          <button
            type="button"
            class="btn btn-secondary text-danger"
            :disabled="busy.has(book.id)"
            @click="purging = book"
          >
            Delete forever
          </button>
        </div>
      </li>
    </ul>

    <ConfirmDialog
      v-model:open="purgeOpen"
      :title="`Delete ${purging?.title ?? 'this book'} permanently?`"
      message="This cannot be undone. Files still used by another library are kept; otherwise they are deleted from disk."
      confirm-label="Delete forever"
      danger
      :action="doPurge"
    />

    <ConfirmDialog
      v-model:open="emptyOpen"
      :title="`Empty trash (${plural(total, 'book', 'books')})?`"
      message="All books in this library's trash will be permanently deleted. Files still used by another library are kept; the rest are deleted from disk."
      confirm-label="Empty trash"
      danger
      :action="doEmpty"
    />
  </div>
</template>
