// Books saved on this device for offline reading (SPEC §3.9), in IndexedDB:
//   books     book id → OfflineBook (the book's detail as last seen, and its EPUB's ETag)
//   files     `<id>:epub` / `<id>:cover` → Blob
//   snapshots name → JSON (last-known auth status, libraries, folders) to start the app offline
//   progress  book id → reading position not yet confirmed by the server
// IndexedDB works in every context the app runs in (unlike the Cache API, which needs HTTPS);
// every call may still fail (private mode, storage full), so callers treat failures as misses.

import type { BookDetail } from '@/api/types'

export interface OfflineBook {
  id: number
  library_id: number
  /** The book's detail when it was last saved or opened (progress kept up to date locally). */
  detail: BookDetail
  /** ETag of the saved EPUB, sent as If-None-Match to check it is still current. */
  etag: string | null
  /** `cover_version` of the saved cover, or null when there is none. */
  cover_version: string | null
  /** Bytes of the EPUB and of the cover on this device. */
  epub_bytes: number
  cover_bytes: number
  saved_at: string
}

export interface PendingProgress {
  book_id: number
  progress: number | null
  cfi: string | null
  /** When it was read (ms since epoch): the newest wins. */
  at: number
}

const DB_NAME = 'alexandria-offline'
const DB_VERSION = 1
const STORES = ['books', 'files', 'snapshots', 'progress'] as const
type StoreName = (typeof STORES)[number]

let dbPromise: Promise<IDBDatabase> | null = null

function openDb(): Promise<IDBDatabase> {
  if (typeof indexedDB === 'undefined') return Promise.reject(new Error('IndexedDB unavailable'))
  if (!dbPromise) {
    dbPromise = new Promise<IDBDatabase>((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, DB_VERSION)
      req.onupgradeneeded = () => {
        const db = req.result
        for (const name of STORES) if (!db.objectStoreNames.contains(name)) db.createObjectStore(name)
      }
      req.onsuccess = () => {
        const db = req.result
        // Another tab upgraded the schema: let it, and reopen on the next call.
        db.onversionchange = () => {
          db.close()
          dbPromise = null
        }
        resolve(db)
      }
      req.onerror = () => reject(req.error)
      req.onblocked = () => reject(new Error('IndexedDB blocked'))
    })
    dbPromise.catch(() => (dbPromise = null))
  }
  return dbPromise
}

function done<T>(req: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}

async function tx<T>(
  names: StoreName | StoreName[],
  mode: IDBTransactionMode,
  body: (stores: Record<StoreName, IDBObjectStore>) => Promise<T> | T,
): Promise<T> {
  const db = await openDb()
  const t = db.transaction(names, mode)
  const stores = {} as Record<StoreName, IDBObjectStore>
  for (const name of Array.isArray(names) ? names : [names]) stores[name] = t.objectStore(name)
  const finished = new Promise<void>((resolve, reject) => {
    t.oncomplete = () => resolve()
    t.onerror = () => reject(t.error)
    t.onabort = () => reject(t.error ?? new Error('Transaction aborted'))
  })
  finished.catch(() => {}) // reported below, or by `body` throwing
  let result: T
  try {
    result = await body(stores)
  } catch (e) {
    try {
      t.abort()
    } catch {
      /* already finished */
    }
    throw e
  }
  await finished
  return result
}

const epubKey = (id: number) => `${id}:epub`
const coverKey = (id: number) => `${id}:cover`

export const offlineDb = {
  listBooks: () => tx('books', 'readonly', (s) => done(s.books.getAll() as IDBRequest<OfflineBook[]>)),

  getBook: (id: number) =>
    tx('books', 'readonly', (s) => done(s.books.get(id) as IDBRequest<OfflineBook | undefined>)),

  getEpub: (id: number) =>
    tx('files', 'readonly', (s) => done(s.files.get(epubKey(id)) as IDBRequest<Blob | undefined>)),

  getCover: (id: number) =>
    tx('files', 'readonly', (s) => done(s.files.get(coverKey(id)) as IDBRequest<Blob | undefined>)),

  /** Save (or replace) a book; `epub` / `cover` left undefined keep what is stored. */
  putBook: (book: OfflineBook, files: { epub?: Blob; cover?: Blob | null }) =>
    tx(['books', 'files'], 'readwrite', async (s) => {
      if (files.epub) s.files.put(files.epub, epubKey(book.id))
      if (files.cover) s.files.put(files.cover, coverKey(book.id))
      else if (files.cover === null) s.files.delete(coverKey(book.id))
      await done(s.books.put(book, book.id))
    }),

  /** Update the stored detail only (metadata or progress changed). */
  patchDetail: (id: number, patch: Partial<BookDetail>) =>
    tx('books', 'readwrite', async (s) => {
      const book = (await done(s.books.get(id))) as OfflineBook | undefined
      if (!book) return
      await done(s.books.put({ ...book, detail: { ...book.detail, ...patch } }, id))
    }),

  removeBook: (id: number) =>
    tx(['books', 'files'], 'readwrite', (s) => {
      s.books.delete(id)
      s.files.delete(epubKey(id))
      s.files.delete(coverKey(id))
    }),

  clearBooks: () =>
    tx(['books', 'files'], 'readwrite', (s) => {
      s.books.clear()
      s.files.clear()
    }),

  getSnapshot: <T>(name: string) =>
    tx('snapshots', 'readonly', (s) => done(s.snapshots.get(name) as IDBRequest<T | undefined>)),

  putSnapshot: (name: string, value: unknown) =>
    tx('snapshots', 'readwrite', (s) => done(s.snapshots.put(value, name))).then(() => undefined),

  deleteSnapshot: (name: string) =>
    tx('snapshots', 'readwrite', (s) => done(s.snapshots.delete(name))).then(() => undefined),

  listProgress: () =>
    tx('progress', 'readonly', (s) => done(s.progress.getAll() as IDBRequest<PendingProgress[]>)),

  getProgress: (id: number) =>
    tx('progress', 'readonly', (s) => done(s.progress.get(id) as IDBRequest<PendingProgress | undefined>)),

  putProgress: (p: PendingProgress) =>
    tx('progress', 'readwrite', (s) => done(s.progress.put(p, p.book_id))).then(() => undefined),

  /** Drop a pending position once the server has it, unless a newer one was read meanwhile. */
  ackProgress: (id: number, at: number) =>
    tx('progress', 'readwrite', async (s) => {
      const current = (await done(s.progress.get(id))) as PendingProgress | undefined
      if (current && current.at <= at) await done(s.progress.delete(id))
    }),
}
