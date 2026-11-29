/**
 * Pure layout model for the cover grid. Every cover's rectangle is known without touching the
 * DOM, which lets the grid virtualize rows and hit-test the selection marquee against cached
 * rectangles (including covers that are not currently rendered).
 */

export interface LayoutOptions {
  width: number
  minCoverWidth: number
  columnGap: number
  rowGap: number
  headerHeight: number
  /** Cover aspect ratio, height / width. */
  aspect: number
}

export interface Rect {
  x: number
  y: number
  w: number
  h: number
}

export interface HeaderRow {
  kind: 'header'
  sectionIndex: number
  y: number
  h: number
}

export interface CoverRow {
  kind: 'covers'
  sectionIndex: number
  y: number
  h: number
  /** Indexes into the flat item list. */
  start: number
  end: number
}

export type Row = HeaderRow | CoverRow

export interface GridLayout {
  columns: number
  coverWidth: number
  coverHeight: number
  rows: Row[]
  rects: Rect[]
  height: number
}

export const DEFAULT_LAYOUT: Omit<LayoutOptions, 'width'> = {
  minCoverWidth: 148,
  columnGap: 28,
  rowGap: 32,
  // The sticky header is 64px tall; 8px more keeps the selection ring and hover lift clear of it.
  headerHeight: 72,
  aspect: 1.5,
}

/** ``sectionSizes`` lists how many items each section has; pass ``null`` for an ungrouped grid. */
export function computeLayout(
  sectionSizes: number[],
  grouped: boolean,
  opts: LayoutOptions,
): GridLayout {
  const width = Math.max(opts.width, opts.minCoverWidth)
  const columns = Math.max(
    1,
    Math.floor((width + opts.columnGap) / (opts.minCoverWidth + opts.columnGap)),
  )
  const coverWidth = (width - opts.columnGap * (columns - 1)) / columns
  const coverHeight = Math.round(coverWidth * opts.aspect)
  const rows: Row[] = []
  const rects: Rect[] = []
  let y = 0
  let index = 0

  sectionSizes.forEach((size, sectionIndex) => {
    if (grouped) {
      rows.push({ kind: 'header', sectionIndex, y, h: opts.headerHeight })
      y += opts.headerHeight
    }
    for (let i = 0; i < size; i += columns) {
      const start = index + i
      const end = Math.min(index + size, start + columns)
      rows.push({ kind: 'covers', sectionIndex, y, h: coverHeight, start, end })
      for (let j = start; j < end; j++) {
        rects.push({
          x: (j - start) * (coverWidth + opts.columnGap),
          y,
          w: coverWidth,
          h: coverHeight,
        })
      }
      y += coverHeight + opts.rowGap
    }
    index += size
    if (grouped && size > 0) y += opts.rowGap / 2
  })

  return { columns, coverWidth, coverHeight, rows, rects, height: Math.max(0, y) }
}

/** Index of the first row whose bottom edge is below ``y`` (binary search). */
export function firstRowAt(rows: Row[], y: number): number {
  let lo = 0
  let hi = rows.length
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    const row = rows[mid]!
    if (row.y + row.h < y) lo = mid + 1
    else hi = mid
  }
  return lo
}

/** Rows overlapping ``[top, bottom]``. */
export function visibleRows(rows: Row[], top: number, bottom: number): Row[] {
  const out: Row[] = []
  for (let i = firstRowAt(rows, top); i < rows.length; i++) {
    const row = rows[i]!
    if (row.y > bottom) break
    out.push(row)
  }
  return out
}

export function intersects(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y
}

/** Item indexes whose rectangle touches ``area``. */
export function hitTest(layout: GridLayout, area: Rect): number[] {
  const hits: number[] = []
  for (const row of visibleRows(layout.rows, area.y, area.y + area.h)) {
    if (row.kind !== 'covers') continue
    for (let i = row.start; i < row.end; i++) {
      if (intersects(layout.rects[i]!, area)) hits.push(i)
    }
  }
  return hits
}

export function normalizeRect(x1: number, y1: number, x2: number, y2: number): Rect {
  return { x: Math.min(x1, x2), y: Math.min(y1, y2), w: Math.abs(x2 - x1), h: Math.abs(y2 - y1) }
}
