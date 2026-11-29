import type { BookDetail, Candidate, MetadataField } from '@/api'
import { languageName } from './format'

/** One line of the "Find metadata" comparison: what the book has now and what the record says. */
export interface CompareRow {
  key: MetadataField | 'series' | 'cover'
  label: string
  /** Book fields this row writes (series writes series and series_index). */
  fields: MetadataField[]
  now: string | null
  next: string | null
  same: boolean
  serif: boolean
  long: boolean
  hint: string | null
}

export function fold(text: string): string {
  return text
    .replace(/ł/g, 'l')
    .replace(/Ł/g, 'L')
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim()
}

function str(v: unknown): string | null {
  if (v === null || v === undefined) return null
  const s = String(v).trim()
  return s || null
}

function series(name: unknown, index: unknown): string | null {
  const n = str(name)
  if (!n) return null
  const i = str(index)
  return i ? `${n}, ${i.replace(/\.0$/, '')}` : n
}

const SIMPLE: { key: MetadataField; label: string; serif?: boolean; long?: boolean }[] = [
  { key: 'title', label: 'Title', serif: true },
  { key: 'author', label: 'Author', serif: true },
  { key: 'publisher', label: 'Publisher', serif: true },
  { key: 'published_year', label: 'Year', serif: true },
  { key: 'language', label: 'Language' },
  { key: 'isbn', label: 'ISBN' },
  { key: 'description', label: 'Description', serif: true, long: true },
]

export function candidateRows(book: BookDetail, c: Candidate): CompareRow[] {
  const rows: CompareRow[] = []
  for (const f of SIMPLE) {
    let now = str(book[f.key])
    let next = str(c.meta[f.key])
    const same = now !== null && next !== null && fold(now) === fold(next)
    if (f.key === 'language') {
      now = now && (languageName(now) ?? now)
      next = next && (languageName(next) ?? next)
    }
    rows.push({
      key: f.key,
      label: f.label,
      fields: [f.key],
      now,
      next,
      same,
      serif: !!f.serif,
      long: !!f.long,
      hint: null,
    })
    if (f.key === 'author') {
      const nowS = series(book.series, book.series_index)
      const nextS = series(c.meta.series, c.meta.series_index)
      rows.push({
        key: 'series',
        label: 'Series',
        fields: ['series', 'series_index'],
        now: nowS,
        next: nextS,
        same: nowS !== null && nextS !== null && fold(nowS) === fold(nextS),
        serif: true,
        long: false,
        hint: null,
      })
    }
  }
  if (c.cover_url) {
    rows.push({
      key: 'cover',
      label: 'Cover',
      fields: [],
      now: book.has_cover ? 'current' : null,
      next: c.cover_url,
      same: false,
      serif: false,
      long: false,
      hint: null,
    })
  }
  return rows
}

/** Guesses a catalogue record should replace by default; other catalogues' values are kept. */
const WEAK = ['filename', 'ai']

export function defaultChecked(book: BookDetail, row: CompareRow): boolean {
  if (row.next === null || row.same) return false
  if (row.key === 'cover') return !book.has_cover || book.asset.cover_source === 'generated'
  if (row.now === null) return true
  const source = book.metadata_sources[row.fields[0]!]
  return !!source && WEAK.includes(source.split(':')[0]!)
}
