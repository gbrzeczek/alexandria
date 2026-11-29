<script setup lang="ts">
// "Send to Kindle" for one book or a selection: pick Kindles, see sizes, optionally shrink
// images, then queue one `send` job per book and Kindle (SPEC §3.7).
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { kindleApi, type Book } from '@/api'
import { formatBytes, plural } from '@/lib/format'
import { initialTargets, latestSent, sendButtonLabel, sendRows, shortDate } from '@/lib/send'
import { useBooksStore } from '@/stores/books'
import { useJobsStore } from '@/stores/jobs'
import { useKindleStore } from '@/stores/kindle'
import { useLibrariesStore } from '@/stores/libraries'
import { useSettingsStore } from '@/stores/settings'
import BaseDialog from './BaseDialog.vue'
import InfoTip from './InfoTip.vue'

const props = defineProps<{ books: Book[]; libraryId: number }>()
const emit = defineEmits<{ sent: [message: string] }>()
const open = defineModel<boolean>('open', { required: true })

const kindle = useKindleStore()
const settings = useSettingsStore()
const libraries = useLibrariesStore()
const booksStore = useBooksStore()
const jobs = useJobsStore()

const selected = ref<number[]>([])
const shrink = ref(true)
const busy = ref(false)
const error = ref<string | null>(null)
const ready = ref(false)

watch(open, async (isOpen) => {
  if (!isOpen) return
  error.value = null
  shrink.value = true
  ready.value = kindle.loaded && !!settings.data
  try {
    await Promise.all([kindle.load(true), settings.load(true)])
  } catch (e) {
    error.value = (e as Error).message
  }
  selected.value = initialTargets(kindle.targets, libraries.byId(props.libraryId))
  ready.value = true
})

const limitMb = computed(() => settings.data?.kindle.size_limit_mb ?? 20)
const rows = computed(() => sendRows(props.books, limitMb.value))
const sendable = computed(() => rows.value.filter((r) => r.state === 'ready' || r.state === 'oversized'))
const oversized = computed(() => rows.value.filter((r) => r.state === 'oversized'))
const missing = computed(() => rows.value.filter((r) => r.state === 'no-epub'))
const smtpReady = computed(() => settings.data?.smtp.configured ?? true)
const chosen = computed(() => kindle.targets.filter((t) => selected.value.includes(t.id)))
const single = computed(() => props.books.length === 1)

const title = computed(() => (single.value ? 'Send to Kindle' : `Send ${plural(props.books.length, 'book', 'books')}`))
const description = computed(() => (single.value ? props.books[0]?.title : undefined))

const shrinkLabel = computed(() => {
  const big = oversized.value
  if (big.length === 1) return `Shrink images in ${big[0]!.book.title} to fit under the limit`
  return `Shrink images in ${plural(big.length, 'book', 'books')} to fit under the limit`
})

function note(row: (typeof rows.value)[number]): { text: string; danger: boolean } {
  const size = row.size != null ? formatBytes(row.size) : null
  if (row.state === 'converting') return { text: 'converting…', danger: false }
  if (row.state === 'no-epub') return { text: 'no EPUB yet', danger: true }
  if (row.state === 'oversized') return { text: `${size} · over ${limitMb.value} MB`, danger: true }
  const last = latestSent(row.book)
  return { text: last ? `${size} · sent ${shortDate(last.sent_at)}` : (size ?? ''), danger: false }
}

function toggle(id: number, on: boolean) {
  selected.value = on ? [...selected.value, id] : selected.value.filter((x) => x !== id)
}

const canSend = computed(
  () => ready.value && smtpReady.value && chosen.value.length > 0 && sendable.value.length > 0 && !busy.value,
)

