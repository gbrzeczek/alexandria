<script setup lang="ts">
import {
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuPortal,
  DropdownMenuRoot,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from 'reka-ui'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { booksApi, clipsApi, kindleApi, type BookDetail, type BookUpdate, type ConvertMode, type SendLog } from '@/api'
import AppIcon from '@/components/AppIcon.vue'
import BookCover from '@/components/BookCover.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import ConvertDialog from '@/components/ConvertDialog.vue'
import CoverDialog from '@/components/CoverDialog.vue'
import EnrichDialog from '@/components/EnrichDialog.vue'
import HintTip from '@/components/HintTip.vue'
import InfoTip from '@/components/InfoTip.vue'
import MoveCopyDialog, { type MoveCopyMode } from '@/components/MoveCopyDialog.vue'
import NavToggle from '@/components/NavToggle.vue'
import SendDialog from '@/components/SendDialog.vue'
import SendHistory from '@/components/SendHistory.vue'
import { formatBytes, formatDate, formatRelative, languageName } from '@/lib/format'
import { badgeLabel } from '@/lib/send'
import { useBooksStore } from '@/stores/books'
import { useFoldersStore } from '@/stores/folders'
import { isActive, useJobsStore } from '@/stores/jobs'
import { useOfflineStore } from '@/stores/offline'
import { useLibrariesStore } from '@/stores/libraries'

const route = useRoute()
const router = useRouter()
const books = useBooksStore()
const libraries = useLibrariesStore()
const folders = useFoldersStore()
const jobs = useJobsStore()
const offline = useOfflineStore()
const savedOffline = computed(() => offline.books.get(id.value) ?? null)
const savedBytes = computed(() => (savedOffline.value ? savedOffline.value.epub_bytes + savedOffline.value.cover_bytes : 0))

const id = computed(() => Number(route.params.id))
const error = ref<string | null>(null)
const editing = ref(false)
const detail = computed<BookDetail | null>(() => books.details.get(id.value) ?? null)

// --- Web clips: clip the page again (a new book, next to this one) --------------------------

const reclip = ref<{ state: 'idle' | 'sending' | 'queued' | 'error'; message: string | null }>({
  state: 'idle',
  message: null,
})
watch(id, () => (reclip.value = { state: 'idle', message: null }))

async function clipAgain() {
  const d = detail.value
  if (!d?.source?.url || !d.source.ref.startsWith('web:')) return
  reclip.value = { state: 'sending', message: null }
  try {
    const res = await clipsApi.clip({ url: d.source.url, library_id: d.library_id, folder_id: d.folder_id, again: true })
    if (res.job) jobs.upsert(res.job)
    reclip.value = { state: 'queued', message: null }
  } catch (e) {
    reclip.value = { state: 'error', message: (e as Error).message }
  }
}
// Grid summary renders title and cover instantly while the detail loads.
const summary = computed(() => detail.value ?? books.byId.get(id.value) ?? null)
const library = computed(() => (summary.value ? libraries.byId(summary.value.library_id) : null))

watch(
  id,
  async (bookId) => {
    error.value = null
    editing.value = false
    try {
      await books.fetchDetail(bookId, true)
    } catch (e) {
      error.value = (e as Error).message
    }
  },
  { immediate: true },
)

watch(
  library,
  (lib) => {
    if (!lib) return
    libraries.activeSlug = lib.slug
    if (!folders.byLibrary[lib.id]) folders.load(lib.id).catch(() => {})
  },
  { immediate: true },
)

const metaLine = computed(() => {
  const d = detail.value
  if (!d) return []
  return [
    d.series ? `${d.series}${d.series_index != null ? ` ${d.series_index}` : ''}` : null,
    d.publisher,
    d.published_year ? String(d.published_year) : null,
    languageName(d.language),
    d.format.toUpperCase(),
    d.asset.epub_ready ? 'EPUB ready' : null,
  ].filter((x): x is string => !!x)
})

// --- Conversion --------------------------------------------------------------------------------

const job = computed(() => jobs.latestForBook(id.value))
const converting = computed(() => {
  const s = summary.value?.conversion_status
  return s === 'queued' || s === 'converting' || (job.value ? isActive(job.value) : false)
})

// Poll fast while this book converts, so progress moves live.
let releaseFast: (() => void) | null = null
watch(
  converting,
  (on) => {
    if (on && !releaseFast) releaseFast = jobs.watchFast()
    else if (!on && releaseFast) {
      releaseFast()
      releaseFast = null
    }
  },
  { immediate: true },
)
onBeforeUnmount(() => releaseFast?.())

const epubState = computed(() => {
  const d = detail.value
  if (!d) return null
  const j = job.value
  const status = d.conversion_status
  if (j?.status === 'running' || status === 'converting') {
    return {
      kind: 'converting' as const,
      right: `${Math.round((j?.progress ?? 0) * 100)}%`,
      line: j?.progress_message ?? 'Converting',
    }
  }
  if (j?.status === 'queued' || status === 'queued') {
    return { kind: 'queued' as const, right: 'Queued', line: 'Waiting in the queue' }
  }
  if (status === 'failed' && !d.asset.epub_ready) {
    return {
      kind: 'failed' as const,
      right: 'Failed',
      line: j?.status === 'failed' ? (j.error_message ?? 'Conversion failed') : 'Conversion failed',
    }
  }
  if (d.asset.epub_ready) {
    const lastFailed = j?.status === 'failed' ? j.error_message : null
    return {
      kind: 'ready' as const,
      right: d.asset.epub_size_bytes ? formatBytes(d.asset.epub_size_bytes) : 'Ready',
      line: lastFailed ? `Ready; the last reconversion failed: ${lastFailed}` : 'Ready',
    }
  }
  return { kind: 'pending' as const, right: 'Not yet', line: 'Not converted yet' }
})

const convertOpen = ref(false)

// --- Metadata & cover --------------------------------------------------------------------------

const enrich = ref<{ open: boolean; jobId: number | null }>({ open: false, jobId: null })
const coverOpen = ref(false)
const metaJob = computed(() => jobs.latestForBook(id.value, 'enrich'))
const coverJob = computed(() => jobs.latestForBook(id.value, 'cover'))
const lookingUp = computed(() => !!metaJob.value && isActive(metaJob.value) && !enrich.value.open)
const fetchingCover = computed(() => !!coverJob.value && isActive(coverJob.value))

// "Review matches" from the Jobs view opens the dialog on that job's candidates.
watch(
  () => [route.query.enrich, detail.value?.id] as const,
  ([jobId, loaded]) => {
    if (!jobId || !loaded) return
    enrich.value = { open: true, jobId: Number(jobId) }
    router.replace({ query: { ...route.query, enrich: undefined } })
  },
  { immediate: true },
)

watch([lookingUp, fetchingCover], ([a, b]) => {
  if ((a || b) && !releaseFast) releaseFast = jobs.watchFast()
})

// --- Send to Kindle ----------------------------------------------------------------------------

const sendOpen = ref(false)
const sendStatus = ref<string | null>(null)
const history = ref<SendLog[]>([])
const retrying = ref(new Set<number>())
const sendJobs = computed(() =>
  jobs.items.filter((j) => j.type === 'send' && j.book_id === id.value && isActive(j)).length,
)
const sendingNow = computed(() => sendJobs.value > 0)

async function loadHistory() {
  try {
    history.value = (await kindleApi.bookLogs(id.value)).items
  } catch {
    history.value = []
  }
}
watch(id, () => loadHistory(), { immediate: true })
// A send finished: the history and badges change (the jobs store refreshes the detail).
watch(sendJobs, (now, before) => {
  if (now < before) loadHistory()
  if (now && !releaseFast) releaseFast = jobs.watchFast()
})

async function retrySend(log: SendLog) {
  if (log.kindle_target_id === null) return
  retrying.value = new Set([...retrying.value, log.id])
  try {
    await kindleApi.send(id.value, { kindle_target_id: log.kindle_target_id, compress_if_needed: true })
    sendStatus.value = `Sending again to ${log.target_name}`
    jobs.poke()
  } catch (e) {
    sendStatus.value = (e as Error).message
  } finally {
    const next = new Set(retrying.value)
    next.delete(log.id)
    retrying.value = next
  }
}

// --- Editing -----------------------------------------------------------------------------------

const saving = ref(false)
const draft = ref({
  title: '',
  author: '',
  series: '',
  published_year: '',
  language: '',
  isbn: '',
  publisher: '',
  description: '',
})
const titleInput = ref<HTMLInputElement | null>(null)

async function startEdit() {
  const d = detail.value
  if (!d) return
  draft.value = {
    title: d.title,
    author: d.author ?? '',
    series: d.series ?? '',
    published_year: d.published_year ? String(d.published_year) : '',
    language: d.language ?? '',
    isbn: d.isbn ?? '',
    publisher: d.publisher ?? '',
    description: d.description ?? '',
  }
  editing.value = true
  await nextTick()
  titleInput.value?.focus()
}

async function save(patch: BookUpdate) {
  const d = await booksApi.update(id.value, patch)
  books.applyDetail(d)
  jobs.poke() // the EPUB write-back runs as a job
  return d
}

async function saveEdit() {
  if (!draft.value.title.trim()) return
  saving.value = true
  error.value = null
  const year = draft.value.published_year.trim()
  try {
    await save({
      title: draft.value.title,
      author: draft.value.author,
      series: draft.value.series,
      published_year: year ? Number(year) : null,
      language: draft.value.language,
      isbn: draft.value.isbn,
      publisher: draft.value.publisher,
      description: draft.value.description,
    })
    editing.value = false
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    saving.value = false
  }
}

const notes = ref('')
watch(
  () => detail.value?.notes,
  (v) => (notes.value = v ?? ''),
  { immediate: true },
)
const notesState = ref<'idle' | 'saved' | 'error'>('idle')
async function saveNotes() {
  if ((detail.value?.notes ?? '') === notes.value) return
  try {
    await save({ notes: notes.value })
    notesState.value = 'saved'
    setTimeout(() => (notesState.value = 'idle'), 1800)
  } catch {
    notesState.value = 'error'
  }
}

async function toggleFavorite() {
  const d = detail.value
  if (!d) return
  books.patchLocal([d.id], { is_favorite: !d.is_favorite }) // optimistic
  try {
    await save({ is_favorite: !d.is_favorite })
  } catch (e) {
    books.patchLocal([d.id], { is_favorite: d.is_favorite })
    error.value = (e as Error).message
  }
}

// --- Move / copy / delete ------------------------------------------------------------------------

const moveCopy = ref({ open: false, mode: 'move' as MoveCopyMode })
async function afterMoveCopy() {
  await books.fetchDetail(id.value, true)
  if (library.value) folders.load(library.value.id).catch(() => {})
}

const confirmDelete = ref(false)
async function doDelete() {
  const d = detail.value
  if (!d) return
  await booksApi.remove(d.id)
  books.removeLocal([d.id])
  libraries.adjustCount(d.library_id, -1)
  libraries.adjustTrashCount(d.library_id, 1)
  const lib = libraries.byId(d.library_id)
  if (lib) folders.load(lib.id).catch(() => {})
  router.replace(lib ? { name: 'library', params: { slug: lib.slug } } : { name: 'home' })
}

function back() {
  if (window.history.state?.back) router.back()
  else if (library.value) router.push({ name: 'library', params: { slug: library.value.slug } })
}
</script>

<template>
  <article class="px-14 pb-24 pt-7 max-md:px-4 max-md:pt-4">
    <nav class="flex items-center gap-2 text-[13px] text-ink-muted" aria-label="Breadcrumb">
      <NavToggle />
      <button type="button" class="-ml-2 flex h-7 w-7 rotate-180 items-center justify-center hover:text-ink" aria-label="Back" @click="back">
        <AppIcon name="chevron" :size="14" />
      </button>
      <template v-if="library">
        <RouterLink :to="{ name: 'library', params: { slug: library.slug } }" class="hover:text-ink">
          {{ library.name }}
        </RouterLink>
        <template v-for="f in detail?.folder_path ?? []" :key="f.id">
          <span aria-hidden="true">/</span>
          <RouterLink :to="{ name: 'folder', params: { slug: library.slug, folderId: f.id } }" class="hover:text-ink">
            {{ f.name }}
          </RouterLink>
        </template>
      </template>
    </nav>

    <p v-if="error && !summary" class="pt-10 text-[14px] text-danger">{{ error }}</p>

    <div v-if="summary" class="mt-8 flex max-w-[1040px] flex-wrap gap-14">
      <div class="flex w-[220px] flex-none flex-col gap-3">
        <div class="detail-cover h-[330px] w-[220px]">
          <BookCover
            :book-id="summary.id"
            :title="summary.title"
            :author="summary.author"
            :has-cover="summary.has_cover"
            :cover-version="summary.cover_version"
            :cover-color="summary.cover_color"
            :progress="summary.reading_progress"
            mode="color"
            loading="eager"
          />
        </div>
        <button type="button" class="link self-start text-[15px]" :disabled="!detail || fetchingCover" @click="coverOpen = true">
          {{ fetchingCover ? 'Downloading cover…' : 'Change cover' }}
        </button>
      </div>

      <div class="min-w-0 flex-[1_1_380px]">
        <form v-if="editing" class="flex flex-col gap-4" @submit.prevent="saveEdit">
          <label class="flex flex-col gap-1">
            <span class="label-caps">Title</span>
            <input ref="titleInput" v-model="draft.title" class="field font-display text-[30px]" required />
          </label>
          <label class="flex flex-col gap-1">
            <span class="label-caps">Author</span>
            <input v-model="draft.author" class="field font-display text-[19px]" />
          </label>
          <div class="grid grid-cols-[2fr_1fr_1fr] gap-5 max-sm:grid-cols-1">
            <label class="flex flex-col gap-1">
              <span class="label-caps">Series</span>
              <input v-model="draft.series" class="field text-[14px]" />
            </label>
            <label class="flex flex-col gap-1">
              <span class="label-caps">Year</span>
              <input v-model="draft.published_year" class="field text-[14px] tabular-nums" inputmode="numeric" pattern="\d{1,4}" />
            </label>
            <label class="flex flex-col gap-1">
              <span class="label-caps">Language</span>
              <input v-model="draft.language" class="field text-[14px]" placeholder="pl" maxlength="16" />
            </label>
          </div>
          <div class="grid grid-cols-[2fr_1fr] gap-5 max-sm:grid-cols-1">
            <label class="flex flex-col gap-1">
              <span class="label-caps">Publisher</span>
              <input v-model="draft.publisher" class="field text-[14px]" maxlength="512" />
            </label>
            <label class="flex flex-col gap-1">
              <span class="label-caps">ISBN</span>
              <input v-model="draft.isbn" class="field text-[14px] tabular-nums" maxlength="32" />
            </label>
          </div>
          <label class="flex flex-col gap-1">
            <span class="label-caps">Description</span>
            <textarea v-model="draft.description" rows="5" class="field font-reading resize-y text-[15px] leading-relaxed" />
          </label>
          <p v-if="error" class="text-[13px] text-danger">{{ error }}</p>
          <div class="flex items-center gap-4">
            <button type="submit" class="btn btn-primary" :disabled="saving || !draft.title.trim()">Save</button>
            <button type="button" class="link text-[15px]" @click="editing = false">Cancel</button>
          </div>
        </form>

        <template v-else>
          <div class="flex items-start gap-4">
            <h1 class="font-display flex-1 text-[46px] font-normal leading-[1.05] text-ink max-sm:text-[34px]">{{ summary.title }}</h1>
            <button
              type="button"
              class="-mr-2 mt-1 flex h-11 w-11 items-center justify-center text-accent"
              :aria-label="summary.is_favorite ? 'Remove from favorites' : 'Add to favorites'"
              :aria-pressed="summary.is_favorite"
              @click="toggleFavorite"
            >
              <AppIcon name="heart" :size="22" :filled="summary.is_favorite" />
            </button>
          </div>
          <p v-if="summary.author" class="author font-display mt-2 inline-block text-[21px] italic text-ink">
            {{ summary.author }}
          </p>
          <div class="mt-3.5 flex min-h-5 flex-wrap gap-x-3.5 gap-y-1.5 text-[13px] text-ink-muted">
            <template v-for="(item, i) in metaLine" :key="item">
              <span v-if="i" aria-hidden="true">·</span><span>{{ item }}</span>
            </template>
          </div>

          <div class="mt-8 flex flex-wrap items-center gap-3">
            <RouterLink
              v-if="detail?.asset.epub_ready"
              :to="{ name: 'reader', params: { id: summary.id } }"
              class="btn btn-primary"
            >
              Read
            </RouterLink>
            <HintTip v-else :text="converting ? 'Readable once the EPUB is ready' : 'There is no EPUB yet; convert the book first'">
              <span class="btn btn-primary opacity-45" tabindex="0" aria-disabled="true">Read</span>
            </HintTip>
            <button type="button" class="btn btn-secondary" :disabled="!detail" @click="sendOpen = true">
              {{ sendingNow ? 'Sending…' : 'Send to Kindle' }}
            </button>
            <button type="button" class="link px-2.5 text-[16px]" :disabled="!detail" @click="startEdit">Edit</button>
            <button
              type="button"
              class="link px-2.5 text-[16px]"
              :disabled="!detail"
              @click="enrich = { open: true, jobId: lookingUp ? (metaJob?.id ?? null) : null }"
            >
              Find metadata
            </button>
            <DropdownMenuRoot>
              <DropdownMenuTrigger class="icon-btn text-ink-muted" aria-label="More actions">
                <AppIcon name="more" />
              </DropdownMenuTrigger>
              <DropdownMenuPortal>
                <DropdownMenuContent align="start" :side-offset="4" class="anim-pop panel z-40 min-w-48 p-1.5">
                  <DropdownMenuItem class="menu-item" @select="moveCopy = { open: true, mode: 'move' }">
                    Move to folder…
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    class="menu-item"
                    :disabled="libraries.items.length < 2"
                    @select="moveCopy = { open: true, mode: 'copy' }"
                  >
                    Copy to library…
                  </DropdownMenuItem>
                  <DropdownMenuItem class="menu-item" :disabled="converting || !detail" @select="convertOpen = true">
                    Reconvert…
                  </DropdownMenuItem>
                  <DropdownMenuItem v-if="detail?.asset.epub_ready" as-child class="menu-item">
                    <a :href="booksApi.epubUrl(summary.id)" download>Download EPUB</a>
                  </DropdownMenuItem>
                  <DropdownMenuItem as-child class="menu-item">
                    <a :href="booksApi.originalUrl(summary.id)" download>Download original</a>
                  </DropdownMenuItem>
                  <DropdownMenuSeparator class="my-1.5 h-px bg-line" />
                  <DropdownMenuItem class="menu-item text-danger" @select="confirmDelete = true">
                    Delete…
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenuPortal>
            </DropdownMenuRoot>
          </div>
          <p v-if="sendStatus" class="mt-3 text-[13px] text-ink-muted" role="status">{{ sendStatus }}</p>

          <p v-if="detail?.description" class="font-reading mt-8 max-w-[62ch] whitespace-pre-line text-[16px] leading-[1.75]">
            {{ detail.description }}
          </p>
          <p v-if="error" class="mt-4 text-[13px] text-danger">{{ error }}</p>
        </template>
      </div>
    </div>

    <div
      v-if="detail"
      class="mt-14 grid max-w-[1040px] grid-cols-[repeat(auto-fit,minmax(240px,1fr))] gap-10 border-t-[0.5px] border-line pt-7"
    >
      <section>
        <h2 class="label-caps mb-3.5">Files</h2>
        <div class="flex flex-col gap-3.5 text-[14px]">
          <div>
            <div class="flex justify-between gap-3">
              <span>Original</span>
              <span class="text-ink-muted">
                {{ detail.asset.original_format.toUpperCase() }} · {{ formatBytes(detail.asset.original_size_bytes) }}
              </span>
            </div>
            <div class="mt-0.5 flex items-center text-[12px] text-ink-muted">
              <span class="truncate">{{ detail.asset.original_filename }}</span>
              <InfoTip
                label="About the original file"
                :text="`Conversions always start from this file. Alexandria never modifies it. SHA-256 ${detail.asset.original_sha256.slice(0, 12)}…`"
              />
            </div>
          </div>
          <div v-if="epubState">
            <div class="flex justify-between gap-3">
              <span>EPUB</span>
              <span class="tabular-nums" :class="epubState.kind === 'failed' ? 'text-danger' : 'text-ink-muted'">
                {{ epubState.right }}
              </span>
            </div>
            <div
              v-if="epubState.kind === 'converting'"
              class="epub-progress mt-1.5"
              role="progressbar"
              :aria-valuenow="Math.round((job?.progress ?? 0) * 100)"
              aria-valuemin="0"
              aria-valuemax="100"
              aria-label="Conversion progress"
            >
              <div class="epub-progress-fill" :style="{ transform: `scaleX(${job?.progress ?? 0})` }" />
            </div>
            <div
              class="mt-0.5 flex items-center text-[12px]"
              :class="epubState.kind === 'failed' ? 'text-danger' : 'text-ink-muted'"
              aria-live="polite"
            >
              <span class="min-w-0" :class="{ truncate: epubState.kind === 'converting' }">{{ epubState.line }}</span>
              <InfoTip
                v-if="epubState.kind === 'ready'"
                label="About the EPUB"
                text="Made from the original and cleaned for Kindle: UTF-8 throughout, a checked table of contents and structure."
              />
              <InfoTip
                v-else-if="epubState.kind === 'pending' || epubState.kind === 'queued'"
                label="About conversion"
                :text="`Conversion runs in the background (${detail.asset.original_format === 'pdf' ? 'AI structured' : detail.asset.original_format === 'epub' ? 'UTF-8 and Kindle clean-up' : 'Calibre'}). The original is kept as is.`"
              />
            </div>
          </div>
          <div v-if="detail.asset.epub_ready || savedOffline">
            <div class="flex justify-between gap-3">
              <span>On this device</span>
              <span class="tabular-nums text-ink-muted">{{ savedOffline ? formatBytes(savedBytes) : 'Not saved' }}</span>
            </div>
            <div class="mt-0.5 flex items-center gap-2 text-[12px] text-ink-muted">
              <span class="min-w-0">
                {{ savedOffline ? 'Readable offline' : 'Saved for offline reading when you open it' }}
              </span>
              <button v-if="savedOffline" type="button" class="link text-[12px]" @click="offline.remove(id)">
                Remove
              </button>
            </div>
          </div>
          <div class="flex flex-wrap items-center gap-x-5 gap-y-1.5">
            <a v-if="detail.asset.epub_ready" class="link text-[15px]" :href="booksApi.epubUrl(detail.id)" download>
              Download EPUB
            </a>
            <button type="button" class="link text-[15px]" :disabled="converting" @click="convertOpen = true">
              Reconvert…
            </button>
            <RouterLink
              v-if="job && (converting || epubState?.kind === 'failed')"
              :to="{ name: 'jobs' }"
              class="link text-[15px]"
            >
              {{ converting ? 'View progress' : 'View log' }}
            </RouterLink>
            <a class="link text-[15px]" :href="booksApi.originalUrl(detail.id)" download>Download original</a>
          </div>
        </div>
      </section>

      <section>
        <h2 class="label-caps mb-3.5">Details</h2>
        <dl class="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-[14px]">
          <dt class="text-ink-muted">Added</dt>
          <dd>{{ formatDate(detail.created_at) }}</dd>
          <dt class="text-ink-muted">Folder</dt>
          <dd>
            <button type="button" class="link text-[15px]" @click="moveCopy = { open: true, mode: 'move' }">
              {{ detail.folder_path.at(-1)?.name ?? 'None' }}
            </button>
          </dd>
          <template v-if="detail.source">
            <dt class="text-ink-muted">From</dt>
            <dd>
              <a
                v-if="detail.source.url"
                :href="detail.source.url"
                target="_blank"
                rel="noopener noreferrer"
                class="link text-[15px]"
              >
                {{ detail.source.label }}
              </a>
              <template v-else>{{ detail.source.label }}</template>
              <template v-if="detail.source.ref.startsWith('web:') && detail.source.url">
                <button
                  v-if="reclip.state === 'idle' || reclip.state === 'error'"
                  type="button"
                  class="link ml-3 text-[15px]"
                  @click="clipAgain"
                >
                  Clip again
                </button>
                <span v-else-if="reclip.state === 'sending'" class="ml-3 text-ink-muted">Clipping…</span>
                <span v-else class="ml-3 text-ink-muted">
                  Added as a new book when done ·
                  <RouterLink :to="{ name: 'jobs' }" class="link text-[15px]">Jobs</RouterLink>
                </span>
                <InfoTip
                  label="About clipping again"
                  text="Downloads the page again and adds it as a new book, so you can compare and remove the old one. Useful after the article was updated."
                />
                <span v-if="reclip.state === 'error'" class="mt-0.5 block text-[12px] text-danger">{{ reclip.message }}</span>
              </template>
            </dd>
          </template>
          <template v-if="detail.also_in.length">
            <dt class="text-ink-muted">Also in</dt>
            <dd class="flex flex-wrap gap-x-2">
              <RouterLink
                v-for="ref in detail.also_in"
                :key="ref.book_id"
                :to="{ name: 'book', params: { id: ref.book_id } }"
                class="link text-[15px]"
              >
                {{ ref.library_name }}
              </RouterLink>
            </dd>
          </template>
          <template v-if="detail.sends.length">
            <dt class="text-ink-muted">Kindle</dt>
            <dd class="flex flex-col gap-0.5">
              <span v-for="b in detail.sends" :key="b.kindle_target_id ?? b.target_name ?? b.sent_at" :class="b.status === 'sent' ? '' : 'text-danger'">
                {{ badgeLabel(b) }}
              </span>
            </dd>
          </template>
          <dt class="text-ink-muted">ISBN</dt>
          <dd>
            <span v-if="detail.isbn" class="tabular-nums">{{ detail.isbn }}</span>
            <button v-else type="button" class="link text-[15px]" @click="startEdit">Add</button>
          </dd>
          <dt class="text-ink-muted">Metadata</dt>
          <dd class="flex items-center" aria-live="polite">
            <span v-if="lookingUp" class="text-ink-muted">Looking up…</span>
            <span v-else-if="detail.enriched_at" class="text-ink-muted">Checked {{ formatRelative(detail.enriched_at) }}</span>
            <button v-else type="button" class="link text-[15px]" @click="enrich = { open: true, jobId: null }">Look up</button>
            <InfoTip
              label="Where the metadata comes from"
              text="From the file itself, then Biblioteka Narodowa, Google Books and Open Library (Settings › Metadata). Fields you typed are never replaced automatically."
            />
          </dd>
        </dl>
      </section>

      <section>
        <div class="flex items-center justify-between">
          <label for="notes" class="label-caps">Notes</label>
          <span class="text-[12px] text-ink-muted transition-opacity duration-200" :class="notesState === 'idle' ? 'opacity-0' : 'opacity-100'">
            {{ notesState === 'error' ? 'Not saved' : 'Saved' }}
          </span>
        </div>
        <textarea
          id="notes"
          v-model="notes"
          rows="3"
          class="field font-display mt-1.5 resize-y text-[16px]"
          placeholder="Edition, translator, where it came from…"
          @blur="saveNotes"
        />
      </section>
    </div>

    <section v-if="detail && history.length" class="mt-12 max-w-[1040px]" aria-labelledby="history-h">
      <h2 id="history-h" class="label-caps mb-1.5">Delivery history</h2>
      <SendHistory :logs="history" :retrying="retrying" @retry="retrySend" />
    </section>

    <template v-if="detail">
      <SendDialog
        v-model:open="sendOpen"
        :books="[detail]"
        :library-id="detail.library_id"
        @sent="(m: string) => { sendStatus = m; jobs.poke() }"
      />
      <MoveCopyDialog
        v-model:open="moveCopy.open"
        :library-id="detail.library_id"
        :book-ids="[detail.id]"
        :initial-mode="moveCopy.mode"
        @done="afterMoveCopy"
      />
      <EnrichDialog v-model:open="enrich.open" :book="detail" :job-id="enrich.jobId" />
      <CoverDialog v-model:open="coverOpen" :book="detail" />
      <ConvertDialog
        v-model:open="convertOpen"
        :book="detail"
        :initial-mode="(job?.payload.mode as ConvertMode | undefined) ?? 'auto'"
      />
      <ConfirmDialog
        v-model:open="confirmDelete"
        :title="`Move ${detail.title} to trash?`"
        message="It stays in Trash for 14 days before permanent removal. You can restore it any time before then."
        confirm-label="Move to trash"
        danger
        :action="doDelete"
      />
    </template>
  </article>
</template>

<style scoped>
.detail-cover {
  view-transition-name: book-cover;
}
.detail-cover :deep(.cover-art) {
  box-shadow:
    0 0 0 0.5px rgb(31 27 22 / 0.2),
    0 18px 40px -22px rgb(31 27 22 / 0.45);
}
.author {
  border-bottom: 0.5px solid var(--color-accent);
}
.epub-progress {
  position: relative;
  height: 2px;
  overflow: hidden;
  background: var(--color-line);
}
.epub-progress-fill {
  position: absolute;
  inset: 0;
  background: var(--color-accent);
  transform-origin: left center;
  transition: transform 240ms var(--ease-calm);
}
</style>
