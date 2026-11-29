// Reader preferences and table-of-contents helpers (pure, unit-tested).

export type ReaderTheme = 'light' | 'sepia' | 'dark'
export type ReaderFlow = 'paginated' | 'scrolled'

export interface ReaderPrefs {
  theme: ReaderTheme
  flow: ReaderFlow
  /** Text size in px. */
  size: number
}

export const MIN_SIZE = 14
export const MAX_SIZE = 28
export const DEFAULT_PREFS: ReaderPrefs = { theme: 'sepia', flow: 'paginated', size: 19 }

/** Stored prefs may be stale or hand-edited: keep only valid values. */
export function normalizePrefs(raw: unknown): ReaderPrefs {
  const p = (raw && typeof raw === 'object' ? raw : {}) as Partial<Record<keyof ReaderPrefs, unknown>>
  const theme = THEMES.some((t) => t.id === p.theme) ? (p.theme as ReaderTheme) : DEFAULT_PREFS.theme
  const flow = p.flow === 'scrolled' || p.flow === 'paginated' ? p.flow : DEFAULT_PREFS.flow
  const size =
    typeof p.size === 'number' && Number.isFinite(p.size)
      ? Math.min(MAX_SIZE, Math.max(MIN_SIZE, Math.round(p.size)))
      : DEFAULT_PREFS.size
  return { theme, flow, size }
}

export interface ThemeColors {
  id: ReaderTheme
  label: string
  background: string
  text: string
  muted: string
  line: string
  accent: string
}

export const THEMES: ThemeColors[] = [
  { id: 'light', label: 'Light', background: '#fffdf8', text: '#1f1b16', muted: '#6f6556', line: '#e6dccb', accent: '#7f2a33' },
  { id: 'sepia', label: 'Sepia', background: '#f3eada', text: '#2a2219', muted: '#6f6556', line: '#ddcfb6', accent: '#7f2a33' },
  { id: 'dark', label: 'Dark', background: '#1b1714', text: '#ede4d3', muted: '#a89a86', line: '#3a322b', accent: '#d9a0a6' },
]

export function themeOf(id: ReaderTheme): ThemeColors {
  return THEMES.find((t) => t.id === id) ?? THEMES[1]!
}

/** CSS for the book's own documents (inside the epub.js iframe). */
export function bookStyles(theme: ThemeColors): Record<string, Record<string, string>> {
  return {
    body: { background: `${theme.background} !important`, color: `${theme.text} !important` },
    'p, li, blockquote, dd, dt, td, th, span, div': { color: 'inherit !important' },
    a: { color: `${theme.accent} !important` },
    '::selection': { background: `${theme.accent}33` },
  }
}

export interface TocEntry {
  label: string
  href: string
  depth: number
}

interface NavLike {
  label: string
  href: string
  subitems?: NavLike[]
}

export function flattenToc(items: NavLike[], depth = 0): TocEntry[] {
  return items.flatMap((item) => [
    { label: item.label.trim().replace(/\s+/g, ' '), href: item.href, depth },
    ...flattenToc(item.subitems ?? [], depth + 1),
  ])
}

/**
 * The chapter for the current position: the first entry of the nearest document at or before it.
 * `indexOf` maps an href to its spine index (or undefined when epub.js does not know it).
 */
export function currentEntry(
  toc: TocEntry[],
  spineIndex: number,
  indexOf: (href: string) => number | undefined,
): TocEntry | null {
  let best: TocEntry | null = null
  let bestIndex = -1
  for (const entry of toc) {
    const index = indexOf(entry.href)
    if (index !== undefined && index <= spineIndex && index > bestIndex) {
      best = entry
      bestIndex = index
    }
  }
  return best
}
