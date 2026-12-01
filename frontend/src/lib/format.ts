export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB']
  let value = bytes / 1024
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit++
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`
}

const dateFormat = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })

export function formatDate(iso: string): string {
  return dateFormat.format(new Date(iso))
}

const LANGUAGES: Record<string, string> = { pl: 'Polski', en: 'English', de: 'Deutsch', fr: 'Français' }

export function languageName(code: string | null): string | null {
  if (!code) return null
  return LANGUAGES[code.toLowerCase()] ?? code
}

export function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`
}

/** `3:12`, `1:04:09` */
export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const ss = String(s % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`
}

const timeFormat = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' })

export function formatTime(iso: string): string {
  return timeFormat.format(new Date(iso))
}

export function isToday(iso: string, now = new Date()): boolean {
  const d = new Date(iso)
  return (
    d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()
  )
}

const JOB_TYPES: Record<string, string> = {
  convert: 'Convert',
  enrich: 'Metadata',
  cover: 'Cover',
  writeback: 'EPUB update',
  send: 'Send',
  compress: 'Compress',
  fetch: 'Download',
  catalog_sync: 'Catalogue',
  clip: 'Web clip',
}

export function jobTypeLabel(type: string): string {
  return JOB_TYPES[type] ?? type
}

export const CONVERT_MODE_LABELS = {
  auto: 'Automatic',
  calibre: 'Calibre',
  ai_structured: 'AI structured',
  ai_agentic: 'Agentic rescue',
} as const

/** What a conversion will actually do for a format and requested mode. */
export function resolvedMethod(format: string | null, mode: keyof typeof CONVERT_MODE_LABELS = 'auto'): string {
  if (mode !== 'auto') return CONVERT_MODE_LABELS[mode]
  if (format === 'epub') return 'Sanitize'
  if (format === 'pdf') return 'AI structured'
  return 'Calibre'
}

/** "today at 14:05", else the date. */
export function formatRelative(iso: string, now = new Date()): string {
  return isToday(iso, now) ? `today at ${formatTime(iso)}` : formatDate(iso)
}
