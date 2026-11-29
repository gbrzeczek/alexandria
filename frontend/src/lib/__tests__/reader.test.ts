import { describe, expect, it } from 'vitest'
import { computeReadingProgress, currentEntry, DEFAULT_PREFS, flattenToc, normalizePrefs } from '../reader'

describe('reader prefs', () => {
  it('keeps valid values and repairs the rest', () => {
    expect(normalizePrefs({ theme: 'dark', flow: 'scrolled', size: 22 })).toEqual({ theme: 'dark', flow: 'scrolled', size: 22 })
    expect(normalizePrefs({ theme: 'neon', flow: 'x', size: 99 })).toEqual({ ...DEFAULT_PREFS, size: 28 })
    expect(normalizePrefs(null)).toEqual(DEFAULT_PREFS)
    expect(normalizePrefs({ size: 3.4 }).size).toBe(14)
  })
})

describe('table of contents', () => {
  const nav = [
    { label: 'Tom I', href: 'tom1.xhtml', subitems: [{ label: ' Rozdział\n pierwszy ', href: 'r1.xhtml' }, { label: 'Rozdział drugi', href: 'r2.xhtml#start' }] },
    { label: 'Tom II', href: 'tom2.xhtml' },
  ]
  const toc = flattenToc(nav)
  const spine: Record<string, number> = { 'tom1.xhtml': 1, 'r1.xhtml': 2, 'r2.xhtml': 3, 'tom2.xhtml': 5 }
  const indexOf = (href: string) => spine[href.split('#')[0]!]

  it('flattens with depth', () => {
    expect(toc.map((e) => [e.label, e.depth])).toEqual([
      ['Tom I', 0],
      ['Rozdział pierwszy', 1],
      ['Rozdział drugi', 1],
      ['Tom II', 0],
    ])
  })

  it('finds the chapter for a spine position', () => {
    expect(currentEntry(toc, 0, indexOf)).toBeNull()
    expect(currentEntry(toc, 2, indexOf)?.label).toBe('Rozdział pierwszy')
    expect(currentEntry(toc, 4, indexOf)?.label).toBe('Rozdział drugi')
    expect(currentEntry(toc, 9, indexOf)?.label).toBe('Tom II')
  })
})

describe('reading progress', () => {
  it('uses location percentage when available and clamps to [0, 1]', () => {
    expect(computeReadingProgress({ spineIndex: 1, spineLength: 10, locationPercentage: 0.42345 })).toBe(0.4235)
    expect(computeReadingProgress({ spineIndex: 0, spineLength: 10, locationPercentage: 1.4 })).toBe(1)
  })

  it('returns 1 at the end of the book', () => {
    expect(computeReadingProgress({ spineIndex: 9, spineLength: 10, atEnd: true, locationPercentage: 0.96 })).toBe(1)
  })

  it('falls back to spine and page estimate before locations are generated', () => {
    expect(computeReadingProgress({ spineIndex: 0, spineLength: 4, displayedPage: 1, displayedTotal: 4 })).toBe(0)
    expect(computeReadingProgress({ spineIndex: 1, spineLength: 4, displayedPage: 2, displayedTotal: 4 })).toBe(0.375)
  })
})
