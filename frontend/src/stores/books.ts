import { defineStore } from 'pinia'
import { computed, ref, shallowRef, watch } from 'vue'
import { booksApi, isOfflineError, type Book, type BookDetail, type BookQuery, type BulkRequest } from '@/api'
import { queryOffline } from '@/lib/offlineQuery'
import { useFoldersStore } from './folders'
import { useLibrariesStore } from './libraries'
import { useOfflineStore } from './offline'

export interface Filters {
  formats: string[]
  languages: string[]
  sent: boolean | null
}

export const emptyFilters = (): Filters => ({ formats: [], languages: [], sent: null })

/** The grid-card fields of a book detail (to refresh the grid after a change elsewhere). */
export function summaryOf(d: BookDetail): Partial<Book> {
  const {
    title,
    author,
    series,
    series_index,
    language,
    isbn,
    published_year,
    is_favorite,
    reading_progress,
    reading_cfi,
    has_cover,
    cover_color,
    cover_version,
    conversion_status,
    updated_at,
    last_sent_at,
    epub_size_bytes,
    sends,
  } = d
  return {
    title,
    author,
    series,
    series_index,
    language,
    isbn,
    published_year,
    is_favorite,
    reading_progress,
    reading_cfi,
    has_cover,
    cover_color,
    cover_version,
    conversion_status,
    updated_at,
    last_sent_at,
    epub_size_bytes,
    sends,
  }
}

