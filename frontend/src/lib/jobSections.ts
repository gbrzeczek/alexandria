import type { Job } from '@/api'
import { isToday } from './format'

export interface JobSections {
  running: Job[]
  queued: Job[]
  /** Failures nobody has dealt with yet: no newer job of the same kind for the same book. */
  attention: Job[]
  finishedToday: Job[]
  finishedEarlier: Job[]
}

/** What a job works on, so a newer job for the same thing supersedes an old failure. */
function subject(j: Job): string | null {
  if (j.type === 'fetch') return `${j.payload.library_id}:${j.payload.entry_id}`
  if (j.type === 'catalog_sync') return String(j.payload.source)
  if (j.type === 'clip') return `${j.payload.library_id}:${j.payload.ref_url}`
  return j.asset_id === null ? null : String(j.asset_id)
}
const key = (j: Job) => `${j.type}:${subject(j) ?? `job${j.id}`}`
const endOf = (j: Job) => j.finished_at ?? j.created_at

export function jobSections(items: Job[], now = new Date(), earlierLimit = 30): JobSections {
  const latest = new Map<string, number>()
  for (const j of items) latest.set(key(j), Math.max(latest.get(key(j)) ?? 0, j.id))

  const attention: Job[] = []
  const finished: Job[] = []
  for (const j of items) {
    if (j.status === 'queued' || j.status === 'running') continue
    if (j.status === 'failed' && subject(j) !== null && latest.get(key(j)) === j.id) attention.push(j)
    else finished.push(j)
  }
  finished.sort((a, b) => endOf(b).localeCompare(endOf(a)))
  return {
    running: items.filter((j) => j.status === 'running'),
    queued: items.filter((j) => j.status === 'queued'),
    attention,
    finishedToday: finished.filter((j) => isToday(endOf(j), now)),
    finishedEarlier: finished.filter((j) => !isToday(endOf(j), now)).slice(0, earlierLimit),
  }
}
