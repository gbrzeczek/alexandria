<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { booksApi, SUPPORTED_FORMATS, type Book } from '@/api'
import { formatBytes } from '@/lib/format'
import { buildTree, flattenTree, useFoldersStore } from '@/stores/folders'
import { useLibrariesStore } from '@/stores/libraries'
import BaseDialog from './BaseDialog.vue'
import ClipFromWeb from './ClipFromWeb.vue'
import InfoTip from './InfoTip.vue'

const props = defineProps<{
  libraryId: number
  folderId: number | null
  /** Files dropped onto the page before the dialog opened. */
  pending: File[]
}>()
const emit = defineEmits<{ added: [book: Book]; clipped: [bookId: number] }>()
const open = defineModel<boolean>('open', { required: true })

interface Item {
  key: number
  file: File
  status: 'queued' | 'uploading' | 'added' | 'skipped' | 'rejected' | 'error'
  progress: number
  message: string | null
  bookId: number | null
}

const CONCURRENCY = 2
const ACCEPT = SUPPORTED_FORMATS.map((f) => `.${f}`).join(',')

const router = useRouter()
const libraries = useLibrariesStore()
const folders = useFoldersStore()
const items = ref<Item[]>([])
const targetFolderId = ref<number | null>(null)
const dragging = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const clipper = ref<InstanceType<typeof ClipFromWeb> | null>(null)
let nextKey = 0
let running = 0

const libraryName = computed(() => libraries.byId(props.libraryId)?.name ?? '')
const destinations = computed(() =>
  flattenTree(buildTree(folders.list(props.libraryId))).map((n) => ({
    id: n.folder.id,
    label: [libraryName.value, ...folders.pathOf(props.libraryId, n.folder.id).map((f) => f.name)].join(' / '),
  })),
)
const busy = computed(() => items.value.some((i) => i.status === 'queued' || i.status === 'uploading'))
// Clips run on the server; the dialog only follows them, so closing it never stops one.
const following = computed(() => busy.value || !!clipper.value?.working)

watch(open, (isOpen) => {
  if (!isOpen) return
  if (!busy.value) items.value = []
  targetFolderId.value = props.folderId
  if (props.pending.length) enqueue(props.pending)
})

function enqueue(files: Iterable<File>) {
  for (const file of files) {
    items.value.push({ key: nextKey++, file, status: 'queued', progress: 0, message: null, bookId: null })
  }
  pump()
}

function pump() {
  while (running < CONCURRENCY) {
    const item = items.value.find((i) => i.status === 'queued')
    if (!item) return
    running++
    upload(item).finally(() => {
      running--
      pump()
    })
  }
}

async function upload(item: Item) {
  item.status = 'uploading'
  try {
    const res = await booksApi.upload(props.libraryId, item.file, targetFolderId.value, (p) => {
      item.progress = p
    })
    item.status = res.status
    if (res.status === 'added' && res.book) {
      item.bookId = res.book.id
      libraries.adjustCount(props.libraryId, 1)
      emit('added', res.book)
    } else if (res.status === 'skipped') {
      item.bookId = res.existing_book_id
      item.message = `Already in ${libraryName.value}, so it was skipped`
    } else {
      item.message = res.reason
    }
  } catch (e) {
    item.status = 'error'
    item.message = (e as Error).message
  }
}

function onDrop(e: DragEvent) {
  dragging.value = false
  if (e.dataTransfer?.files.length) enqueue(e.dataTransfer.files)
}

function onPick(e: Event) {
  const input = e.target as HTMLInputElement
  if (input.files?.length) enqueue(input.files)
  input.value = ''
}

function openBook(id: number) {
  open.value = false
  router.push({ name: 'book', params: { id } })
}
</script>