/** The books grid for the active view, plus a small cache of book details. */
export const useBooksStore = defineStore('books', () => {
  const items = shallowRef<Book[]>([])
  const loading = ref(false)
  const error = ref<string | null>(null)
  const libraryId = ref<number | null>(null)
  const viewKey = ref('')
  const details = shallowRef(new Map<number, BookDetail>())
  /** Book whose cover morphs into the detail page (View Transitions). */
  const morphBookId = ref<number | null>(null)
  /** The grid lists only the books saved on this device: the server could not be reached. */
  const fromDevice = ref(false)
  const offline = useOfflineStore()
  let controller: AbortController | null = null
  let seq = 0

  const byId = computed(() => new Map(items.value.map((b) => [b.id, b])))

  /** Load books for a view. Previous results stay visible until the new ones arrive. */
  let lastLoad: [number, BookQuery, string] | null = null
  // Back online: replace the saved books with the whole library.
  watch(
    () => offline.online,
    (online) => {
      if (online && fromDevice.value && lastLoad) load(...lastLoad)
    },
  )

  async function load(libId: number, query: BookQuery, key: string) {
    lastLoad = [libId, query, key]
    controller?.abort()
    controller = new AbortController()
    const mine = ++seq
    const switching = libraryId.value !== libId || viewKey.value.split('|')[0] !== key.split('|')[0]
    libraryId.value = libId
    viewKey.value = key
    if (switching) items.value = []
    loading.value = true
    error.value = null
    try {
      const books = await booksApi.listAll(libId, query, controller.signal)
      if (mine === seq) {
        items.value = books
        fromDevice.value = false
      }
    } catch (e) {
      if (mine !== seq) return
      if (isOfflineError(e)) {
        await offline.init()
        if (mine !== seq) return
        const folders = await useFoldersStore()
          .load(libId)
          .catch(() => [])
        if (mine !== seq) return
        const saved = offline.list.filter((b) => b.library_id === libId).map((b) => b.detail as Book)
        items.value = queryOffline(saved, query, folders)
        fromDevice.value = true
      } else if ((e as Error).name !== 'AbortError') {
        error.value = (e as Error).message
      }
    } finally {
      if (mine === seq) loading.value = false
    }
  }

  function patchLocal(ids: Iterable<number>, patch: Partial<Book>) {
    const set = new Set(ids)
    items.value = items.value.map((b) => (set.has(b.id) ? { ...b, ...patch } : b))
    const next = new Map(details.value)
    for (const id of set) {
      const d = next.get(id)
      if (d) next.set(id, { ...d, ...patch })
    }
    details.value = next
    offline.patchSaved(set, patch)
  }

  function removeLocal(ids: Iterable<number>) {
    const set = new Set(ids)
    items.value = items.value.filter((b) => !set.has(b.id))
    const next = new Map(details.value)
    for (const id of set) next.delete(id)
    details.value = next
  }

  function cacheDetail(d: BookDetail) {
    const next = new Map(details.value)
    next.set(d.id, d)
    details.value = next
  }

  /** A fresh detail from the server: cache it and update the book's grid card. */
  function applyDetail(d: BookDetail) {
    cacheDetail(d)
    offline.refreshDetail(d)
    if (byId.value.has(d.id)) items.value = items.value.map((b) => (b.id === d.id ? { ...b, ...summaryOf(d) } : b))
  }

  const inflight = new Map<number, Promise<BookDetail>>()
  /** Details shown from this device while offline: fetched again once the server is back. */
  const savedDetails = new Set<number>()
  function fetchDetail(id: number, force = false): Promise<BookDetail> {
    const cached = details.value.get(id)
    if (cached && !force && !(savedDetails.has(id) && offline.online)) return Promise.resolve(cached)
    let p = inflight.get(id)
    if (!p || force) {
      p = booksApi.get(id).then(
        (d) => {
          savedDetails.delete(id)
          cacheDetail(d)
          offline.refreshDetail(d)
          return d
        },
        async (e) => {
          // Offline: the details saved with the book, when it was opened in the reader.
          if (!isOfflineError(e)) throw e
          await offline.init()
          const saved = offline.books.get(id)?.detail
          if (!saved) throw e
          if (!details.value.has(id) || savedDetails.has(id)) {
            savedDetails.add(id)
            cacheDetail(saved)
          }
          return details.value.get(id) ?? saved
        },
      )
      p.finally(() => inflight.delete(id)).catch(() => {})
      inflight.set(id, p)
    }
    return p
  }

  function prefetch(id: number) {
    if (!details.value.has(id)) fetchDetail(id).catch(() => {})
  }

  async function setFavorite(ids: number[], value: boolean) {
    const before = ids.map((id) => [id, byId.value.get(id)?.is_favorite ?? !value] as const)
    patchLocal(ids, { is_favorite: value }) // optimistic
    try {
      if (libraryId.value === null && ids.length === 1) {
        await booksApi.update(ids[0]!, { is_favorite: value })
      } else {
        const lib = libraryId.value ?? details.value.get(ids[0]!)?.library_id
        if (lib == null) throw new Error('No library')
        await booksApi.bulk(lib, { book_ids: ids, action: value ? 'favorite' : 'unfavorite' })
      }
    } catch (e) {
      for (const [id, fav] of before) patchLocal([id], { is_favorite: fav })
      throw e
    }
  }

  async function bulk(libId: number, req: BulkRequest) {
    const res = await booksApi.bulk(libId, req)
    const libraries = useLibrariesStore()
    if (req.action === 'delete') {
      removeLocal(res.affected)
      libraries.adjustCount(libId, -res.affected.length)
      libraries.adjustTrashCount(libId, res.affected.length)
    } else if (req.action === 'move') {
      patchLocal(res.affected, { folder_id: req.folder_id ?? null })
    } else if (req.action === 'copy' && req.target_library_id) {
      libraries.adjustCount(req.target_library_id, res.created.length)
    }
    return res
  }

  function upsert(book: Book) {
    if (book.library_id !== libraryId.value) return
    if (byId.value.has(book.id)) patchLocal([book.id], book)
  }

  return {
    items,
    loading,
    error,
    libraryId,
    viewKey,
    details,
    morphBookId,
    fromDevice,
    byId,
    load,
    patchLocal,
    removeLocal,
    cacheDetail,
    applyDetail,
    fetchDetail,
    prefetch,
    setFavorite,
    bulk,
    upsert,
  }
})
