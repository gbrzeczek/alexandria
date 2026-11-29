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
