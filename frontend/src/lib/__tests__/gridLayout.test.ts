import { describe, expect, it } from 'vitest'
import { computeLayout, DEFAULT_LAYOUT, hitTest, normalizeRect, visibleRows } from '../gridLayout'

const opts = { ...DEFAULT_LAYOUT, width: 1000, minCoverWidth: 100, columnGap: 20, rowGap: 30, headerHeight: 50 }

describe('computeLayout', () => {
  it('fits as many columns as possible and stretches covers', () => {
    const layout = computeLayout([12], false, opts)
    expect(layout.columns).toBe(8)
    expect(layout.coverWidth).toBeCloseTo((1000 - 7 * 20) / 8)
    expect(layout.rows).toHaveLength(2)
    expect(layout.rects).toHaveLength(12)
    expect(layout.rects[8]!.y).toBe(layout.coverHeight + 30)
  })

  it('adds header rows per section when grouped', () => {
    const layout = computeLayout([3, 9], true, opts)
    expect(layout.rows.map((r) => r.kind)).toEqual(['header', 'covers', 'header', 'covers', 'covers'])
    const second = layout.rows[3]!
    expect(second.kind === 'covers' && second.start).toBe(3)
  })
})

describe('hitTest', () => {
  const layout = computeLayout([20], false, opts)

  it('returns every cover the marquee touches', () => {
    const r0 = layout.rects[0]!
    const r9 = layout.rects[9]!
    const hits = hitTest(layout, normalizeRect(r9.x + 5, r9.y + 5, r0.x + 5, r0.y + 5))
    expect(hits).toEqual([0, 1, 8, 9])
  })

  it('ignores gaps between covers', () => {
    const r0 = layout.rects[0]!
    expect(hitTest(layout, { x: r0.x + r0.w + 2, y: r0.y, w: 10, h: 10 })).toEqual([])
  })

  it('only scans rows overlapping the viewport', () => {
    expect(visibleRows(layout.rows, 0, 10)).toHaveLength(1)
  })
})
