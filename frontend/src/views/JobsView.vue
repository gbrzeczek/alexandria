<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import type { BookDetail, ConvertMode, Job } from '@/api'
import ConvertDialog from '@/components/ConvertDialog.vue'
import InfoTip from '@/components/InfoTip.vue'
import NavToggle from '@/components/NavToggle.vue'
import { useNow } from '@/composables/useNow'
import { formatDuration, formatTime, jobTypeLabel, resolvedMethod } from '@/lib/format'
import { jobSections } from '@/lib/jobSections'
import { useBooksStore } from '@/stores/books'
import { useJobsStore } from '@/stores/jobs'

const jobs = useJobsStore()
const books = useBooksStore()
const now = useNow()

let release: (() => void) | null = null
onMounted(() => (release = jobs.watchFast()))
onBeforeUnmount(() => release?.())

// --- Sections ------------------------------------------------------------------------------

const sections = computed(() => jobSections(jobs.items, new Date(now.value)))
const attention = computed(() => sections.value.attention)
const finishedToday = computed(() => sections.value.finishedToday)
const finishedEarlier = computed(() => sections.value.finishedEarlier)

// --- Running job logs ----------------------------------------------------------------------

const openLogs = ref(new Set<number>())
const logEls = new Map<number, HTMLElement>()
const pinnedToBottom = new Map<number, boolean>()

watch(
  () => jobs.items.filter((j) => j.status === 'running' || openLogs.value.has(j.id)).map((j) => `${j.id}:${j.progress}:${j.status}`),
  async () => {
    const ids = jobs.items.filter((j) => j.status === 'running' || openLogs.value.has(j.id)).map((j) => j.id)
    await Promise.all(ids.map((id) => jobs.fetchDetail(id).catch(() => null)))
    await nextTick()
    for (const id of ids) {
      const el = logEls.get(id)
      if (el && pinnedToBottom.get(id) !== false) el.scrollTop = el.scrollHeight
    }
  },
  { immediate: true },
)

function logRef(id: number) {
  return (el: unknown) => {
    if (el instanceof HTMLElement) logEls.set(id, el)
    else logEls.delete(id)
  }
}

function onLogScroll(id: number, e: Event) {
  const el = e.target as HTMLElement
  pinnedToBottom.set(id, el.scrollHeight - el.scrollTop - el.clientHeight < 24)
}

function logOf(id: number): string {
  const text = jobs.details.get(id)?.log_text ?? ''
  const lines = text.trimEnd().split('\n')
  return lines.slice(-300).join('\n')
}

