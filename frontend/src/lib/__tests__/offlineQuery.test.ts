import { describe, expect, it } from 'vitest'
import type { Book, Folder } from '@/api/types'
import { fold, matchesSearch, queryOffline, subtreeIds } from '../offlineQuery'

let nextId = 1
function book(patch: Partial<Book>): Book {
  const id = patch.id ?? nextId++
  return {
    id,
    library_id: 1,
    folder_id: null,
    title: `Book ${id}`,
    author: null,
    series: null,
    series_index: null,
    language: null,
    isbn: null,
    published_year: null,
    is_favorite: false,
    reading_progress: null,
    reading_cfi: null,
    conversion_status: 'ready',
    format: 'epub',
    has_cover: false,
    cover_color: null,
    cover_version: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    deleted_at: null,
    last_sent_at: null,
    epub_size_bytes: 1,
    sends: [],
    ...patch,
  }
}

const folder = (id: number, parent_id: number | null): Folder => ({
  id,
  library_id: 1,
  parent_id,
  name: `F${id}`,
  created_at: '2026-01-01T00:00:00Z',
  book_count: 0,
})

describe('fold and matchesSearch', () => {
  it('ignores case and Polish diacritics', () => {
    expect(fold('Przedwiośnie ŻÓŁĆ')).toBe('przedwiosnie zolc')
  })

  it('prefix-matches every word against title, author and series', () => {
    const b = book({ title: 'Przedwiośnie', author: 'Stefan Żeromski' })
    expect(matchesSearch(b, 'zeromski przedwio')).toBe(true)
    expect(matchesSearch(b, 'ŻEROM')).toBe(true)
    expect(matchesSearch(b, 'zeromski lalka')).toBe(false)
    expect(matchesSearch(b, 'wiosnie')).toBe(false) // prefixes of words only
    expect(matchesSearch(b, '  ')).toBe(true)
  })
})

describe('subtreeIds', () => {
  it('collects a folder and everything below it', () => {
    const folders = [folder(1, null), folder(2, 1), folder(3, 2), folder(4, null), folder(5, 4)]
    expect([...subtreeIds(folders, 1)].sort()).toEqual([1, 2, 3])
    expect([...subtreeIds(folders, 3)]).toEqual([3])
  })
})

describe('queryOffline', () => {
  const folders = [folder(10, null), folder(11, 10), folder(12, null)]
  const books = [
    book({ id: 1, title: 'Lalka', author: 'Bolesław Prus', folder_id: 10, created_at: '2026-03-01T00:00:00Z', language: 'pl' }),
    book({ id: 2, title: 'Emancypantki', author: 'Bolesław Prus', folder_id: 11, created_at: '2026-01-01T00:00:00Z', is_favorite: true }),
    book({ id: 3, title: 'Ćwiczenia', author: null, folder_id: 12, created_at: '2026-02-01T00:00:00Z', format: 'pdf' }),
    book({ id: 4, title: 'Deleted', deleted_at: '2026-04-01T00:00:00Z' }),
    book({ id: 5, title: 'Sent', last_sent_at: '2026-05-01T00:00:00Z', published_year: 1890 }),
  ]
  const ids = (list: Book[]) => list.map((b) => b.id)

  it('lists newest first by default and leaves out books in the trash', () => {
    expect(ids(queryOffline(books, {}))).toEqual([1, 3, 2, 5])
  })

  it('filters by folder with its subfolders, unless asked not to', () => {
    expect(ids(queryOffline(books, { folder_id: 10 }, folders))).toEqual([1, 2])
    expect(ids(queryOffline(books, { folder_id: 10, include_subfolders: false }, folders))).toEqual([1])
  })

  it('filters by favorite, format, language, sent and search', () => {
    expect(ids(queryOffline(books, { favorite: true }))).toEqual([2])
    expect(ids(queryOffline(books, { format: ['PDF'] }))).toEqual([3])
    expect(ids(queryOffline(books, { language: ['pl'] }))).toEqual([1])
    expect(ids(queryOffline(books, { sent: true }))).toEqual([5])
    expect(ids(queryOffline(books, { q: 'prus' }))).toEqual([1, 2])
  })

  it('sorts titles the Polish way with nulls last in either direction', () => {
    expect(ids(queryOffline(books, { sort: 'title', order: 'asc' }))).toEqual([3, 2, 1, 5])
    expect(ids(queryOffline(books, { sort: 'author', order: 'asc' }))).toEqual([2, 1, 3, 5])
    expect(ids(queryOffline(books, { sort: 'author', order: 'desc' }))).toEqual([2, 1, 3, 5])
    expect(ids(queryOffline(books, { sort: 'published_year', order: 'desc' }))[0]).toBe(5)
  })
})
