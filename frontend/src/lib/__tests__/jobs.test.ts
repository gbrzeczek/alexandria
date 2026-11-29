import { describe, expect, it } from 'vitest'
import type { Job } from '@/api'
import { formatDuration, resolvedMethod } from '../format'
import { jobSections } from '../jobSections'

let nextId = 1
function job(patch: Partial<Job>): Job {
  const id = patch.id ?? nextId++
  return {
    id,
    type: 'convert',
    status: 'succeeded',
    progress: 1,
    progress_message: null,
    error_message: null,
    payload: { mode: 'auto' },
    asset_id: id,
    book_id: id,
    book_ids: [id],
    title: `Book ${id}`,
    author: null,
    format: 'epub',
    attempts: 1,
    cancel_requested: false,
    created_at: '2026-11-29T10:00:00Z',
    started_at: '2026-11-29T10:00:00Z',
    finished_at: '2026-11-29T10:01:00Z',
    ...patch,
  }
}

describe('jobSections', () => {
  const now = new Date('2026-11-29T18:00:00Z')

  it('splits running, queued, attention and finished', () => {
    const items = [
      job({ status: 'running' }),
      job({ status: 'queued' }),
      job({ status: 'failed', error_message: 'boom' }),
      job({ status: 'succeeded' }),
      job({ status: 'cancelled', finished_at: '2026-10-01T10:00:00Z' }),
    ]
    const s = jobSections(items, now)
    expect(s.running.map((j) => j.status)).toEqual(['running'])
    expect(s.queued.map((j) => j.status)).toEqual(['queued'])
    expect(s.attention.map((j) => j.error_message)).toEqual(['boom'])
    expect(s.finishedToday.map((j) => j.status)).toEqual(['succeeded'])
    expect(s.finishedEarlier.map((j) => j.status)).toEqual(['cancelled'])
  })

  it('drops a failure once a newer job for the same book exists', () => {
    const failed = job({ id: 100, asset_id: 7, status: 'failed' })
    const retried = job({ id: 101, asset_id: 7, status: 'succeeded' })
    const s = jobSections([retried, failed], now)
    expect(s.attention).toEqual([])
    expect(s.finishedToday.map((j) => j.id).sort()).toEqual([100, 101])
  })

  it('keeps failures of deleted books out of attention', () => {
    const s = jobSections([job({ status: 'failed', asset_id: null })], now)
    expect(s.attention).toEqual([])
    expect(s.finishedToday).toHaveLength(1)
  })
})

describe('format helpers', () => {
  it('formats durations', () => {
    expect(formatDuration(0)).toBe('0:00')
    expect(formatDuration(192)).toBe('3:12')
    expect(formatDuration(3849)).toBe('1:04:09')
  })

  it('names the method a conversion will use', () => {
    expect(resolvedMethod('epub')).toBe('Sanitize')
    expect(resolvedMethod('pdf')).toBe('AI structured')
    expect(resolvedMethod('mobi')).toBe('Calibre')
    expect(resolvedMethod('pdf', 'ai_agentic')).toBe('Agentic rescue')
  })
})
