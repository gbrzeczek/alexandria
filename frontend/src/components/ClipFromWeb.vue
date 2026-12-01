<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { clipsApi, type ClipResult, type Job } from '@/api'
import { extractUrls, hostOf } from '@/lib/clips'
import { isActive, useJobsStore } from '@/stores/jobs'
import { useLibrariesStore } from '@/stores/libraries'
import InfoTip from './InfoTip.vue'

const props = defineProps<{
  libraryId: number
  folderId: number | null
  libraryName: string
  /** Prefilled link (the share target). */
  initialUrl?: string | null
  /** Clip the prefilled link at once. */
  autoSubmit?: boolean
}>()
const emit = defineEmits<{
  clipped: [bookId: number]
  open: [bookId: number]
}>()

interface Row {
  key: number
  url: string
  state: 'sending' | 'working' | 'finishing' | 'added' | 'exists' | 'failed'
  jobId: number | null
  bookId: number | null
  message: string | null
}

const jobs = useJobsStore()
const libraries = useLibrariesStore()
const draft = ref(props.initialUrl ?? '')
const hint = ref<string | null>(null)
const rows = ref<Row[]>([])
const input = ref<HTMLInputElement | null>(null)
let nextKey = 0

const urls = computed(() => extractUrls(draft.value))
const working = computed(() => rows.value.some((r) => ['sending', 'working', 'finishing'].includes(r.state)))

defineExpose({ working })

function jobOf(row: Row): Job | undefined {
  return row.jobId === null ? undefined : jobs.byId.get(row.jobId)
}

function label(row: Row): string {
  const job = jobOf(row)
  const title = job?.title && job.title !== row.url ? job.title : null
  return title ?? row.url
}

async function send(row: Row, again = false) {
  row.state = 'sending'
  row.message = null
  try {
    const res = await clipsApi.clip({
      url: row.url,
      library_id: props.libraryId,
      folder_id: props.folderId,
      again,
    })
    if (res.status === 'exists') {
      row.state = 'exists'
      row.bookId = res.book_id
      return
    }
    if (res.job) {
      jobs.upsert(res.job)
      row.jobId = res.job.id
      row.state = 'working'
    }
  } catch (e) {
    row.state = 'failed'
    row.message = (e as Error).message
  }
}

function submit() {
  hint.value = null
  if (!urls.value.length) {
    hint.value = draft.value.trim() ? 'That is not a link to a web page' : 'Paste a link first'
    return
  }
  for (const url of urls.value) {
    rows.value.push({
      key: nextKey++,
      url,
      state: 'sending',
      jobId: null,
      bookId: null,
      message: null,
    })
    send(rows.value[rows.value.length - 1] as Row) // the reactive copy, so updates show
  }
  draft.value = ''
}

async function paste() {
  hint.value = null
  if (!navigator.clipboard?.readText) {
    input.value?.focus()
    return
  }
  try {
    const found = extractUrls(await navigator.clipboard.readText())
    if (found.length) draft.value = found.join(' ')
    else hint.value = 'There is no link on the clipboard'
  } catch {
    input.value?.focus() // refused: the system paste still works in the field
  }
}

// Follow each clip's job; when it ends, read what it did.
watch(
  // A string, so polls that change nothing don't fire this again.
  () => rows.value.map((r) => `${r.key}:${r.state}:${jobOf(r)?.status ?? ''}`).join(' '),
  async () => {
    for (const row of rows.value) {
      const job = jobOf(row)
      if (row.state !== 'working' || !job || isActive(job)) continue
      row.state = 'finishing' // claimed: a second run while we wait below leaves it alone
      if (job.status !== 'succeeded') {
        row.state = 'failed'
        row.message = job.error_message ?? 'The clip was cancelled'
        continue
      }
      try {
        const result = (await jobs.fetchDetail(job.id)).result as unknown as ClipResult | null
        if (result?.status === 'skipped') {
          row.state = 'exists'
          row.bookId = result.existing_book_id ?? null
        } else {
          row.state = 'added'
          row.bookId = result?.book_id ?? job.book_id
          libraries.adjustCount(props.libraryId, 1)
          if (row.bookId !== null) emit('clipped', row.bookId)
        }
      } catch {
        row.state = 'added'
        row.bookId = job.book_id
      }
    }
  },
)

