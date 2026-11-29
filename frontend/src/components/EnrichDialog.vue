<script setup lang="ts">
// "Find metadata": queue a lookup job, compare each candidate with the book field by field,
// apply the checked values. The lookup runs in the background; this dialog only watches it.
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import {
  booksApi,
  type BookDetail,
  type Candidate,
  type JobDetail,
  type MetadataField,
  type MetadataValues,
} from '@/api'
import { languageName } from '@/lib/format'
import { candidateRows, defaultChecked, type CompareRow } from '@/lib/enrich'
import { useBooksStore } from '@/stores/books'
import { isActive, useJobsStore } from '@/stores/jobs'
import BaseDialog from './BaseDialog.vue'
import InfoTip from './InfoTip.vue'

const props = defineProps<{ book: BookDetail; jobId?: number | null }>()
const open = defineModel<boolean>('open', { required: true })

const books = useBooksStore()
const jobs = useJobsStore()

const jobId = ref<number | null>(null)
const detail = ref<JobDetail | null>(null)
const error = ref<string | null>(null)
const selected = ref(0)
const checked = ref(new Set<string>())
const query = ref('')
const applying = ref(false)

const live = computed(() => (jobId.value !== null ? (jobs.byId.get(jobId.value) ?? detail.value) : null))
const searching = computed(() => !error.value && (!detail.value?.result || (live.value ? isActive(live.value) : true)))
const candidates = computed<Candidate[]>(() => (searching.value ? [] : (detail.value?.result?.candidates ?? [])))
const current = computed<Candidate | null>(() => candidates.value[selected.value] ?? null)
const rows = computed<CompareRow[]>(() => (current.value ? candidateRows(props.book, current.value) : []))
const failedProviders = computed(() =>
  Object.entries(detail.value?.result?.providers ?? {})
    .filter(([, outcome]) => outcome.startsWith('unavailable') || outcome === 'error')
    .map(([name]) => PROVIDER_LABELS[name] ?? name),
)

const PROVIDER_LABELS: Record<string, string> = {
  bn: 'Biblioteka Narodowa',
  google_books: 'Google Books',
  open_library: 'Open Library',
}

let release: (() => void) | null = null
function stopWatching() {
  release?.()
  release = null
}
onBeforeUnmount(stopWatching)

function defaultQuery() {
  const surname = props.book.author?.split(',')[0]?.trim().split(/\s+/).at(-1)
  return [props.book.title, surname].filter(Boolean).join(' ')
}

