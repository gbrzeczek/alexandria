// The library grid while offline: the books saved on this device, filtered and sorted like the
// server's listing (backend services/books.list_books) as far as the saved data allows.

import type { Book, BookQuery, Folder } from '@/api/types'

/** Lower-case, without diacritics (ł has none to strip, so it is mapped by hand). */
export function fold(text: string): string {
  return text
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/ł/g, 'l')
    .replace(/Ł/g, 'L')
    .toLowerCase()
}

/** Every word of the query starts a word of the title, author, series or ISBN. */
export function matchesSearch(book: Book, q: string): boolean {
  const words = fold(q).split(/[^\p{L}\p{N}]+/u).filter(Boolean)
  if (!words.length) return true
  const haystack = fold([book.title, book.author, book.series, book.isbn].filter(Boolean).join(' '))
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean)
  return words.every((w) => haystack.some((h) => h.startsWith(w)))
}

/** The folder and every folder below it. */
export function subtreeIds(folders: Folder[], rootId: number): Set<number> {
  const ids = new Set([rootId])
  let grew = true
  while (grew) {
    grew = false
    for (const f of folders) {
      if (f.parent_id !== null && ids.has(f.parent_id) && !ids.has(f.id)) {
        ids.add(f.id)
        grew = true
      }
    }
  }
  return ids
}

const collator = new Intl.Collator('pl', { sensitivity: 'base', numeric: true })

function sortValue(book: Book, sort: NonNullable<BookQuery['sort']>): string | number | null {
  switch (sort) {
    case 'title':
      return book.title
    case 'author':
      return book.author
    case 'published_year':
      return book.published_year
    case 'last_sent':
      return book.last_sent_at
    default:
      return book.created_at
  }
}

function compareValues(a: string | number, b: string | number, textual: boolean): number {
  if (textual) return collator.compare(String(a), String(b))
  return a < b ? -1 : a > b ? 1 : 0
}

export function queryOffline(books: Book[], query: BookQuery, folders: Folder[] = []): Book[] {
  const sort = query.sort ?? 'created_at'
  const desc = (query.order ?? 'desc') === 'desc'
  let folderIds: Set<number> | null = null
  if (query.folder_id != null) {
    folderIds = query.include_subfolders === false ? new Set([query.folder_id]) : subtreeIds(folders, query.folder_id)
  }
  const formats = (query.format ?? []).map((f) => f.toLowerCase())
  const languages = query.language ?? []

  const out = books.filter(
    (b) =>
      b.deleted_at === null &&
      (!folderIds || (b.folder_id !== null && folderIds.has(b.folder_id))) &&
      (query.favorite === undefined || b.is_favorite === query.favorite) &&
      (!formats.length || formats.includes(b.format.toLowerCase())) &&
      (!languages.length || (b.language !== null && languages.includes(b.language))) &&
      (query.sent === undefined || (b.last_sent_at !== null) === query.sent) &&
      (!query.q || matchesSearch(b, query.q)),
  )

  const textual = sort === 'title' || sort === 'author'
  return out.sort((a, b) => {
    const va = sortValue(a, sort)
    const vb = sortValue(b, sort)
    // NULLs last in either direction.
    if (va === null || vb === null) {
      if (va !== vb) return va === null ? 1 : -1
    } else {
      const c = compareValues(va, vb, textual)
      if (c) return desc ? -c : c
    }
    if (sort !== 'title') {
      const t = collator.compare(a.title, b.title)
      if (t) return t
    }
    return desc ? b.id - a.id : a.id - b.id
  })
}
