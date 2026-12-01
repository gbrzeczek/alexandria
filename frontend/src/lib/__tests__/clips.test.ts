import { describe, expect, it } from 'vitest'
import type { Job } from '@/api'
import { extractUrls, hostOf } from '../clips'
import { jobSections } from '../jobSections'

describe('extractUrls', () => {
  it('finds every link in pasted text, once, in order', () => {
    const text =
      'Read this: https://blog.example.com/posts/wal. And (see https://en.wikipedia.org/wiki/Foo_(bar)), ' +
      'also “https://example.pl/łódź?x=1”\nhttps://blog.example.com/posts/wal'
    expect(extractUrls(text)).toEqual([
      'https://blog.example.com/posts/wal',
      'https://en.wikipedia.org/wiki/Foo_(bar)',
      'https://example.pl/łódź?x=1',
    ])
  })

  it('ignores text without links and other schemes', () => {
    expect(extractUrls('no links here')).toEqual([])
    expect(extractUrls('ftp://example.com/a mailto:a@b.c')).toEqual([])
    expect(extractUrls('[link](https://x.example/a)')).toEqual(['https://x.example/a'])
  })

  it('names the site', () => {
    expect(hostOf('https://www.example.com/a')).toBe('example.com')
    expect(hostOf('not a url')).toBe('not a url')
  })
})

describe('clip jobs in the Jobs view', () => {
  const job = (id: number, status: Job['status'], refUrl: string): Job => ({
    id,
    type: 'clip',
    status,
    progress: 1,
    progress_message: null,
    error_message: status === 'failed' ? 'Page not found (404).' : null,
    payload: { library_id: 1, ref_url: refUrl, url: refUrl },
    asset_id: null,
    book_id: null,
    book_ids: [],
    title: refUrl,
    author: null,
    format: 'epub',
    attempts: 1,
    cancel_requested: false,
    created_at: '2026-11-30T10:00:00Z',
    started_at: null,
    finished_at: '2026-11-30T10:00:05Z',
  })

  it('a newer clip of the same page clears an old failure', () => {
    const a = 'https://x.example/a'
    const now = new Date('2026-11-30T12:00:00Z')
    expect(jobSections([job(1, 'failed', a)], now).attention.map((j) => j.id)).toEqual([1])
    expect(jobSections([job(1, 'failed', a), job(2, 'succeeded', a)], now).attention).toEqual([])
    const other = jobSections([job(1, 'failed', a), job(2, 'succeeded', 'https://x.example/b')], now)
    expect(other.attention.map((j) => j.id)).toEqual([1])
  })
})
