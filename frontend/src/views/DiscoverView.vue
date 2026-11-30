<script setup lang="ts">
// Discover (SPEC §3.10): search open catalogues of public-domain books and add one to the active
// library. Search reads the server's local copy of each catalogue; Add queues a `fetch` job.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { discoverApi, type DiscoverResult, type DiscoverSource, type Job } from '@/api'
import InfoTip from '@/components/InfoTip.vue'
import NavToggle from '@/components/NavToggle.vue'
import { euNoteText, fetchJobFor, formatLabel, metaLine, rowState } from '@/lib/discover'
import { languageName, plural } from '@/lib/format'
import { placeholderFor } from '@/lib/placeholder'
import { isActive, useJobsStore } from '@/stores/jobs'
import { useLibrariesStore } from '@/stores/libraries'

const PAGE = 30
const LANGUAGES = [
  { code: '', label: 'Any language' },
  { code: 'pl', label: 'Polish' },
  { code: 'en', label: 'English' },
  { code: 'de', label: 'German' },
  { code: 'fr', label: 'French' },
]

const route = useRoute()
const router = useRouter()
const libraries = useLibrariesStore()
const jobs = useJobsStore()

// Books go into the active library (the one last open), at the root or the folder it came from.
const library = computed(() => libraries.active ?? libraries.items[0] ?? null)
const folderId = computed(() => {
  const f = Number(route.query.folder)
  return Number.isInteger(f) && f > 0 ? f : null
})

const sources = ref<DiscoverSource[]>([])
const enabled = computed(() => sources.value.filter((s) => s.enabled))
const chosen = ref<string[]>([]) // empty = all enabled sources
const language = ref(typeof route.query.lang === 'string' ? route.query.lang : '')
const draft = ref(typeof route.query.q === 'string' ? route.query.q : '')
const query = ref(draft.value.trim())

const items = ref<DiscoverResult[]>([])
const total = ref(0)
const pending = ref<string[]>([])
const loading = ref(false)
const error = ref<string | null>(null)
const searched = ref(false)
const formats = ref<Record<number, string>>({})
const adding = ref(new Set<number>())
const addErrors = ref<Record<number, string>>({})

async function loadSources() {
  try {
    sources.value = await discoverApi.sources()
  } catch (e) {
    error.value = (e as Error).message
  }
}

let controller: AbortController | null = null
async function search(more = false) {
  controller?.abort()
  if (!query.value) {
    items.value = []
    total.value = 0
    searched.value = false
    return
  }
  const ctl = (controller = new AbortController())
  loading.value = true
  try {
    const page = await discoverApi.search(
      {
        q: query.value,
        library_id: library.value?.id,
        source: chosen.value.length ? chosen.value : undefined,
        language: language.value || undefined,
        limit: PAGE,
        offset: more ? items.value.length : 0,
      },
      ctl.signal,
    )
    // Previous results stay on screen until the new ones arrive (§3.9).
    items.value = more ? [...items.value, ...page.items] : page.items
    total.value = page.total
    pending.value = page.pending_sources
    searched.value = true
    error.value = null
  } catch (e) {
    if ((e as Error).name !== 'AbortError') error.value = (e as Error).message
  } finally {
    if (controller === ctl) loading.value = false
  }
}

let timer: ReturnType<typeof setTimeout> | undefined
watch(draft, (v) => {
  clearTimeout(timer)
  timer = setTimeout(() => (query.value = v.trim()), 120) // debounce (§3.9)
})
watch([query, language, chosen, () => library.value?.id], () => {
  search()
  const q = { ...route.query, q: query.value || undefined, lang: language.value || undefined }
  router.replace({ query: q })
})

function toggleSource(name: string) {
  const all = enabled.value.map((s) => s.name)
  const current = chosen.value.length ? chosen.value : all
  const next = current.includes(name) ? current.filter((n) => n !== name) : [...current, name]
  // Every source (or none) chosen means "all".
  chosen.value = next.length === all.length || !next.length ? [] : next
}
const isChosen = (name: string) => !chosen.value.length || chosen.value.includes(name)

