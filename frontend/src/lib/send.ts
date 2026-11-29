import type { Book, KindleTarget, Library, SendBadge } from '@/api'

export const MB = 1024 * 1024

/** "Kindle Paperwhite" → "Paperwhite" for buttons; other names stay as they are. */
export function shortTargetName(name: string): string {
  const short = name.replace(/^kindle\s+/i, '').trim()
  return short || name
}

export function sendButtonLabel(targets: Pick<KindleTarget, 'name'>[]): string {
  if (targets.length === 0) return 'Send'
  if (targets.length === 1) return `Send to ${shortTargetName(targets[0]!.name)}`
  return `Send to ${targets.length} Kindles`
}

/** The Kindles ticked when the Send dialog opens: the library's default, else the only one. */
export function initialTargets(targets: KindleTarget[], library: Pick<Library, 'default_kindle_target_id'> | null): number[] {
  const fallback = library?.default_kindle_target_id
  if (fallback != null && targets.some((t) => t.id === fallback)) return [fallback]
  return targets.length === 1 ? [targets[0]!.id] : []
}

export type SendRowState = 'ready' | 'oversized' | 'converting' | 'no-epub'

export interface SendRow {
  book: Book
  state: SendRowState
  size: number | null
}

/** What the Send dialog can tell before queueing: which books can go and which are too big. */
export function sendRows(books: Book[], limitMb: number): SendRow[] {
  const limit = limitMb * MB
  return books.map((book) => {
    const size = book.epub_size_bytes
    if (book.conversion_status === 'queued' || book.conversion_status === 'converting') {
      return { book, state: size == null ? 'converting' : sizeState(size, limit), size }
    }
    if (size == null) return { book, state: 'no-epub', size }
    return { book, state: sizeState(size, limit), size }
  })
}

function sizeState(size: number, limit: number): SendRowState {
  return size > limit ? 'oversized' : 'ready'
}

const dayMonth = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' })

/** "14 Nov" */
export function shortDate(iso: string): string {
  return dayMonth.format(new Date(iso))
}

/** "Sent to Paperwhite, 14 Nov" / "Failed: Paperwhite, 13 Nov". */
export function badgeLabel(badge: SendBadge): string {
  const name = shortTargetName(badge.target_name ?? 'a removed Kindle')
  const date = shortDate(badge.sent_at)
  return badge.status === 'sent' ? `Sent to ${name}, ${date}` : `Failed: ${name}, ${date}`
}

/** The latest successful send per Kindle for the grid caption (failures are on the book page). */
export function latestSent(book: Pick<Book, 'sends'>): SendBadge | null {
  return book.sends.find((s) => s.status === 'sent') ?? null
}
