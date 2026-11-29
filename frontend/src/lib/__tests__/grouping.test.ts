import { describe, expect, it } from 'vitest'
import { groupByDateAdded } from '../grouping'

const at = (y: number, m: number, d: number, h = 12) => ({ created_at: new Date(y, m - 1, d, h).toISOString() })

describe('groupByDateAdded', () => {
  // Sunday 29 Nov 2026; the week started on Monday 23 Nov.
  const now = new Date(2026, 10, 29, 18)

  it('splits into Today, This week and months', () => {
    const items = [at(2026, 11, 29, 9), at(2026, 11, 24), at(2026, 11, 20), at(2026, 10, 2), at(2025, 10, 2)]
    const sections = groupByDateAdded(items, now)
    expect(sections.map((s) => s.label)).toEqual([
      'Today',
      'This week',
      'November 2026',
      'October 2026',
      'October 2025',
    ])
    expect(sections.map((s) => s.items.length)).toEqual([1, 1, 1, 1, 1])
  })

  it('keeps input order for ascending sorts', () => {
    const sections = groupByDateAdded([at(2026, 10, 2), at(2026, 11, 29)], now)
    expect(sections.map((s) => s.key)).toEqual(['2026-10', 'today'])
  })
})