// --- Adding --------------------------------------------------------------------------------

const fetchJobs = computed(() => jobs.items.filter((j) => j.type === 'fetch'))
function jobFor(r: DiscoverResult): Job | null {
  return library.value ? fetchJobFor(fetchJobs.value, r.id, library.value.id) : null
}

async function add(r: DiscoverResult) {
  if (!library.value) return
  adding.value = new Set([...adding.value, r.id])
  const next = { ...addErrors.value }
  delete next[r.id]
  addErrors.value = next
  try {
    await discoverApi.fetch({
      library_id: library.value.id,
      entry_id: r.id,
      folder_id: folderId.value,
      format: formats.value[r.id] ?? r.formats[0],
    })
    await jobs.refresh()
  } catch (e) {
    addErrors.value = { ...addErrors.value, [r.id]: (e as Error).message }
  } finally {
    const s = new Set(adding.value)
    s.delete(r.id)
    adding.value = s
  }
}

// Poll quickly while a download or a catalogue sync runs; refresh what they change when done.
const working = computed(() =>
  jobs.items.some((j) => (j.type === 'fetch' || j.type === 'catalog_sync') && isActive(j)),
)
let release: (() => void) | null = null
watch(
  working,
  (now, before) => {
    if (now && !release) release = jobs.watchFast()
    else if (!now && release) {
      release()
      release = null
    }
    if (before && !now) {
      libraries.refresh().catch(() => {})
      loadSources().then(() => search())
    }
  },
  { immediate: true },
)

onMounted(async () => {
  jobs.start()
  await loadSources()
  search()
})
onBeforeUnmount(() => {
  release?.()
  clearTimeout(timer)
  controller?.abort()
})

// --- Presentation --------------------------------------------------------------------------

// Sources without a catalogue yet; one whose download failed shows its error instead.
const pendingLabels = computed(() =>
  pending.value
    .map((n) => sources.value.find((s) => s.name === n))
    .filter((s): s is DiscoverSource => !!s && !s.last_error && !s.syncing)
    .map((s) => s.label),
)
const syncing = computed(() => sources.value.some((s) => s.enabled && s.syncing))
const brokenSources = computed(() => enabled.value.filter((s) => s.last_error && !s.entry_count))
const failedCovers = ref(new Set<number>())

function coverStyle(r: DiscoverResult) {
  const p = placeholderFor(`${r.title}\u0000${r.author ?? ''}`)
  return { background: r.cover_color ?? p.background }
}

function licenseTip(r: DiscoverResult): string {
  return [r.license && `Licence: ${r.license}.`, r.subjects && `Subjects: ${r.subjects}.`]
    .filter(Boolean)
    .join(' ')
}
</script>

