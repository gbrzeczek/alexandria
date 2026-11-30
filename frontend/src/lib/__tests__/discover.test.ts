import { describe, expect, it } from 'vitest'
import type { DiscoverResult, DiscoverSource, Job } from '@/api'
import { euNoteText, fetchJobFor, rowState, sourceStatus } from '../discover'
import { jobSections } from '../jobSections'

function result(patch: Partial<DiscoverResult> = {}): DiscoverResult {
  return {
    id: 7,
    source: 'gutenberg',
    source_label: 'Project Gutenberg',
    source_id: '1342',
    title: 'Pride and Prejudice',
    author: 'Jane Austen',
    author_death_year: 1817,
    language: 'en',
    year: null,
    subjects: null,
    license: 'Public domain in the USA',
    cover_url: null,
    cover_color: null,
    formats: ['epub', 'txt'],
    url: 'https://www.gutenberg.org/ebooks/1342',
    eu_note: false,
    in_library_book_id: null,
    ...patch,
  }
}

let nextId = 1
function fetchJob(patch: Partial<Job> = {}): Job {
  return {
    id: nextId++,
    type: 'fetch',
    status: 'running',
    progress: 0.3,
    progress_message: 'Downloading',
    error_message: null,
    payload: { entry_id: 7, library_id: 1 },
    asset_id: null,
    book_id: null,
    book_ids: [],
    title: 'Pride and Prejudice',
    author: 'Jane Austen',
    format: 'epub',
    attempts: 1,
    cancel_requested: false,
    created_at: '2026-11-30T10:00:00Z',
    started_at: '2026-11-30T10:00:00Z',
    finished_at: null,
    ...patch,
  }
}

describe('Discover rows', () => {
  it('picks the newest fetch of this entry into this library', () => {
    const old = fetchJob({ status: 'failed' })
    const other = fetchJob({ payload: { entry_id: 7, library_id: 2 } })
    const latest = fetchJob()
    expect(fetchJobFor([latest, other, old], 7, 1)).toBe(latest)
    expect(fetchJobFor([other], 7, 1)).toBeNull()
  })

  it('shows progress, the book, a failure or the Add button', () => {
    expect(rowState(result(), null)).toEqual({ kind: 'add' })
    const running = fetchJob()
    expect(rowState(result(), running).kind).toBe('working')
    expect(rowState(result(), fetchJob({ status: 'succeeded', book_id: 12 }))).toEqual({ kind: 'owned', bookId: 12 })
    expect(rowState(result({ in_library_book_id: 3 }), null)).toEqual({ kind: 'owned', bookId: 3 })
    expect(rowState(result(), fetchJob({ status: 'failed' })).kind).toBe('failed')
    // An older failure does not hide a copy that is in the library.
    expect(rowState(result({ in_library_book_id: 3 }), fetchJob({ status: 'failed' })).kind).toBe('owned')
  })

  it('explains the EU note', () => {
    expect(euNoteText(result({ author_death_year: 1960 }))).toContain('died in 1960')
    expect(euNoteText(result({ author_death_year: null }))).toContain('not known')
  })

  it('describes a source in Settings', () => {
    const src: DiscoverSource = {
      name: 'gutenberg',
      label: 'Project Gutenberg',
      kind: 'gutenberg',
      enabled: true,
      synced_at: null,
      entry_count: 0,
      last_error: null,
      mirror_url: null,
      url: null,
      syncing: false,
      partial: false,
      removable: false,
    }
    const fmt = () => '30 Nov 2026'
    expect(sourceStatus(src, fmt).text).toBe('Catalogue not downloaded yet')
    expect(sourceStatus({ ...src, syncing: true }, fmt).text).toBe('Downloading the catalogue…')
    expect(sourceStatus({ ...src, last_error: 'HTTP 503' }, fmt)).toEqual({ text: 'HTTP 503', danger: true })
    expect(sourceStatus({ ...src, synced_at: 'x', entry_count: 75310 }, fmt).text).toBe(
      '75,310 books · updated 30 Nov 2026',
    )
    expect(sourceStatus({ ...src, synced_at: 'x', entry_count: 2000, partial: true }, fmt).text).toBe(
      '2,000 books (only the first part of a large catalogue) · updated 30 Nov 2026',
    )
  })

  it('lists a failed download under Needs attention until a newer try', () => {
    const failed = fetchJob({ status: 'failed', finished_at: '2026-11-30T10:01:00Z' })
    expect(jobSections([failed]).attention).toEqual([failed])
    const retried = fetchJob({ status: 'succeeded', finished_at: '2026-11-30T10:02:00Z' })
    expect(jobSections([retried, failed]).attention).toEqual([])
  })
})
