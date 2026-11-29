<script setup lang="ts">
// "Reconvert…": pick a method (and model/time limit for AI) and queue a conversion job.
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { booksApi, CALIBRE_FORMATS, type BookDetail, type ConvertMode, type JobDetail } from '@/api'
import { formatBytes } from '@/lib/format'
import { useBooksStore } from '@/stores/books'
import { useJobsStore } from '@/stores/jobs'
import { useSettingsStore } from '@/stores/settings'
import BaseDialog from './BaseDialog.vue'
import InfoTip from './InfoTip.vue'

const props = defineProps<{ book: BookDetail; initialMode?: ConvertMode }>()
const emit = defineEmits<{ started: [job: JobDetail] }>()
const open = defineModel<boolean>('open', { required: true })

const books = useBooksStore()
const jobs = useJobsStore()
const settings = useSettingsStore()

const format = computed(() => props.book.asset.original_format)
const isPdf = computed(() => format.value === 'pdf')
const isCalibre = computed(() => (CALIBRE_FORMATS as readonly string[]).includes(format.value))

interface Option {
  mode: ConvertMode
  label: string
  tip: string
  available: boolean
}

const options = computed<Option[]>(() => [
  {
    mode: 'auto',
    label: 'Automatic',
    tip:
      format.value === 'epub'
        ? 'Runs the UTF-8 and Kindle clean-up on the original EPUB again.'
        : 'Picks the method from the file type: Calibre for ebooks and documents, AI structured for PDFs.',
    available: true,
  },
  {
    mode: 'calibre',
    label: 'Calibre',
    tip: 'For MOBI, AZW3, FB2, DOCX, RTF and TXT, not PDFs.',
    available: isCalibre.value,
  },
  {
    mode: 'ai_structured',
    label: 'AI structured',
    tip: 'The text model cleans text pages; the vision model reads scanned ones. For PDFs.',
    available: isPdf.value,
  },
  {
    mode: 'ai_agentic',
    label: 'Agentic rescue',
    tip: 'The model writes and runs its own extraction script in a sandbox. Slower and uses more tokens; for PDFs the other methods mangle.',
    available: isPdf.value,
  },
])

const mode = ref<ConvertMode>('auto')
const model = ref('')
const timeLimit = ref(20)
const busy = ref(false)
const error = ref<string | null>(null)

watch(open, (isOpen) => {
  if (!isOpen) return
  const wanted = options.value.find((o) => o.mode === props.initialMode && o.available)
  mode.value = wanted?.mode ?? 'auto'
  model.value = ''
  timeLimit.value = 20
  error.value = null
  settings.load().catch(() => {})
})

const usesAi = computed(
  () => mode.value === 'ai_structured' || mode.value === 'ai_agentic' || (mode.value === 'auto' && isPdf.value),
)
const ai = computed(() => settings.data?.ai ?? null)
const defaultModel = computed(() => ai.value?.text.model ?? null)
const missingAi = computed(() => {
  if (!usesAi.value || !ai.value) return null
  if (mode.value === 'ai_agentic') return ai.value.text.configured ? null : 'Agentic rescue needs a text model.'
  return ai.value.text.configured || ai.value.vision.configured ? null : 'PDF conversion needs an AI model.'
})

const subtitle = computed(() => {
  const a = props.book.asset
  return `${props.book.title} · from the original ${a.original_format.toUpperCase()} (${formatBytes(a.original_size_bytes)})`
})

async function start() {
  busy.value = true
  error.value = null
  try {
    const job = await booksApi.convert(props.book.id, {
      mode: mode.value,
      model: usesAi.value && model.value.trim() ? model.value.trim() : null,
      time_limit_minutes: mode.value === 'ai_agentic' ? timeLimit.value : null,
    })
    books.patchLocal(job.book_ids, { conversion_status: 'queued' })
    jobs.upsert(job)
    jobs.poke()
    emit('started', job)
    open.value = false
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <BaseDialog v-model:open="open" title="Reconvert" :description="subtitle" :width="520">
    <fieldset class="flex flex-col">
      <legend class="label-caps mb-1.5">Method</legend>
      <div
        v-for="(opt, i) in options"
        :key="opt.mode"
        class="flex min-h-11 items-center gap-3"
        :class="{ 'border-b-[0.5px] border-line': i < options.length - 1 }"
      >
        <input
          :id="`convert-${opt.mode}`"
          v-model="mode"
          type="radio"
          name="convert-mode"
          :value="opt.mode"
          :disabled="!opt.available"
          :data-autofocus="mode === opt.mode ? '' : undefined"
          class="h-[18px] w-[18px] accent-accent disabled:cursor-not-allowed"
        />
        <label
          :for="`convert-${opt.mode}`"
          class="flex-1 text-[14px]"
          :class="opt.available ? 'cursor-pointer' : 'cursor-not-allowed text-ink-faint'"
        >
          {{ opt.label }}
        </label>
        <InfoTip :label="`About ${opt.label}`" :text="opt.tip" />
      </div>
    </fieldset>

    <div
      v-if="usesAi"
      class="grid grid-cols-2 gap-[18px] rounded-[2px] bg-ground px-4 py-3.5 max-sm:grid-cols-1"
    >
      <label class="flex flex-col gap-1">
        <span class="label-caps">Model</span>
        <input
          v-model="model"
          class="field text-[14px]"
          :placeholder="defaultModel ?? 'From Settings'"
          spellcheck="false"
          autocomplete="off"
        />
      </label>
      <label v-if="mode === 'ai_agentic'" class="flex flex-col gap-1">
        <span class="label-caps">Time limit</span>
        <select v-model.number="timeLimit" class="field text-[14px]">
          <option :value="10">10 minutes</option>
          <option :value="20">20 minutes</option>
          <option :value="40">40 minutes</option>
        </select>
      </label>
    </div>

    <p v-if="missingAi" class="text-[13px] text-danger">
      {{ missingAi }}
      <RouterLink :to="{ name: 'settings', hash: '#ai' }" class="link text-[14px]" @click="open = false">
        Open Settings
      </RouterLink>
    </p>
    <p v-if="error" class="text-[13px] text-danger">{{ error }}</p>

    <template #footer>
      <InfoTip
        label="About reconverting"
        text="The current EPUB stays until the new one is ready. The original is never touched."
      />
      <button type="button" class="link px-2 text-[15px]" @click="open = false">Cancel</button>
      <button type="button" class="btn btn-primary min-w-24" :disabled="busy || !!missingAi" @click="start">
        Start
      </button>
    </template>
  </BaseDialog>
</template>