async function start(text?: string) {
  error.value = null
  detail.value = null
  selected.value = 0
  try {
    const job = await booksApi.enrich(props.book.id, { query: text ?? null, apply_isbn_match: true })
    jobs.upsert(job)
    jobId.value = job.id
    detail.value = job
    if (!release) release = jobs.watchFast()
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function follow(id: number) {
  jobId.value = id
  try {
    detail.value = await jobs.fetchDetail(id)
    if (isActive(detail.value) && !release) release = jobs.watchFast()
  } catch (e) {
    error.value = (e as Error).message
  }
}

// Immediate: "Review matches" mounts this dialog already open.
watch(
  open,
  (isOpen) => {
    if (!isOpen) {
      stopWatching()
      return
    }
    query.value = defaultQuery()
    if (props.jobId) follow(props.jobId)
    else start()
  },
  { immediate: true },
)

// When the polled job leaves the queue, load its result once.
watch(
  () => live.value?.status,
  async (status, before) => {
    if (!jobId.value || !status || isActive({ status })) return
    if (before && !isActive({ status: before }) && detail.value?.result) return
    stopWatching()
    try {
      detail.value = await jobs.fetchDetail(jobId.value)
      if (detail.value.status === 'failed') error.value = detail.value.error_message ?? 'The lookup failed'
      // A record with this book's ISBN was applied: show the book as it is now.
      if (detail.value.result?.applied) books.applyDetail(await books.fetchDetail(props.book.id, true))
    } catch (e) {
      error.value = (e as Error).message
    }
  },
)

watch(rows, (list) => (checked.value = new Set(list.filter((r) => defaultChecked(props.book, r)).map((r) => r.key))))

function toggle(key: string) {
  const next = new Set(checked.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  checked.value = next
}

function searchAgain() {
  const text = query.value.trim()
  if (text) start(text)
}

const changeCount = computed(() => rows.value.filter((r) => checked.value.has(r.key)).length)

async function apply() {
  const c = current.value
  if (!c) return
  const fields: MetadataValues = {}
  let coverUrl: string | null = null
  for (const row of rows.value) {
    if (!checked.value.has(row.key)) continue
    if (row.key === 'cover') coverUrl = c.cover_url
    else for (const f of row.fields) fields[f as MetadataField] = c.meta[f as MetadataField] ?? null
  }
  applying.value = true
  error.value = null
  try {
    const res = await booksApi.applyEnrichment(props.book.id, {
      provider: c.provider,
      fields,
      cover_url: coverUrl,
    })
    books.applyDetail(res.book)
    if (res.job) {
      jobs.upsert(res.job)
      jobs.poke()
    }
    open.value = false
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    applying.value = false
  }
}

function sub(c: Candidate, i: number): string {
  const parts = [c.meta.publisher, c.meta.published_year].filter(Boolean).join(', ')
  const note = i === 0 && c.score >= 0.9 ? 'best match' : c.note ?? (c.cover_url ? 'has cover' : null)
  return [parts, note].filter(Boolean).join(' · ') || (languageName(str(c.meta.language)) ?? '')
}

function str(v: unknown): string | null {
  return v === null || v === undefined ? null : String(v)
}

const appliedNote = computed(() => {
  const r = detail.value?.result
  const applied = r?.applied_fields ?? []
  if (searching.value || !r?.applied || !applied.length) return null
  const fields = applied.filter((f) => f !== 'cover').map((f) => FIELD_LABELS[f] ?? f)
  const cover = applied.includes('cover')
  // The cover may come from another record of the same edition, so it is named apart.
  if (!fields.length) return 'Same ISBN as this book: added a cover.'
  const list = fields.length > 1 ? `${fields.slice(0, -1).join(', ')} and ${fields.at(-1)}` : fields[0]
  return `Same ISBN as this book: filled in ${list} from ${r.applied_label ?? r.applied}${cover ? ', and a cover' : ''}.`
})

const FIELD_LABELS: Record<string, string> = {
  published_year: 'year',
  series_index: 'series number',
  isbn: 'ISBN',
}

const subtitle = computed(() => [props.book.title, props.book.author].filter(Boolean).join(' · '))
const brokenThumbs = ref(new Set<string>())
</script>

<template>
  <BaseDialog v-model:open="open" title="Find metadata" :description="subtitle" :width="920">
    <div class="enrich -mx-7 -mt-1 flex min-h-0 flex-1 border-y-[0.5px] border-line max-md:flex-col">
      <!-- Candidates ------------------------------------------------------------------------- -->
      <div class="flex w-[264px] flex-none flex-col border-r-[0.5px] border-line py-4 max-md:w-auto max-md:border-r-0 max-md:border-b-[0.5px]">
        <div class="label-caps px-5 pb-2" aria-live="polite">
          <template v-if="searching">Searching…</template>
          <template v-else>{{ candidates.length }} {{ candidates.length === 1 ? 'match' : 'matches' }}</template>
        </div>

        <div class="min-h-0 flex-1 overflow-y-auto max-md:max-h-48">
          <template v-if="searching">
            <div v-for="i in 3" :key="i" class="flex items-center gap-3 px-5 py-3" aria-hidden="true">
              <span class="skeleton h-[54px] w-9" :style="{ animationDelay: `${i * 120}ms` }" />
              <span class="flex flex-1 flex-col gap-2">
                <span class="skeleton h-3 w-3/4" :style="{ animationDelay: `${i * 120}ms` }" />
                <span class="skeleton h-2.5 w-1/2" :style="{ animationDelay: `${i * 120}ms` }" />
              </span>
            </div>
            <p class="px-5 pt-1 text-[12px] text-ink-muted">{{ live?.progress_message ?? 'Waiting in the queue' }}</p>
          </template>
          <template v-else>
            <button
              v-for="(c, i) in candidates"
              :key="`${c.provider}:${c.provider_id}`"
              type="button"
              class="cand"
              :aria-pressed="selected === i"
              @click="selected = i"
            >
              <span class="thumb">
                <img
                  v-if="c.cover_url && !brokenThumbs.has(c.cover_url)"
                  :src="c.cover_url"
                  alt=""
                  loading="lazy"
                  referrerpolicy="no-referrer"
                  @error="brokenThumbs = new Set([...brokenThumbs, c.cover_url!])"
                />
                <span v-else class="thumb-ph" />
              </span>
              <span class="min-w-0">
                <span class="block truncate text-[13px]">{{ c.provider_label }}</span>
                <span class="mt-0.5 block truncate text-[12px] text-ink-muted">{{ sub(c, i) }}</span>
              </span>
            </button>
            <p v-if="!candidates.length && !error" class="font-display px-5 py-2 text-[15px] italic text-ink-muted">
              No matches. Try the title and the author's surname, or an ISBN.
            </p>
            <p v-if="failedProviders.length" class="px-5 pt-3 text-[12px] text-ink-muted">
              {{ failedProviders.join(', ') }} did not answer; try again later.
            </p>
          </template>
        </div>

        <form class="px-5 pt-3" @submit.prevent="searchAgain">
          <label for="enrich-q" class="label-caps">Search again</label>
          <input
            id="enrich-q"
            v-model="query"
            type="text"
            enterkeyhint="search"
            class="field font-display mt-1 text-[15px]"
            placeholder="Title, author or ISBN"
            autocomplete="off"
            :data-autofocus="''"
          />
        </form>
      </div>

      <!-- Comparison -------------------------------------------------------------------------- -->
      <div class="min-h-0 min-w-0 flex-1 overflow-y-auto px-7 py-4">
        <p v-if="appliedNote && !error" class="applied mb-3 text-[13px]" role="status">{{ appliedNote }}</p>
        <p v-if="error" class="text-[13px] text-danger" role="alert">{{ error }}</p>
        <div v-else-if="searching" class="flex h-full min-h-40 items-center justify-center">
          <span class="font-display text-[17px] italic text-ink-muted">Looking it up…</span>
        </div>
        <table v-else-if="current" class="w-full border-collapse text-[14px]">
          <thead>
            <tr class="text-left text-[12px] text-ink-muted">
              <th class="w-10 pb-2.5 font-normal"><span class="sr-only">Use</span></th>
              <th class="w-[92px] pb-2.5 font-normal">Field</th>
              <th class="pb-2.5 pr-3 font-normal">Now</th>
              <th class="px-2 pb-2.5 font-normal">
                <a v-if="current.url" :href="current.url" target="_blank" rel="noopener noreferrer" class="hover:text-ink">
                  {{ current.provider_label }}
                </a>
                <template v-else>{{ current.provider_label }}</template>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.key" class="border-t-[0.5px] border-line align-top">
              <td class="py-3">
                <input
                  type="checkbox"
                  class="h-[18px] w-[18px] accent-accent disabled:opacity-30"
                  :checked="checked.has(row.key)"
                  :disabled="row.next === null || row.same"
                  :aria-label="`Use ${row.label.toLowerCase()}`"
                  @change="toggle(row.key)"
                />
              </td>
              <td class="py-3 text-ink-muted">{{ row.label }}</td>
              <td class="py-3 pr-3" :class="row.long ? 'text-[13px] leading-[1.55]' : ''">
                <template v-if="row.key === 'cover'">
                  <span class="cover-box">
                    <img v-if="book.has_cover" :src="booksApi.coverUrl(book.id, book.cover_version)" alt="Current cover" />
                    <span v-else class="text-ink-faint">—</span>
                  </span>
                </template>
                <span v-else-if="row.now === null" class="text-ink-faint">—</span>
                <span v-else :class="[row.serif ? 'font-display' : '', row.long ? 'line-clamp-4' : '']">{{ row.now }}</span>
              </td>
              <td class="px-2 py-3 transition-colors duration-[120ms]" :class="checked.has(row.key) ? 'cell-on' : ''">
                <template v-if="row.key === 'cover'">
                  <span class="cover-box">
                    <img :src="current.cover_url!" alt="Cover from this record" referrerpolicy="no-referrer" />
                  </span>
                </template>
                <span v-else-if="row.next === null" class="text-ink-faint">{{ row.long ? 'None in this record' : '—' }}</span>
                <template v-else>
                  <span :class="[row.serif ? 'font-display' : '', row.long ? 'line-clamp-6 text-[13px] leading-[1.55]' : '', row.same ? 'text-ink-muted' : '']">{{ row.next }}</span>
                  <span v-if="row.same" class="ml-1.5 text-[12px] text-ink-muted">same</span>
                  <span v-else-if="row.hint" class="ml-1.5 text-[12px] text-ink-muted">{{ row.hint }}</span>
                </template>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-else-if="!candidates.length" class="text-[13px] text-ink-muted">
          Lookups use the providers turned on in
          <RouterLink :to="{ name: 'settings', hash: '#metadata' }" class="link text-[14px]" @click="open = false">Settings</RouterLink>.
        </p>
      </div>
    </div>

    <template #footer>
      <InfoTip
        label="What applying does"
        text="Changes are written into the EPUB too, so your Kindle shows them. The original file stays as it is."
      />
      <button type="button" class="link px-2 text-[15px]" @click="open = false">Cancel</button>
      <button type="button" class="btn btn-primary min-w-32" :disabled="!changeCount || applying" @click="apply">
        {{ changeCount ? `Apply ${changeCount} ${changeCount === 1 ? 'change' : 'changes'}` : 'Apply' }}
      </button>
    </template>
  </BaseDialog>
</template>

<style scoped>
.enrich {
  height: min(520px, calc(80vh - 170px));
}
@media (max-width: 767px) {
  .enrich {
    height: auto;
    max-height: calc(80vh - 170px);
    overflow-y: auto;
  }
}
.cand {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 12px;
  padding: 10px 20px;
  text-align: left;
  transition: background-color var(--duration-hover) var(--ease-calm);
}
.cand:hover {
  background: color-mix(in srgb, var(--color-highlight) 55%, transparent);
}
.cand[aria-pressed='true'] {
  background: var(--color-highlight);
  box-shadow: inset 2px 0 0 var(--color-accent);
}
.thumb {
  position: relative;
  flex: none;
  width: 36px;
  height: 54px;
  overflow: hidden;
  border-radius: 1px;
  background: var(--color-ground-sunk);
  box-shadow: 0 0 0 0.5px rgb(31 27 22 / 0.18);
}
.thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.thumb-ph {
  position: absolute;
  left: 8px;
  right: 8px;
  top: 24px;
  height: 2px;
  background: var(--color-line-strong);
}
.cover-box {
  display: inline-block;
  width: 48px;
  height: 72px;
  overflow: hidden;
  border-radius: 1px;
  vertical-align: top;
}
.cover-box img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  box-shadow: 0 0 0 0.5px rgb(31 27 22 / 0.18);
}
.applied {
  border-left: 2px solid var(--color-accent);
  padding: 2px 0 2px 10px;
  color: var(--color-ink-muted);
}
.cell-on {
  background: var(--color-highlight);
}
.skeleton {
  display: block;
  border-radius: 1px;
  background: var(--color-ground-sunk);
  animation: breathe 1.4s var(--ease-calm) infinite;
}
@keyframes breathe {
  50% {
    opacity: 0.45;
  }
}
@media (prefers-reduced-motion: reduce) {
  .skeleton {
    animation: none;
  }
}
</style>