<template>
  <div class="px-14 pb-24 pt-7 max-md:px-4 max-md:pt-4">
    <header class="flex items-end gap-3">
      <NavToggle class="mb-1.5" />
      <h1 class="page-title font-display flex flex-1 items-center text-[40px] leading-[1.1] text-ink max-sm:text-[30px]">
        Discover
        <InfoTip
          label="About Discover"
          text="Public-domain and freely licensed books from open libraries. The catalogues are kept on this server and refreshed weekly, so searching never waits on the internet; only adding a book downloads it."
        />
      </h1>
    </header>

    <div class="max-w-[920px]">
      <p v-if="!library && libraries.loaded" class="mt-8 text-[15px] text-ink-muted">
        Create a library first; found books are added to it.
      </p>

      <template v-else>
        <div class="mt-7 flex flex-wrap items-end gap-x-6 gap-y-4">
          <label class="min-w-[240px] flex-[1_1_320px]">
            <span class="sr-only">Search open libraries</span>
            <input
              v-model="draft"
              type="search"
              class="field font-display w-full text-[19px]"
              placeholder="Title or author…"
              autofocus
              @keydown.esc="draft = ''"
            />
          </label>
          <select v-model="language" class="field !w-auto text-[13px]" aria-label="Language">
            <option v-for="l in LANGUAGES" :key="l.code" :value="l.code">{{ l.label }}</option>
          </select>
        </div>

        <div class="mt-4 flex flex-wrap items-center gap-2">
          <button
            v-for="s in enabled"
            :key="s.name"
            type="button"
            class="chip"
            :class="{ 'is-on': isChosen(s.name) }"
            :aria-pressed="isChosen(s.name)"
            @click="toggleSource(s.name)"
          >
            {{ s.label }}
          </button>
          <span class="ml-auto text-[13px] text-ink-muted">
            Adds to
            <RouterLink v-if="library" :to="{ name: 'library', params: { slug: library.slug } }" class="link text-[15px]">
              {{ library.name }}
            </RouterLink>
          </span>
        </div>

        <p v-if="error" class="mt-6 text-[14px] text-danger" role="alert">{{ error }}</p>
        <p v-if="sources.length && !enabled.length" class="mt-6 text-[14px] text-ink-muted">
          Every source is turned off.
          <RouterLink :to="{ name: 'settings', hash: '#discover' }" class="link text-[15px]">Turn one on in Settings</RouterLink>
        </p>
        <p v-if="syncing || pendingLabels.length" class="mt-6 text-[14px] text-ink-muted" role="status">
          <template v-if="syncing">Downloading the catalogue of {{ enabled.filter((s) => s.syncing).map((s) => s.label).join(' and ') }}; results appear when it is ready.</template>
          <template v-else>
            The catalogue of {{ pendingLabels.join(' and ') }} is not downloaded yet.
            <RouterLink :to="{ name: 'settings', hash: '#discover' }" class="link text-[15px]">Settings</RouterLink>
          </template>
        </p>
        <p v-for="s in brokenSources" :key="s.name" class="mt-2 text-[14px] text-danger">
          {{ s.last_error }}
          <RouterLink :to="{ name: 'settings', hash: '#discover' }" class="link ml-1 text-[15px]">Settings</RouterLink>
        </p>

        <p v-if="!query" class="mt-10 max-w-[52ch] text-[15px] text-ink-muted">
          Search {{ enabled.map((s) => s.label).join(' and ') || 'the open libraries' }} by title or author.
          Polish letters are optional: <span class="italic">zeromski</span> finds Żeromski.
        </p>
        <p v-else-if="searched && !items.length && !loading" class="mt-10 text-[15px] text-ink-muted">
          Nothing found for “{{ query }}”.
        </p>

        <template v-if="query && items.length">
          <p class="label-caps mb-1 mt-9" aria-live="polite">{{ plural(total, 'book', 'books') }}</p>
          <ul class="results" :class="{ 'is-stale': loading }">
            <li v-for="r in items" :key="r.id" class="result">
              <a
                :href="r.url ?? undefined"
                target="_blank"
                rel="noopener noreferrer"
                class="thumb"
                :style="coverStyle(r)"
                :aria-label="`${r.title} on ${r.source_label}`"
                tabindex="-1"
              >
                <img
                  v-if="r.cover_url && !failedCovers.has(r.id)"
                  :src="r.cover_url"
                  alt=""
                  loading="lazy"
                  decoding="async"
                  referrerpolicy="no-referrer"
                  @error="failedCovers = new Set([...failedCovers, r.id])"
                />
              </a>
              <div class="min-w-0 flex-1">
                <h2 class="font-display truncate text-[19px] font-normal leading-tight text-ink">
                  <a v-if="r.url" :href="r.url" target="_blank" rel="noopener noreferrer" class="hover:text-accent">{{ r.title }}</a>
                  <template v-else>{{ r.title }}</template>
                </h2>
                <p v-if="r.author" class="font-display mt-0.5 truncate text-[16px] italic text-ink-muted">{{ r.author }}</p>
                <p class="mt-1.5 flex items-center text-[13px] text-ink-muted">
                  <span class="truncate">{{ metaLine(r, languageName) }}</span>
                  <InfoTip v-if="licenseTip(r)" :label="`About this book on ${r.source_label}`" :text="licenseTip(r)" />
                </p>
                <p v-if="r.eu_note" class="flex items-center text-[13px] text-ink-muted">
                  May still be protected in the EU
                  <InfoTip label="About copyright in the EU" :text="euNoteText(r)" />
                </p>
              </div>

              <div class="action">
                <template v-if="rowState(r, jobFor(r)).kind === 'owned'">
                  <RouterLink
                    :to="{ name: 'book', params: { id: (rowState(r, jobFor(r)) as { bookId: number }).bookId } }"
                    class="link text-[15px]"
                  >
                    In library
                  </RouterLink>
                </template>
                <template v-else-if="rowState(r, jobFor(r)).kind === 'working'">
                  <span class="text-[13px] text-ink-muted" role="status">
                    {{ jobFor(r)?.status === 'queued' ? 'Waiting…' : jobFor(r)?.progress_message ?? 'Downloading…' }}
                  </span>
                  <span class="progress" aria-hidden="true">
                    <span :style="{ transform: `scaleX(${Math.max(0.04, jobFor(r)?.progress ?? 0)})` }" />
                  </span>
                </template>
                <template v-else>
                  <div class="flex items-center gap-2">
                    <select
                      v-if="r.formats.length > 1"
                      v-model="formats[r.id]"
                      class="field !w-auto text-[13px]"
                      :aria-label="`Format of ${r.title}`"
                    >
                      <option :value="undefined">{{ formatLabel(r.formats[0] ?? 'epub') }}</option>
                      <option v-for="f in r.formats.slice(1)" :key="f" :value="f">{{ formatLabel(f) }}</option>
                    </select>
                    <button
                      type="button"
                      class="btn btn-secondary"
                      :disabled="adding.has(r.id)"
                      @click="add(r)"
                    >
                      {{ rowState(r, jobFor(r)).kind === 'failed' ? 'Try again' : 'Add' }}
                    </button>
                  </div>
                  <span
                    v-if="addErrors[r.id] || rowState(r, jobFor(r)).kind === 'failed'"
                    class="max-w-[260px] text-right text-[12px] text-danger"
                    role="alert"
                  >
                    {{ addErrors[r.id] ?? jobFor(r)?.error_message }}
                  </span>
                </template>
              </div>
            </li>
          </ul>
          <button v-if="items.length < total" type="button" class="link mt-5 text-[15px]" @click="search(true)">
            Show more
          </button>
        </template>
      </template>
    </div>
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
.chip {
  height: 30px;
  padding: 0 12px;
  border: 0.5px solid var(--color-line-strong);
  border-radius: 2px;
  font-size: 13px;
  color: var(--color-ink-muted);
  transition:
    color 120ms cubic-bezier(0.2, 0.7, 0.2, 1),
    background-color 120ms cubic-bezier(0.2, 0.7, 0.2, 1);
}
.chip.is-on {
  background: var(--color-ground-raised);
  border-color: var(--color-accent);
  color: var(--color-ink);
}
.results {
  transition: opacity 160ms cubic-bezier(0.2, 0.7, 0.2, 1);
}
.results.is-stale {
  opacity: 0.6;
}
.result {
  display: flex;
  align-items: center;
  gap: 18px;
  padding: 14px 0;
  border-bottom: 0.5px solid var(--color-line);
}
.thumb {
  flex: none;
  width: 56px;
  height: 84px;
  overflow: hidden;
  border-radius: 2px;
}
.thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.action {
  flex: none;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 6px;
  min-width: 120px;
}
.progress {
  display: block;
  width: 120px;
  height: 2px;
  background: var(--color-line);
  overflow: hidden;
}
.progress > span {
  display: block;
  height: 100%;
  background: var(--color-accent);
  transform-origin: left;
  transition: transform 240ms cubic-bezier(0.2, 0.7, 0.2, 1);
}
@media (max-width: 560px) {
  .result {
    flex-wrap: wrap;
  }
  .action {
    width: 100%;
    align-items: flex-start;
    padding-left: 74px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .progress > span,
  .results {
    transition: none;
  }
}
</style>
