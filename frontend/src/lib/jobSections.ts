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

const key = (j: Job) => `${j.type}:${j.asset_id ?? `job${j.id}`}`
const endOf = (j: Job) => j.finished_at ?? j.created_at

export function jobSections(items: Job[], now = new Date(), earlierLimit = 30): JobSections {
  const latest = new Map<string, number>()
  for (const j of items) latest.set(key(j), Math.max(latest.get(key(j)) ?? 0, j.id))

  const attention: Job[] = []
  const finished: Job[] = []
  for (const j of items) {
    if (j.status === 'queued' || j.status === 'running') continue
    if (j.status === 'failed' && j.asset_id !== null && latest.get(key(j)) === j.id) attention.push(j)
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
