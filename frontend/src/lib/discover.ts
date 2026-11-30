import type { DiscoverResult, DiscoverSource, Job } from '@/api'

export const FORMAT_LABELS: Record<string, string> = {
  epub: 'EPUB',
  fb2: 'FB2',
  mobi: 'MOBI',
  azw3: 'AZW3',
  txt: 'Text',
  pdf: 'PDF',
}

export const formatLabel = (f: string) => FORMAT_LABELS[f] ?? f.toUpperCase()

/** What a result row shows on its right: an Add button, progress, a failure, or the book. */
export type RowState =
  | { kind: 'add' }
  | { kind: 'working'; job: Job }
  | { kind: 'failed'; job: Job }
  | { kind: 'owned'; bookId: number }

/** The newest fetch job for this entry into this library, if any. */
export function fetchJobFor(jobs: Job[], entryId: number, libraryId: number): Job | null {
  let best: Job | null = null
  for (const j of jobs) {
    if (j.type !== 'fetch' || j.payload.entry_id !== entryId || j.payload.library_id !== libraryId) continue
    if (!best || j.id > best.id) best = j
  }
  return best
}

export function rowState(result: DiscoverResult, job: Job | null): RowState {
  if (job && (job.status === 'queued' || job.status === 'running')) return { kind: 'working', job }
  if (job?.status === 'succeeded' && job.book_id !== null) return { kind: 'owned', bookId: job.book_id }
  if (result.in_library_book_id !== null) return { kind: 'owned', bookId: result.in_library_book_id }
  if (job?.status === 'failed') return { kind: 'failed', job }
  return { kind: 'add' }
}

/** "Prus, 1847–1912" style life line is not available everywhere; this is the muted meta line. */
export function metaLine(r: DiscoverResult, languageName: (c: string | null) => string | null): string {
  const parts = [r.source_label, languageName(r.language), r.year ? String(r.year) : null]
  return parts.filter(Boolean).join(' · ')
}

export function euNoteText(r: DiscoverResult): string {
  const died =
    r.author_death_year === null
      ? 'The author’s death year is not known'
      : r.author_death_year < 0
        ? null
        : `The author died in ${r.author_death_year}`
  return [
    'Project Gutenberg books are public domain in the USA.',
    'In Poland and the rest of the EU a work is protected until 70 years after the author’s death.',
    died ? `${died}, so check before using it there.` : '',
  ]
    .filter(Boolean)
    .join(' ')
}

/** One status line for a source in Settings. */
export function sourceStatus(s: DiscoverSource, formatDate: (iso: string) => string): {
  text: string
  danger: boolean
} {
  if (s.syncing) return { text: s.synced_at ? 'Refreshing the catalogue…' : 'Downloading the catalogue…', danger: false }
  if (s.last_error) return { text: s.last_error, danger: true }
  if (!s.synced_at) return { text: s.enabled ? 'Catalogue not downloaded yet' : 'Off', danger: false }
  const count = `${s.entry_count.toLocaleString('en-GB')} books${s.partial ? ' (only the first part of a large catalogue)' : ''}`
  return { text: `${count} · updated ${formatDate(s.synced_at)}`, danger: false }
}
