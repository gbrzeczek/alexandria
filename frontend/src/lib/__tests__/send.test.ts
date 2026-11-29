import { describe, expect, it } from 'vitest'
import type { Book, KindleTarget, SendBadge } from '@/api'
import { badgeLabel, initialTargets, latestSent, MB, sendButtonLabel, sendRows, shortTargetName } from '../send'

const book = (over: Partial<Book>): Book =>
  ({
    id: 1,
    title: 'Lalka',
    conversion_status: 'ready',
    epub_size_bytes: 1.2 * MB,
    sends: [],
    ...over,
  }) as Book

const target = (id: number, name: string) => ({ id, name, email: `${id}@kindle.com` }) as KindleTarget

describe('send helpers', () => {
  it('shortens Kindle names for buttons', () => {
    expect(shortTargetName('Kindle Paperwhite')).toBe('Paperwhite')
    expect(shortTargetName('Kindle')).toBe('Kindle')
    expect(shortTargetName('Czytnik Ani')).toBe('Czytnik Ani')
    expect(sendButtonLabel([target(1, 'Kindle Paperwhite')])).toBe('Send to Paperwhite')
    expect(sendButtonLabel([target(1, 'A'), target(2, 'B')])).toBe('Send to 2 Kindles')
    expect(sendButtonLabel([])).toBe('Send')
  })

  it('preselects the library default, or the only Kindle', () => {
    const targets = [target(1, 'A'), target(2, 'B')]
    expect(initialTargets(targets, { default_kindle_target_id: 2 })).toEqual([2])
    expect(initialTargets(targets, { default_kindle_target_id: 9 })).toEqual([])
    expect(initialTargets([target(3, 'C')], null)).toEqual([3])
  })

  it('classifies books against the size limit', () => {
    const rows = sendRows(
      [
        book({ id: 1 }),
        book({ id: 2, epub_size_bytes: 27.4 * MB }),
        book({ id: 3, epub_size_bytes: null, conversion_status: 'converting' }),
        book({ id: 4, epub_size_bytes: null, conversion_status: 'failed' }),
        book({ id: 5, epub_size_bytes: 2 * MB, conversion_status: 'queued' }),
      ],
      20,
    )
    expect(rows.map((r) => r.state)).toEqual(['ready', 'oversized', 'converting', 'no-epub', 'ready'])
  })

  it('labels badges and picks the latest successful send', () => {
    const sent: SendBadge = { kindle_target_id: 1, target_name: 'Kindle Oasis', status: 'sent', sent_at: '2026-11-14T20:40:00Z' }
    const failed: SendBadge = { ...sent, target_name: null, status: 'failed', sent_at: '2026-11-15T08:00:00Z' }
    expect(badgeLabel(sent)).toBe('Sent to Oasis, 14 Nov')
    expect(badgeLabel(failed)).toBe('Failed: a removed Kindle, 15 Nov')
    expect(latestSent(book({ sends: [failed, sent] }))).toBe(sent)
    expect(latestSent(book({}))).toBeNull()
  })
})