let release: (() => void) | null = null
watch(
  working,
  (now) => {
    if (now && !release) release = jobs.watchFast()
    else if (!now && release) {
      release()
      release = null
    }
  },
  { immediate: true },
)
onBeforeUnmount(() => release?.())
onMounted(() => {
  if (props.autoSubmit && props.initialUrl) submit()
})
</script>

<template>
  <form class="flex flex-col gap-1.5" novalidate @submit.prevent="submit">
    <label for="clip-url" class="label-caps flex items-center">
      From the web
      <InfoTip
        label="About web clips"
        text="Alexandria downloads the page and keeps the article: text, figures, code, tables, notes and links, without menus or ads. Pages behind a paywall or a login, and pages that need JavaScript to show their text, can't be clipped."
      />
    </label>
    <div class="flex items-end gap-2">
      <input
        id="clip-url"
        ref="input"
        v-model="draft"
        type="url"
        inputmode="url"
        autocomplete="off"
        autocapitalize="off"
        spellcheck="false"
        placeholder="Paste a link to an article"
        class="field min-w-0 flex-1 text-[16px]"
        @input="hint = null"
      />
      <button type="button" class="btn btn-secondary bg-ground-raised" @click="paste">Paste</button>
      <button type="submit" class="btn btn-secondary bg-ground-raised">Clip</button>
    </div>
    <p v-if="hint" class="text-[13px] text-danger" role="status">{{ hint }}</p>

    <ul v-if="rows.length" class="mt-1 text-[14px]">
      <li
        v-for="row in rows"
        :key="row.key"
        class="flex min-h-[52px] items-center gap-3 border-b-[0.5px] border-line py-1.5"
      >
        <span class="min-w-0 flex-1">
          <span class="font-display block truncate">{{ label(row) }}</span>
          <span class="block text-[12px] text-ink-muted">{{ hostOf(row.url) }}</span>
          <span v-if="row.state === 'failed'" class="mt-0.5 block text-[12px] text-danger">{{ row.message }}</span>
          <span v-else-if="row.state === 'exists'" class="mt-0.5 block text-[12px] text-ink-muted">
            Already in {{ libraryName }}
          </span>
        </span>
        <template v-if="row.state === 'sending' || row.state === 'working' || row.state === 'finishing'">
          <span class="hidden text-[12px] text-ink-muted sm:inline">
            {{ jobOf(row)?.status === 'running' ? (jobOf(row)?.progress_message ?? 'Clipping…') : 'Waiting…' }}
          </span>
          <div
            class="h-0.5 w-20 overflow-hidden bg-line"
            role="progressbar"
            :aria-valuenow="Math.round((jobOf(row)?.progress ?? 0) * 100)"
            aria-valuemin="0"
            aria-valuemax="100"
            aria-label="Clip progress"
          >
            <div
              class="h-full origin-left bg-accent transition-transform duration-200"
              :style="{
                transform: `scaleX(${Math.max(0.04, jobOf(row)?.progress ?? 0)})`,
              }"
            />
          </div>
        </template>
        <template v-else-if="row.state === 'added'">
          <span class="text-[13px] text-success">Added</span>
          <button v-if="row.bookId" type="button" class="link text-[15px]" @click="emit('open', row.bookId)">
            Open
          </button>
        </template>
        <template v-else-if="row.state === 'exists'">
          <button v-if="row.bookId" type="button" class="link text-[15px]" @click="emit('open', row.bookId)">
            Open
          </button>
          <button type="button" class="link text-[15px]" @click="send(row, true)">Clip again</button>
        </template>
        <button v-else type="button" class="link text-[15px]" @click="send(row)">Try again</button>
      </li>
    </ul>
  </form>
</template>