<template>
  <BaseDialog v-model:open="open" title="Add books" :width="560">
    <template #title-extra>
      <InfoTip
        label="What happens next"
        text="Each file is stored once, by its SHA-256 hash, and never modified. Conversion to EPUB, covers and metadata arrive in later versions."
      />
    </template>

    <!-- One scrolling column, so a long list never pushes Done off a phone screen. -->
    <div class="-mx-1 flex min-h-0 flex-col gap-5 overflow-y-auto px-1">
      <div
        class="dropzone rounded-[3px] border border-dashed px-5 py-7 text-center"
        :class="dragging ? 'border-accent bg-ground-sunk' : 'border-line-strong bg-ground'"
        @dragenter.prevent="dragging = true"
        @dragover.prevent="dragging = true"
        @dragleave.prevent="dragging = false"
        @drop.prevent="onDrop"
      >
        <div class="font-display text-[19px]">Drop ebooks here</div>
        <div class="mt-1.5 text-[13px] text-ink-muted">EPUB, MOBI, AZW3, PDF, FB2, DOCX, RTF, TXT</div>
        <button
          type="button"
          data-autofocus
          class="btn btn-secondary mt-3.5 bg-ground-raised"
          @click="fileInput?.click()"
        >
          Choose files
        </button>
        <input ref="fileInput" type="file" multiple :accept="ACCEPT" class="hidden" @change="onPick" />
      </div>

      <ClipFromWeb
        ref="clipper"
        :library-id="libraryId"
        :folder-id="targetFolderId"
        :library-name="libraryName"
        @clipped="emit('clipped', $event)"
        @open="openBook"
      />

      <div class="flex items-center gap-2.5 text-[14px]">
        <label for="dest" class="text-ink-muted">Into</label>
        <select
          id="dest"
          v-model="targetFolderId"
          class="field font-display flex-1 text-[16px]"
          :disabled="busy"
        >
          <option :value="null">{{ libraryName }}</option>
          <option v-for="d in destinations" :key="d.id" :value="d.id">{{ d.label }}</option>
        </select>
      </div>

      <ul v-if="items.length" class="text-[14px]">
        <li
          v-for="item in items"
          :key="item.key"
          class="flex min-h-[52px] items-center gap-3 border-b-[0.5px] border-line py-1.5"
        >
          <span class="min-w-0 flex-1">
            <span class="font-display break-all">{{ item.file.name }}</span>
            <span class="ml-1.5 text-[12px] text-ink-muted">{{ formatBytes(item.file.size) }}</span>
            <span
              v-if="item.message"
              class="mt-0.5 block text-[12px]"
              :class="item.status === 'skipped' ? 'text-ink-muted' : 'text-danger'"
            >
              {{ item.message }}
            </span>
          </span>
          <template v-if="item.status === 'uploading' || item.status === 'queued'">
            <div
              class="h-0.5 w-20 overflow-hidden bg-line"
              role="progressbar"
              :aria-valuenow="Math.round(item.progress * 100)"
              aria-valuemin="0"
              aria-valuemax="100"
              aria-label="Upload progress"
            >
              <div
                class="h-full origin-left bg-accent transition-transform duration-200"
                :style="{ transform: `scaleX(${item.progress})` }"
              />
            </div>
            <span class="w-9 text-right text-[13px] tabular-nums text-ink-muted">
              {{ item.status === 'queued' ? '' : `${Math.round(item.progress * 100)}%` }}
            </span>
          </template>
          <span v-else-if="item.status === 'added'" class="text-[13px] text-success">Added</span>
          <button
            v-else-if="item.status === 'skipped' && item.bookId"
            type="button"
            class="link text-[15px]"
            @click="openBook(item.bookId)"
          >
            Open it
          </button>
          <span v-else class="text-[13px] text-danger">Not added</span>
        </li>
      </ul>
    </div>

    <template #footer>
      <button type="button" class="btn btn-primary" @click="open = false">
        {{ following ? 'Continue in background' : 'Done' }}
      </button>
    </template>
  </BaseDialog>
</template>
