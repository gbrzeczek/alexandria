<script setup lang="ts">
// "Change cover": drop or choose an image (saved at once), or paste a link (downloaded by a job).
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { booksApi, type BookDetail } from '@/api'
import { useBooksStore } from '@/stores/books'
import { isActive, useJobsStore } from '@/stores/jobs'
import AppIcon from './AppIcon.vue'
import BaseDialog from './BaseDialog.vue'
import BookCover from './BookCover.vue'
import InfoTip from './InfoTip.vue'

const props = defineProps<{ book: BookDetail }>()
const open = defineModel<boolean>('open', { required: true })

const books = useBooksStore()
const jobs = useJobsStore()

const url = ref('')
const busy = ref(false)
const error = ref<string | null>(null)
const over = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const preview = ref<string | null>(null)
const jobId = ref<number | null>(null)

const job = computed(() => (jobId.value !== null ? (jobs.byId.get(jobId.value) ?? null) : null))
const downloading = computed(() => jobId.value !== null && (!job.value || isActive(job.value)))

let release: (() => void) | null = null
function stopWatching() {
  release?.()
  release = null
}
onBeforeUnmount(() => {
  stopWatching()
  if (preview.value) URL.revokeObjectURL(preview.value)
})

watch(open, (isOpen) => {
  if (isOpen) {
    url.value = ''
    error.value = null
    jobId.value = null
  } else {
    stopWatching()
  }
})

watch(
  () => job.value?.status,
  async (status) => {
    if (!status || isActive({ status })) return
    stopWatching()
    if (status === 'failed') {
      error.value = job.value?.error_message ?? 'The image could not be downloaded'
      jobId.value = null
      return
    }
    books.applyDetail(await books.fetchDetail(props.book.id, true))
    open.value = false
  },
)

async function upload(file: File) {
  if (!file.type.startsWith('image/')) {
    error.value = 'Choose an image file (JPEG, PNG or WebP)'
    return
  }
  if (preview.value) URL.revokeObjectURL(preview.value)
  preview.value = URL.createObjectURL(file) // shows at once, before the server answers
  busy.value = true
  error.value = null
  try {
    const res = await booksApi.uploadCover(props.book.id, file)
    books.applyDetail(res.book)
    if (res.job) jobs.upsert(res.job)
    jobs.poke()
    open.value = false
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}

function onPick(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (file) upload(file)
  ;(e.target as HTMLInputElement).value = ''
}

function onDrop(e: DragEvent) {
  over.value = false
  const file = e.dataTransfer?.files?.[0]
  if (file) return upload(file)
  const link = e.dataTransfer?.getData('text/uri-list') || e.dataTransfer?.getData('text/plain')
  if (link) {
    url.value = link.trim()
    fromUrl()
  }
}

async function fromUrl() {
  const link = url.value.trim()
  if (!link) return
  busy.value = true
  error.value = null
  try {
    const res = await booksApi.coverFromUrl(props.book.id, link)
    if (res.job) {
      jobs.upsert(res.job)
      jobId.value = res.job.id
      release ??= jobs.watchFast()
    }
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <BaseDialog v-model:open="open" title="Change cover" :description="book.title" :width="560">
    <div class="flex gap-6 max-sm:flex-col">
      <div class="h-[180px] w-[120px] flex-none max-sm:hidden">
        <img v-if="preview && busy" :src="preview" alt="" class="h-full w-full object-cover shadow-[0_0_0_0.5px_rgb(31_27_22/0.2)]" />
        <BookCover
          v-else
          :book-id="book.id"
          :title="book.title"
          :author="book.author"
          :has-cover="book.has_cover"
          :cover-version="book.cover_version"
          :cover-color="book.cover_color"
          mode="color"
          loading="eager"
        />
      </div>

      <div class="flex min-w-0 flex-1 flex-col gap-5">
        <button
          type="button"
          class="drop"
          :class="{ 'is-over': over }"
          :disabled="busy || downloading"
          data-autofocus
          @click="fileInput?.click()"
          @dragenter.prevent="over = true"
          @dragover.prevent="over = true"
          @dragleave="over = false"
          @drop.prevent="onDrop"
        >
          <AppIcon name="upload" :size="20" class="text-accent" />
          <span class="font-display text-[17px]">{{ busy && preview ? 'Saving…' : 'Drop an image or choose a file' }}</span>
          <span class="text-[12px] text-ink-muted">JPEG, PNG or WebP, up to 15 MB</span>
        </button>
        <input ref="fileInput" type="file" accept="image/*" class="sr-only" tabindex="-1" @change="onPick" />

        <form class="flex flex-col gap-1" @submit.prevent="fromUrl">
          <label for="cover-url" class="label-caps flex items-center">
            Or paste a link
            <InfoTip label="About cover links" text="Alexandria downloads the image in the background and keeps its own copy." />
          </label>
          <div class="flex items-center gap-3">
            <input
              id="cover-url"
              v-model="url"
              type="url"
              inputmode="url"
              class="field flex-1 text-[14px]"
              placeholder="https://…/cover.jpg"
              autocomplete="off"
              spellcheck="false"
              :disabled="downloading"
            />
            <button type="submit" class="btn btn-secondary" :disabled="!url.trim() || busy || downloading">
              {{ downloading ? 'Downloading…' : 'Use link' }}
            </button>
          </div>
        </form>
        <p v-if="error" class="text-[13px] text-danger" role="alert">{{ error }}</p>
      </div>
    </div>

    <template #footer>
      <InfoTip label="What changing the cover does" text="The new cover goes into the EPUB too. The original file stays as it is." />
      <button type="button" class="link px-2 text-[15px]" @click="open = false">Close</button>
    </template>
  </BaseDialog>
</template>

<style scoped>
.drop {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 132px;
  padding: 16px;
  border: 0.5px dashed var(--color-line-strong);
  border-radius: var(--radius-panel);
  background: var(--color-ground);
  transition:
    background-color var(--duration-hover) var(--ease-calm),
    border-color var(--duration-hover) var(--ease-calm);
}
.drop:hover,
.drop.is-over {
  background: var(--color-highlight);
  border-color: var(--color-accent);
}
.drop:disabled {
  cursor: progress;
  opacity: 0.7;
}
</style>
