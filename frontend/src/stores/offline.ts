import { defineStore } from 'pinia'
import { computed, ref, shallowRef } from 'vue'
import {
  apiFetch,
  authApi,
  booksApi,
  isOfflineError,
  isServerReachable,
  onConnectivity,
  type ApiError,
  type Book,
  type BookDetail,
} from '@/api'
import { offlineDb, type OfflineBook } from '@/lib/offlineDb'

/** How often to look for the server again while offline. */
const PROBE_MS = 20_000

export interface OpenedEpub {
  data: ArrayBuffer
  /** The book came from this device because the server could not be reached. */
  fromDevice: boolean
}

/**
 * Offline reading (SPEC §3.9): every book opened in the reader is saved on this device with its
 * cover and details, so the installed app can list and read it without the server. Reading
 * positions are kept on the device first and sent to the server when it can be reached.
 */
export const useOfflineStore = defineStore('offline', () => {
  const online = ref(isServerReachable())
  const books = shallowRef(new Map<number, OfflineBook>())
  const coverUrls = shallowRef(new Map<number, string>())
  const loaded = ref(false)
  let initPromise: Promise<void> | null = null
  let probeTimer: ReturnType<typeof setInterval> | undefined
  let syncing: Promise<void> | null = null

  const list = computed(() => [...books.value.values()])
  const totalBytes = computed(() => list.value.reduce((sum, b) => sum + b.epub_bytes + b.cover_bytes, 0))

  function has(id: number): boolean {
    return books.value.has(id)
  }

  function setBook(book: OfflineBook | null, id: number) {
    const next = new Map(books.value)
    if (book) next.set(id, book)
    else next.delete(id)
    books.value = next
  }

  function setCover(id: number, blob: Blob | null | undefined) {
    const next = new Map(coverUrls.value)
    const old = next.get(id)
    if (old) URL.revokeObjectURL(old)
    if (blob) next.set(id, URL.createObjectURL(blob))
    else next.delete(id)
    coverUrls.value = next
  }

  /** The saved cover for this version of it, if any (shown instead of the network copy). */
  function coverUrl(id: number, version: string | null | undefined): string | null {
    const book = books.value.get(id)
    if (!book || book.cover_version !== (version ?? null)) return null
    return coverUrls.value.get(id) ?? null
  }

  // --- Connectivity ------------------------------------------------------------------------------

  function setOnline(value: boolean) {
    online.value = value
    clearInterval(probeTimer)
    probeTimer = undefined
    if (value) {
      syncProgress().catch(() => {})
    } else {
      probeTimer = setInterval(probe, PROBE_MS)
    }
  }

  /** Any answer from the server counts: `apiFetch` reports it. */
  function probe() {
    authApi.status().catch(() => {})
  }

  function init(): Promise<void> {
    if (!initPromise) {
      onConnectivity(setOnline)
      if (typeof window !== 'undefined') {
        window.addEventListener('online', probe)
        window.addEventListener('offline', () => probe())
        document.addEventListener('visibilitychange', () => {
          if (document.visibilityState === 'visible' && !online.value) probe()
        })
      }
      if (!online.value) setOnline(false)
      initPromise = (async () => {
        try {
          const saved = await offlineDb.listBooks()
          books.value = new Map(saved.map((b) => [b.id, b]))
          await Promise.all(
            saved.map(async (b) => {
              if (b.cover_version !== null) setCover(b.id, await offlineDb.getCover(b.id).catch(() => undefined))
            }),
          )
        } catch {
          /* no IndexedDB: nothing saved, nothing to show */
        }
        loaded.value = true
        if (online.value) syncProgress().catch(() => {})
      })()
    }
    return initPromise
  }

  // --- Saving books --------------------------------------------------------------------------------

  async function fetchCover(detail: BookDetail, stored: OfflineBook | undefined): Promise<Blob | null | undefined> {
    if (!detail.has_cover) return null
    if (stored && stored.cover_version === detail.cover_version && coverUrls.value.has(detail.id)) return undefined
    try {
      const res = await apiFetch(booksApi.coverUrl(detail.id, detail.cover_version))
      return res.ok ? await res.blob() : undefined
    } catch {
      return undefined
    }
  }

  /**
   * The book's EPUB for the reader: the saved copy when the server confirms it is current (or
   * cannot be reached), otherwise downloaded and saved for offline reading.
   */
  async function openEpub(id: number, detail: BookDetail | null): Promise<OpenedEpub> {
    await init()
    const stored = await offlineDb.getBook(id).catch(() => undefined)
    const storedEpub = stored ? await offlineDb.getEpub(id).catch(() => undefined) : undefined
    const headers: Record<string, string> = {}
    if (storedEpub && stored?.etag) headers['If-None-Match'] = stored.etag

    let res: Response
    try {
      res = await apiFetch(booksApi.epubUrl(id), { headers, cache: 'no-store' })
    } catch (e) {
      if (isOfflineError(e) && storedEpub) return { data: await storedEpub.arrayBuffer(), fromDevice: true }
      if (isOfflineError(e)) {
        throw new Error('This book is not saved on this device. Open it once while online to read it offline.')
      }
      throw e
    }

    if (res.status === 304 && storedEpub && stored) {
      if (detail) await save(detail, stored, { etag: stored.etag })
      return { data: await storedEpub.arrayBuffer(), fromDevice: false }
    }
    if (!res.ok) {
      throw new Error(res.status === 404 ? 'This book has no EPUB yet.' : `Could not open the EPUB (${res.status})`)
    }
    const blob = await res.blob()
    const data = await blob.arrayBuffer()
    if (detail) {
      save(detail, stored, { etag: res.headers.get('etag'), epub: blob }).catch(() => {})
    }
    return { data, fromDevice: false }
  }

  async function save(
    detail: BookDetail,
    stored: OfflineBook | undefined,
    { etag, epub }: { etag: string | null; epub?: Blob },
  ) {
    const cover = await fetchCover(detail, stored)
    // A newer position read on this device and not yet on the server stays.
    const pending = await offlineDb.getProgress(detail.id).catch(() => undefined)
    const kept = pending ? { ...detail, reading_progress: pending.progress, reading_cfi: pending.cfi } : detail
    const book: OfflineBook = {
      id: detail.id,
      library_id: detail.library_id,
      detail: kept,
      etag,
      cover_version: cover === undefined ? (stored?.cover_version ?? null) : cover ? detail.cover_version : null,
      epub_bytes: epub ? epub.size : (stored?.epub_bytes ?? 0),
      cover_bytes: cover === undefined ? (stored?.cover_bytes ?? 0) : (cover?.size ?? 0),
      saved_at: epub || !stored ? new Date().toISOString() : stored.saved_at,
    }
    await offlineDb.putBook(book, { epub, cover })
    setBook(book, book.id)
    if (cover !== undefined) setCover(book.id, cover)
    if (epub && !stored) requestPersistence()
  }

  /** Ask the browser not to evict saved books under storage pressure (best effort). */
  function requestPersistence() {
    navigator.storage?.persist?.().catch(() => false)
  }

  /** Keep a saved book's details current after they were loaded or changed online. */
  function refreshDetail(detail: BookDetail) {
    const stored = books.value.get(detail.id)
    if (!stored) return
    offlineDb.getProgress(detail.id).then(
      (pending) => {
        const kept = pending ? { ...detail, reading_progress: pending.progress, reading_cfi: pending.cfi } : detail
        setBook({ ...stored, library_id: detail.library_id, detail: kept }, detail.id)
        offlineDb.patchDetail(detail.id, kept).catch(() => {})
      },
      () => {},
    )
  }

  function patchSaved(ids: Iterable<number>, patch: Partial<Book>) {
    for (const id of ids) {
      const stored = books.value.get(id)
      if (!stored) continue
      setBook({ ...stored, detail: { ...stored.detail, ...patch } }, id)
      offlineDb.patchDetail(id, patch).catch(() => {})
    }
  }

  async function remove(id: number) {
    await offlineDb.removeBook(id)
    setBook(null, id)
    setCover(id, null)
  }

  async function clear() {
    await offlineDb.clearBooks()
    for (const id of books.value.keys()) setCover(id, null)
    books.value = new Map()
  }

  // --- Reading positions ---------------------------------------------------------------------------

  /** Keep the position on this device, then send it (it stays queued until the server has it). */
  async function recordProgress(bookId: number, progress: number | null, cfi: string | null, keepalive = false) {
    const at = Date.now()
    patchSaved([bookId], { reading_progress: progress, reading_cfi: cfi })
    const queued = offlineDb.putProgress({ book_id: bookId, progress, cfi, at }).catch(() => {})
    if (!online.value) return
    try {
      await booksApi.setProgress(bookId, { progress, cfi }, keepalive)
      await queued
      await offlineDb.ackProgress(bookId, at)
    } catch {
      /* offline (reported by apiFetch) or refused: the queued position is retried later */
    }
  }

  /** A position read on this device that the server does not have yet. */
  async function pendingProgress(bookId: number) {
    return offlineDb.getProgress(bookId).catch(() => undefined)
  }

  /** Send every position read while offline (newest per book). */
  function syncProgress(): Promise<void> {
    if (!syncing) {
      syncing = (async () => {
        const pending = await offlineDb.listProgress().catch(() => [])
        for (const p of pending) {
          try {
            await booksApi.setProgress(p.book_id, { progress: p.progress, cfi: p.cfi })
            await offlineDb.ackProgress(p.book_id, p.at)
          } catch (e) {
            // The book is gone from the server, or the position is invalid: nothing to sync it to.
            // Anything else (offline, signed out, server error) keeps it for the next attempt.
            const status = (e as ApiError).status
            if (status === 404 || status === 422) await offlineDb.ackProgress(p.book_id, p.at).catch(() => {})
            else break
          }
        }
      })().finally(() => (syncing = null))
    }
    return syncing
  }

  return {
    online,
    books,
    list,
    loaded,
    totalBytes,
    init,
    has,
    coverUrl,
    openEpub,
    refreshDetail,
    patchSaved,
    remove,
    clear,
    recordProgress,
    pendingProgress,
    syncProgress,
    probe,
  }
})