async function convertMissing() {
  const ids = missing.value.map((r) => r.book.id)
  try {
    await booksStore.bulk(props.libraryId, { book_ids: ids, action: 'convert' })
    booksStore.patchLocal(ids, { conversion_status: 'queued' })
    jobs.poke()
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function send() {
  busy.value = true
  error.value = null
  const compress = oversized.value.length > 0 && shrink.value
  const problems: string[] = []
  let queued = 0
  try {
    for (const target of chosen.value) {
      if (single.value) {
        try {
          await kindleApi.send(props.books[0]!.id, { kindle_target_id: target.id, compress_if_needed: compress })
          queued++
        } catch (e) {
          problems.push((e as Error).message)
        }
      } else {
        const res = await booksStore.bulk(props.libraryId, {
          book_ids: sendable.value.map((r) => r.book.id),
          action: 'send',
          kindle_target_id: target.id,
          compress_if_needed: compress,
        })
        queued += res.affected.length
        problems.push(...res.skipped.map((s) => s.reason))
      }
    }
  } catch (e) {
    problems.push((e as Error).message)
  } finally {
    busy.value = false
  }
  if (queued) jobs.poke()
  if (!queued) {
    error.value = problems[0] ?? 'Nothing was queued'
    return
  }
  const where = chosen.value.length === 1 ? chosen.value[0]!.name : plural(chosen.value.length, 'Kindle', 'Kindles')
  const what = single.value ? props.books[0]!.title : plural(sendable.value.length, 'book', 'books')
  const skipped = problems.length ? ` (${problems.length} skipped: ${problems[0]})` : ''
  emit('sent', `Sending ${what} to ${where}${skipped}`)
  open.value = false
}
</script>

<template>
  <BaseDialog v-model:open="open" :title="title" :description="description" :width="480">
    <template #title-extra>
      <InfoTip
        label="About Send to Kindle"
        text="Each library mails its own title, author and cover: Alexandria writes them into a fresh copy of the EPUB, cleans it for Kindle and sends it in the background. Amazon only accepts mail from addresses on your Approved Personal Document E-mail List."
      />
    </template>

    <fieldset v-if="kindle.targets.length" class="flex flex-col">
      <legend class="label-caps mb-1.5">To</legend>
      <div
        v-for="t in kindle.targets"
        :key="t.id"
        class="flex min-h-12 items-center gap-3 border-b-[0.5px] border-line"
      >
        <input
          :id="`send-to-${t.id}`"
          type="checkbox"
          class="h-[18px] w-[18px] accent-accent"
          :checked="selected.includes(t.id)"
          :data-autofocus="selected[0] === t.id ? '' : undefined"
          @change="toggle(t.id, ($event.target as HTMLInputElement).checked)"
        />
        <label :for="`send-to-${t.id}`" class="flex flex-1 cursor-pointer items-baseline gap-2 text-[14px]">
          {{ t.name }}
          <span v-if="libraries.byId(libraryId)?.default_kindle_target_id === t.id" class="text-[12px] text-ink-muted">
            default
          </span>
        </label>
      </div>
    </fieldset>
    <p v-else-if="ready" class="text-[14px] text-ink-muted">
      No Kindle yet.
      <RouterLink :to="{ name: 'kindle' }" class="link text-[15px]" @click="open = false">Add one</RouterLink>
    </p>

    <div v-if="!single || rows[0]?.state !== 'ready'">
      <div v-if="!single" class="label-caps mb-1.5">Books</div>
      <ul class="flex max-h-[30vh] flex-col overflow-y-auto text-[14px]">
        <li v-for="row in rows" :key="row.book.id" class="flex min-h-9 items-center gap-3">
          <span v-if="!single" class="font-display min-w-0 flex-1 truncate text-[15px]">{{ row.book.title }}</span>
          <span class="text-[13px]" :class="[note(row).danger ? 'text-danger' : 'text-ink-muted', { 'flex-1': single }]">
            {{ note(row).text }}
          </span>
        </li>
      </ul>
    </div>
    <p v-else-if="rows[0]?.size" class="-mt-2 text-[13px] text-ink-muted">EPUB · {{ note(rows[0]).text }}</p>

    <div v-if="oversized.length" class="flex items-start gap-3 rounded-[2px] bg-ground px-3.5 py-3">
      <input id="send-shrink" v-model="shrink" type="checkbox" class="mt-0.5 h-[18px] w-[18px] accent-accent" />
      <label for="send-shrink" class="flex-1 cursor-pointer text-[13px] leading-normal">{{ shrinkLabel }}</label>
      <InfoTip label="About shrinking" text="Sends a smaller copy with resized, recompressed images. The stored EPUB doesn't change." />
    </div>

    <p v-if="missing.length" class="text-[13px] text-ink-muted">
      {{ single ? 'This book has' : `${plural(missing.length, 'book has', 'books have')}` }} no EPUB yet{{
        single ? '.' : ' and will be skipped.'
      }}
      <button type="button" class="link ml-1 text-[14px]" @click="convertMissing">Convert {{ single ? 'it' : 'them' }}</button>
    </p>

    <p v-if="ready && !smtpReady" class="text-[13px] text-danger">
      Sending needs an email account.
      <RouterLink :to="{ name: 'settings', hash: '#smtp' }" class="link text-[14px]" @click="open = false">
        Set it up in Settings
      </RouterLink>
    </p>
    <p v-if="error" class="text-[13px] text-danger" role="alert">{{ error }}</p>

    <template #footer>
      <button type="button" class="link px-2 text-[15px]" @click="open = false">Cancel</button>
      <button type="button" class="btn btn-primary min-w-24" :disabled="!canSend" @click="send">
        {{ sendButtonLabel(chosen) }}
      </button>
    </template>
  </BaseDialog>
</template>
