export interface Dated {
  created_at: string
}

export interface Section<T> {
  key: string
  label: string
  items: T[]
}

const monthFormat = new Intl.DateTimeFormat('en-GB', { month: 'long', year: 'numeric' })

function startOfDay(d: Date): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate())
}

/** Monday 00:00 of the week containing ``d`` (local time). */
function startOfWeek(d: Date): Date {
  const day = startOfDay(d)
  const offset = (day.getDay() + 6) % 7
  day.setDate(day.getDate() - offset)
  return day
}

/**
 * Group items (already sorted by ``created_at``) into Today, This week, then one section per
 * month, in the operator's local time zone. Section order follows the input order.
 */
export function groupByDateAdded<T extends Dated>(items: T[], now: Date = new Date()): Section<T>[] {
  const today = startOfDay(now).getTime()
  const tomorrow = today + 86_400_000
  const week = startOfWeek(now).getTime()
  const sections = new Map<string, Section<T>>()

  for (const item of items) {
    const at = new Date(item.created_at)
    const t = at.getTime()
    let key: string
    let label: string
    if (t >= today && t < tomorrow) {
      key = 'today'
      label = 'Today'
    } else if (t >= week && t < today) {
      key = 'week'
      label = 'This week'
    } else {
      key = `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, '0')}`
      label = monthFormat.format(at)
    }
    let section = sections.get(key)
    if (!section) {
      section = { key, label, items: [] }
      sections.set(key, section)
    }
    section.items.push(item)
  }
  return [...sections.values()]
}