function toggleLog(id: number) {
  const next = new Set(openLogs.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  openLogs.value = next
}

// --- Labels --------------------------------------------------------------------------------

function method(job: Job): string {
  if (job.type === 'enrich') {
    const p = job.payload
    if (p.query) return `Search “${String(p.query)}”`
    if (p.lookup === false) return 'From the file'
    return p.auto_apply ? 'Lookup, sure matches applied' : 'Lookup'
  }
  if (job.type === 'cover') {
    try {
      return `From ${new URL(String(job.payload.url)).hostname}`
    } catch {
      return 'From a link'
    }
  }
  if (job.type === 'writeback') return 'Metadata into book.epub'
  if (job.type === 'send') {
    const to = job.payload.target_name ? `To ${String(job.payload.target_name)}` : 'To Kindle'
    return job.payload.compress_if_needed ? `${to} · shrink images if needed` : to
  }
  return resolvedMethod(job.format, (job.payload.mode as ConvertMode | undefined) ?? 'auto')
}

function meta(job: Job): string {
  if (job.type !== 'convert') return method(job)
  const parts = [`${(job.format ?? '').toUpperCase()} → EPUB`, method(job)]
  if (job.payload.model) parts.push(String(job.payload.model))
  return parts.join(' · ')
}

function elapsed(job: Job): string {
  if (!job.started_at) return ''
  const end = job.finished_at ? Date.parse(job.finished_at) : now.value
  return formatDuration((end - Date.parse(job.started_at)) / 1000)
}

const outcome: Record<string, { label: string; cls: string }> = {
  succeeded: { label: 'Done', cls: 'text-success' },
  cancelled: { label: 'Cancelled', cls: 'text-ink-muted' },
  failed: { label: 'Failed', cls: 'text-danger' },
}

// --- Actions -------------------------------------------------------------------------------

const busy = ref(new Set<number>())
const actionError = ref<string | null>(null)

async function act(job: Job, fn: (id: number) => Promise<unknown>) {
  busy.value = new Set([...busy.value, job.id])
  actionError.value = null
  try {
    await fn(job.id)
  } catch (e) {
    actionError.value = (e as Error).message
  } finally {
    const next = new Set(busy.value)
    next.delete(job.id)
    busy.value = next
  }
}

const convert = ref<{ open: boolean; book: BookDetail | null; mode: ConvertMode }>({
  open: false,
  book: null,
  mode: 'auto',
})

async function retryWithOptions(job: Job) {
  if (job.type !== 'convert' || job.book_id === null) return act(job, jobs.retry)
  try {
    const book = await books.fetchDetail(job.book_id)
    convert.value = { open: true, book, mode: (job.payload.mode as ConvertMode | undefined) ?? 'auto' }
  } catch (e) {
    actionError.value = (e as Error).message
  }
}

const empty = computed(() => jobs.loaded && jobs.items.length === 0)
</script>

<template>
  <div class="px-14 pb-24 pt-7 max-md:px-4 max-md:pt-4">
    <header class="flex items-end gap-3">
      <NavToggle class="mb-1.5" />
      <h1 class="page-title font-display flex-1 text-[40px] leading-[1.1] text-ink max-sm:text-[30px]">Jobs</h1>
      <InfoTip
        label="How jobs run"
        text="Conversions, metadata lookups and EPUB updates run in the background, one at a time by default; the rest wait in the queue. Closing the browser does not stop them."
      />
    </header>

    <div class="max-w-[920px]">
      <p v-if="jobs.error && !jobs.loaded" class="mt-10 text-[14px] text-danger">{{ jobs.error }}</p>
      <p v-if="actionError" class="mt-6 text-[13px] text-danger" role="alert">{{ actionError }}</p>

      <p v-if="empty" class="font-display mt-14 text-[19px] italic text-ink-muted">
        Nothing has run yet. Conversions and metadata lookups start on their own when you add books.
      </p>

      <!-- Running ------------------------------------------------------------------------ -->
      <section v-if="jobs.running.length" aria-labelledby="running-h">
        <h2 id="running-h" class="label-caps mb-3 mt-9">Running</h2>
        <div class="flex flex-col gap-4">
          <article v-for="job in jobs.running" :key="job.id" class="running-card">
            <div class="flex flex-wrap items-baseline gap-x-3.5 gap-y-1.5">
              <RouterLink
                v-if="job.book_id"
                :to="{ name: 'book', params: { id: job.book_id } }"
                class="font-display text-[19px] text-ink hover:text-accent"
              >
                {{ job.title }}
              </RouterLink>
              <span v-else class="font-display text-[19px]">{{ job.title ?? `Job ${job.id}` }}</span>
              <span class="text-[13px] text-ink-muted">{{ meta(job) }}</span>
              <span class="flex-1" />
              <span class="text-[13px] tabular-nums text-ink-muted">{{ elapsed(job) }} elapsed</span>
              <button
                type="button"
                class="btn btn-secondary"
                :disabled="job.cancel_requested || busy.has(job.id)"
                @click="act(job, jobs.cancel)"
              >
                {{ job.cancel_requested ? 'Cancelling…' : 'Cancel' }}
              </button>
            </div>
            <div class="mt-3 flex items-center gap-3.5">
              <div
                class="progress"
                role="progressbar"
                :aria-valuenow="Math.round(job.progress * 100)"
                aria-valuemin="0"
                aria-valuemax="100"
                :aria-label="`Progress of ${job.title}`"
              >
                <div class="progress-fill" :style="{ transform: `scaleX(${job.progress})` }" />
              </div>
              <span class="min-w-0 max-w-[50%] truncate text-[13px]" aria-live="polite">
                {{ job.progress_message ?? 'Starting' }}
              </span>
            </div>
            <pre
              :ref="logRef(job.id)"
              class="job-log mt-4"
              tabindex="0"
              :aria-label="`Log of ${job.title}`"
              @scroll="onLogScroll(job.id, $event)"
            >{{ logOf(job.id) }}<span class="caret" aria-hidden="true">▍</span></pre>
          </article>
        </div>
      </section>

      <!-- Queued ------------------------------------------------------------------------- -->
      <section v-if="jobs.queued.length" aria-labelledby="queued-h">
        <h2 id="queued-h" class="label-caps mb-1 mt-9">Queued</h2>
        <TransitionGroup tag="ul" name="row" class="flex flex-col">
          <li v-for="job in jobs.queued" :key="job.id" class="job-row">
            <span class="job-type">{{ jobTypeLabel(job.type) }}</span>
            <span class="min-w-0 flex-1">
              <RouterLink
                v-if="job.book_id"
                :to="{ name: 'book', params: { id: job.book_id } }"
                class="font-display text-[16px] hover:text-accent"
              >
                {{ job.title }}
              </RouterLink>
              <span v-else class="font-display text-[16px]">{{ job.title }}</span>
              <span class="ml-2 text-[13px] text-ink-muted max-sm:hidden">{{ method(job) }}</span>
            </span>
            <button type="button" class="link px-2 text-[15px]" :disabled="busy.has(job.id)" @click="act(job, jobs.cancel)">
              Remove
            </button>
          </li>
        </TransitionGroup>
      </section>

      <!-- Needs attention ---------------------------------------------------------------- -->
      <section v-if="attention.length" aria-labelledby="attention-h">
        <h2 id="attention-h" class="label-caps mb-1 mt-9 !text-danger">Needs attention</h2>
        <ul class="flex flex-col">
          <li v-for="job in attention" :key="job.id" class="border-b-[0.5px] border-line">
            <div class="job-row !border-0 min-h-16">
              <span class="job-type">{{ jobTypeLabel(job.type) }}</span>
              <div class="min-w-[200px] flex-1 py-2">
                <RouterLink
                  v-if="job.book_id"
                  :to="{ name: 'book', params: { id: job.book_id } }"
                  class="font-display text-[16px] hover:text-accent"
                >
                  {{ job.title }}
                </RouterLink>
                <span v-else class="font-display text-[16px]">{{ job.title }}</span>
                <p class="mt-0.5 text-[13px] text-danger">{{ job.error_message }}</p>
              </div>
              <button
                type="button"
                class="link px-2 text-[15px]"
                :aria-expanded="openLogs.has(job.id)"
                @click="toggleLog(job.id)"
              >
                {{ openLogs.has(job.id) ? 'Hide log' : 'View log' }}
              </button>
              <button
                type="button"
                class="btn btn-secondary"
                :disabled="busy.has(job.id)"
                @click="retryWithOptions(job)"
              >
                {{ job.type === 'convert' && job.book_id ? 'Retry…' : 'Retry' }}
              </button>
            </div>
            <pre v-if="openLogs.has(job.id)" :ref="logRef(job.id)" class="job-log mb-4" tabindex="0">{{
              logOf(job.id) || 'Loading…'
            }}</pre>
          </li>
        </ul>
      </section>

      <!-- Finished ----------------------------------------------------------------------- -->
      <section
        v-for="group in [
          { key: 'today', label: 'Finished today', items: finishedToday },
          { key: 'earlier', label: 'Earlier', items: finishedEarlier },
        ]"
        v-show="group.items.length"
        :key="group.key"
        :aria-label="group.label"
      >
        <h2 class="label-caps mb-1 mt-9">{{ group.label }}</h2>
        <ul class="flex flex-col text-[14px]">
          <li v-for="job in group.items" :key="job.id" class="border-b-[0.5px] border-line">
            <div class="job-row !border-0">
              <span class="job-type">{{ jobTypeLabel(job.type) }}</span>
              <span class="min-w-0 flex-1 truncate">
                <RouterLink
                  v-if="job.book_id"
                  :to="{ name: 'book', params: { id: job.book_id } }"
                  class="font-display text-[16px] hover:text-accent"
                >
                  {{ job.title }}
                </RouterLink>
                <span v-else class="font-display text-[16px] text-ink-muted">{{ job.title ?? 'Deleted book' }}</span>
              </span>
              <span class="text-[13px] tabular-nums text-ink-muted max-sm:hidden">
                {{ method(job) }}<template v-if="job.started_at"> · {{ elapsed(job) }}</template>
                <template v-if="group.key === 'earlier' && job.finished_at"> · {{ formatTime(job.finished_at) }}</template>
              </span>
              <RouterLink
                v-if="job.type === 'enrich' && job.status === 'succeeded' && job.book_id && job.payload.lookup !== false"
                :to="{ name: 'book', params: { id: job.book_id }, query: { enrich: job.id } }"
                class="link text-[14px] max-sm:hidden"
              >
                Review matches
              </RouterLink>
              <button
                type="button"
                class="w-[72px] text-right text-[13px]"
                :class="outcome[job.status]?.cls"
                :aria-expanded="openLogs.has(job.id)"
                :aria-label="`${outcome[job.status]?.label}. ${openLogs.has(job.id) ? 'Hide' : 'Show'} log`"
                @click="toggleLog(job.id)"
              >
                {{ outcome[job.status]?.label }}
              </button>
            </div>
            <pre v-if="openLogs.has(job.id)" :ref="logRef(job.id)" class="job-log mb-4" tabindex="0">{{
              logOf(job.id) || 'Loading…'
            }}</pre>
          </li>
        </ul>
      </section>
    </div>

    <ConvertDialog
      v-if="convert.book"
      v-model:open="convert.open"
      :book="convert.book"
      :initial-mode="convert.mode"
    />
  </div>
