import { defineStore } from 'pinia'
import { computed, ref, shallowRef } from 'vue'
import { jobsApi, type ConversionStatus, type Job, type JobDetail, type JobStatus } from '@/api'
import { summaryOf, useBooksStore } from './books'

const ACTIVE: ReadonlySet<JobStatus> = new Set(['queued', 'running'])
export const isActive = (job: Pick<Job, 'status'>) => ACTIVE.has(job.status)

/** Poll intervals (ms): something on screen is watching, jobs are active, idle, tab hidden. */
const FAST = 1000
const ACTIVE_POLL = 2500
const IDLE_POLL = 15000
const HIDDEN_POLL = 30000

/** Jobs that add a new book when they succeed. */
const ADDS_BOOKS: ReadonlySet<string> = new Set(['clip', 'fetch'])

function bookStatusFor(job: Job): ConversionStatus | null {
  if (job.type !== 'convert') return null
  if (job.status === 'queued') return 'queued'
  if (job.status === 'running') return 'converting'
  return null
}

/**
 * Jobs, polled with an adaptive interval: fast while a view watches (Jobs, a converting book),
 * slower while anything runs, rare when idle. Keeps book statuses in the grid in step.
 */
export const useJobsStore = defineStore('jobs', () => {
  const items = shallowRef<Job[]>([])
  const active = ref(0)
  const loaded = ref(false)
  const error = ref<string | null>(null)
  const details = shallowRef(new Map<number, JobDetail>())
  const watchers = ref(0)
  /** Bumped when a background job adds a book, so lists that show books reload. */
  const booksAdded = ref(0)

  let timer: ReturnType<typeof setTimeout> | undefined
  let inflight: Promise<void> | null = null
  let started = false
  const previous = new Map<number, JobStatus>()

  const byId = computed(() => new Map(items.value.map((j) => [j.id, j])))
  const running = computed(() => items.value.filter((j) => j.status === 'running'))
  const queued = computed(() => items.value.filter((j) => j.status === 'queued'))

  /** The most relevant job for a book: an active one, else the latest. */
  function latestForBook(bookId: number, type = 'convert'): Job | null {
    return (
      items.value.find((j) => j.type === type && (j.book_ids.includes(bookId) || j.book_id === bookId)) ??
      null
    )
  }

  function syncBooks(jobs: Job[]) {
    const books = useBooksStore()
    const finished: number[] = []
    let added = 0
    const byStatus = new Map<ConversionStatus, number[]>()
    for (const job of jobs) {
      const before = previous.get(job.id)
      const target = bookStatusFor(job)
      if (target) {
        const ids = job.book_ids.filter((id) => {
          const b = books.byId.get(id) ?? books.details.get(id)
          return b && b.conversion_status !== target
        })
        if (ids.length) byStatus.set(target, [...(byStatus.get(target) ?? []), ...ids])
      } else if (before && ACTIVE.has(before)) {
        // Any finished job may have changed what we show: status, metadata, cover, EPUB size.
        finished.push(...job.book_ids)
        if (ADDS_BOOKS.has(job.type) && job.status === 'succeeded') added++
      }
    }
    for (const [status, ids] of byStatus) books.patchLocal(ids, { conversion_status: status })
    // Finished jobs: reload the affected books we show.
    for (const id of new Set(finished)) {
      if (!books.byId.has(id) && !books.details.has(id)) continue
      books
        .fetchDetail(id, true)
        .then((d) => books.patchLocal([id], summaryOf(d)))
        .catch(() => {})
    }
    previous.clear()
    for (const job of jobs) previous.set(job.id, job.status)
    if (added) booksAdded.value++
  }

  async function refresh(): Promise<void> {
    if (inflight) return inflight
    inflight = (async () => {
      try {
        const page = await jobsApi.list({ limit: 200 })
        if (loaded.value) syncBooks(page.items)
        else for (const job of page.items) previous.set(job.id, job.status)
        items.value = page.items
        active.value = page.active
        loaded.value = true
        error.value = null
      } catch (e) {
        error.value = (e as Error).message
      } finally {
        inflight = null
      }
    })()
    return inflight
  }

  function interval() {
    if (typeof document !== 'undefined' && document.hidden) return HIDDEN_POLL
    if (watchers.value > 0) return FAST
    return active.value > 0 ? ACTIVE_POLL : IDLE_POLL
  }

  function schedule(delay = interval()) {
    clearTimeout(timer)
    timer = setTimeout(async () => {
      await refresh()
      schedule()
    }, delay)
  }

  function onVisibility() {
    if (!document.hidden && started) poke()
  }

  function start() {
    if (started) return
    started = true
    refresh().finally(() => {
      if (started) schedule()
    })
    document.addEventListener('visibilitychange', onVisibility)
  }

  function stop() {
    started = false
    clearTimeout(timer)
    timer = undefined
    document.removeEventListener('visibilitychange', onVisibility)
  }

  /** Refresh now (after enqueue/cancel/retry), then keep the cadence. */
  function poke() {
    if (!started) return
    clearTimeout(timer)
    refresh().finally(() => {
      if (started) schedule()
    })
  }

  /** Poll fast while the returned release function has not been called. */
  function watchFast(): () => void {
    watchers.value++
    poke()
    let released = false
    return () => {
      if (released) return
      released = true
      watchers.value = Math.max(0, watchers.value - 1)
    }
  }

  async function fetchDetail(id: number): Promise<JobDetail> {
    const d = await jobsApi.get(id)
    const next = new Map(details.value)
    next.set(id, d)
    details.value = next
    return d
  }

  function upsert(job: Job) {
    const list = items.value.filter((j) => j.id !== job.id)
    items.value = [job, ...list]
    // Known as active now, so its end is noticed even if it finishes before the next poll.
    if (isActive(job) && !previous.has(job.id)) previous.set(job.id, job.status)
    if (isActive(job)) active.value = list.filter(isActive).length + 1
  }

  async function cancel(id: number) {
    const d = await jobsApi.cancel(id)
    upsert(d)
    poke()
    return d
  }

  async function retry(id: number) {
    const d = await jobsApi.retry(id)
    upsert(d)
    poke()
    return d
  }

  return {
    items,
    active,
    loaded,
    error,
    details,
    booksAdded,
    byId,
    running,
    queued,
    latestForBook,
    refresh,
    start,
    stop,
    poke,
    watchFast,
    fetchDetail,
    upsert,
    cancel,
    retry,
  }
})