</template>

<style scoped>
.page-title {
  position: relative;
  padding-bottom: 6px;
}
.page-title::after {
  content: '';
  position: absolute;
  left: 0;
  bottom: 0;
  width: 40px;
  height: 1px;
  background: var(--color-accent);
}
.running-card {
  background: var(--color-ground-raised);
  border: 0.5px solid var(--color-line);
  border-radius: var(--radius-panel);
  padding: 20px 22px;
}
.progress {
  position: relative;
  flex: 1;
  height: 2px;
  overflow: hidden;
  background: var(--color-line);
}
.progress-fill {
  position: absolute;
  inset: 0;
  background: var(--color-accent);
  transform-origin: left center;
  transition: transform 240ms var(--ease-calm);
}
.job-log {
  max-height: 240px;
  overflow: auto;
  margin: 0;
  border-radius: var(--radius-control);
  background: var(--color-ink);
  color: #e7dcc8;
  padding: 14px 16px;
  font: 12px/1.7 ui-monospace, 'SF Mono', 'JetBrains Mono', Menlo, Consolas, monospace;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.caret {
  color: #e9c46a;
  animation: blink 1.1s steps(1) infinite;
}
@keyframes blink {
  50% {
    opacity: 0;
  }
}
.job-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 16px;
  min-height: 52px;
  border-bottom: 0.5px solid var(--color-line);
}
.job-type {
  width: 110px;
  flex-shrink: 0;
  font-size: 13px;
  color: var(--color-ink-muted);
}
@media (max-width: 639px) {
  .job-type {
    width: auto;
  }
}
.row-enter-active {
  transition: opacity 200ms var(--ease-calm);
}
.row-leave-active {
  transition: opacity 120ms var(--ease-calm);
}
.row-enter-from,
.row-leave-to {
  opacity: 0;
}
</style>
