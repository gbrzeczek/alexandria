<script setup lang="ts">
// Kindle targets and the delivery history of every library (SPEC §3.7).
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { kindleApi, type KindleTarget, type SendLog } from '@/api'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import InfoTip from '@/components/InfoTip.vue'
import KindleTargetDialog from '@/components/KindleTargetDialog.vue'
import NavToggle from '@/components/NavToggle.vue'
import SendHistory from '@/components/SendHistory.vue'
import { shortDate } from '@/lib/send'
import { isActive, useJobsStore } from '@/stores/jobs'
import { useKindleStore } from '@/stores/kindle'
import { useSettingsStore } from '@/stores/settings'

const kindle = useKindleStore()
const jobs = useJobsStore()
const settings = useSettingsStore()

const error = ref<string | null>(null)
const logs = ref<SendLog[]>([])
const total = ref(0)
const filter = ref<number | null>(null)
const PAGE = 50
const retrying = ref(new Set<number>())
const status = ref<string | null>(null)

async function loadLogs(more = false) {
  try {
    const page = await kindleApi.logs({ kindle_target_id: filter.value, limit: PAGE, offset: more ? logs.value.length : 0 })
    logs.value = more ? [...logs.value, ...page.items] : page.items
    total.value = page.total
  } catch (e) {
    error.value = (e as Error).message
  }
}

onMounted(async () => {
  try {
    await Promise.all([kindle.load(true), settings.load(), loadLogs()])
  } catch (e) {
    error.value = (e as Error).message
  }
})
watch(filter, () => loadLogs())

// New attempts appear when a send job finishes.
const sending = computed(() => jobs.items.filter((j) => j.type === 'send' && isActive(j)).length)
watch(sending, (now, before) => {
  if (now < before) {
    loadLogs()
    kindle.load(true).catch(() => {})
  }
})
let release: (() => void) | null = null
watch(
  sending,
  (n) => {
    if (n && !release) release = jobs.watchFast()
    else if (!n && release) {
      release()
      release = null
    }
  },
  { immediate: true },
)
onBeforeUnmount(() => release?.())

const editing = ref<{ open: boolean; target: KindleTarget | null }>({ open: false, target: null })
const removing = ref<KindleTarget | null>(null)
const confirmOpen = computed({
  get: () => removing.value !== null,
  set: (v) => {
    if (!v) removing.value = null
  },
})

async function doRemove() {
  if (!removing.value) return
  await kindle.remove(removing.value.id)
  if (filter.value === removing.value.id) filter.value = null
  await loadLogs()
}

async function retry(log: SendLog) {
  if (log.kindle_target_id === null) return
  retrying.value = new Set([...retrying.value, log.id])
  try {
    await kindleApi.send(log.book_id, { kindle_target_id: log.kindle_target_id, compress_if_needed: true })
    jobs.poke()
    status.value = `Sending ${log.book_title} again`
  } catch (e) {
    status.value = (e as Error).message
  } finally {
    const next = new Set(retrying.value)
    next.delete(log.id)
    retrying.value = next
  }
}

function lastLine(t: KindleTarget): { text: string; danger: boolean } | null {
  const last = t.last_send
  if (!last) return null
  return last.status === 'sent'
    ? { text: `Last sent: ${last.book_title}, ${shortDate(last.sent_at)}`, danger: false }
    : { text: `Last attempt failed, ${shortDate(last.sent_at)}`, danger: true }
}
</script>

<template>
  <div class="px-14 pb-24 pt-7 max-md:px-4 max-md:pt-4">
    <header class="flex items-end gap-3">
      <NavToggle class="mb-1.5" />
      <h1 class="page-title font-display flex flex-1 items-center text-[40px] leading-[1.1] text-ink max-sm:text-[30px]">
        Kindle
        <InfoTip
          label="About approved senders"
          text="Amazon only accepts documents from approved senders. Add your sending address to the Approved Personal Document E-mail List, under Preferences › Personal Document Settings."
        />
      </h1>
      <button
        v-if="kindle.targets.length"
        type="button"
        class="btn btn-secondary mb-1"
        @click="editing = { open: true, target: null }"
      >
        Add Kindle
      </button>
    </header>

    <div class="max-w-[920px]">
      <p v-if="error" class="mt-6 text-[14px] text-danger">{{ error }}</p>
      <p v-if="settings.data && !settings.data.smtp.configured" class="mt-6 text-[14px] text-ink-muted">
        Sending needs an email account.
        <RouterLink :to="{ name: 'settings', hash: '#smtp' }" class="link text-[15px]">Set it up in Settings</RouterLink>
      </p>

      <div v-if="kindle.targets.length" class="mt-7 grid grid-cols-[repeat(auto-fit,minmax(260px,1fr))] gap-4">
        <article v-for="t in kindle.targets" :key="t.id" class="target-card">
          <div class="flex items-baseline gap-2.5">
            <h2 class="font-display min-w-0 flex-1 truncate text-[18px] font-normal">{{ t.name }}</h2>
            <span
              v-if="t.default_for.length"
              class="label-caps max-w-[50%] truncate !text-accent"
              :title="t.default_for.map((l) => l.name).join(', ')"
            >
              Default · {{ t.default_for.map((l) => l.name).join(', ') }}
            </span>
          </div>
          <div class="mt-1 truncate text-[13px] text-ink-muted">{{ t.email }}</div>
          <div
            v-if="lastLine(t)"
            class="mt-3.5 truncate text-[13px]"
            :class="lastLine(t)?.danger ? 'text-danger' : 'text-ink'"
          >
            {{ lastLine(t)?.text }}
          </div>
          <div v-else class="mt-3.5 text-[13px] text-ink-muted">Nothing sent yet</div>
          <div class="mt-2 flex gap-4">
            <button type="button" class="link text-[15px]" @click="editing = { open: true, target: t }">Edit</button>
            <button type="button" class="link text-[15px]" @click="removing = t">Remove</button>
          </div>
        </article>
      </div>
      <div v-else-if="kindle.loaded" class="mt-10 max-w-[52ch] text-[15px] text-ink-muted">
        <p class="font-display text-[22px] text-ink">No Kindle yet</p>
        <p class="mt-2">
          Add the Send-to-Kindle address of each device or account. Every library can pick its own default.
        </p>
        <button type="button" class="btn btn-primary mt-5" @click="editing = { open: true, target: null }">Add Kindle</button>
      </div>

      <section v-if="total || filter !== null" class="mt-10" aria-labelledby="history-h">
        <div class="mb-1.5 flex flex-wrap items-baseline gap-3">
          <h2 id="history-h" class="label-caps flex-1">Delivery history</h2>
          <label for="history-filter" class="text-[13px] text-ink-muted">Show</label>
          <select id="history-filter" v-model="filter" class="field !w-auto text-[13px]">
            <option :value="null">All Kindles</option>
            <option v-for="t in kindle.targets" :key="t.id" :value="t.id">{{ t.name }}</option>
          </select>
        </div>
        <SendHistory :logs="logs" show-book :retrying="retrying" @retry="retry" />
        <p v-if="!logs.length" class="py-4 text-[14px] text-ink-muted">Nothing sent to this Kindle yet</p>
        <button v-if="logs.length < total" type="button" class="link mt-4 text-[15px]" @click="loadLogs(true)">
          Show older
        </button>
      </section>
      <p v-if="status" class="mt-4 text-[13px] text-ink-muted" role="status">{{ status }}</p>
    </div>

    <KindleTargetDialog v-model:open="editing.open" :target="editing.target" />
    <ConfirmDialog
      v-model:open="confirmOpen"
      :title="`Remove ${removing?.name ?? 'Kindle'}?`"
      message="Its delivery history stays. Libraries using it as their default will have none."
      confirm-label="Remove"
      danger
      :action="doRemove"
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
.target-card {
  min-width: 0;
  background: var(--color-ground-raised);
  border: 0.5px solid var(--color-line);
  border-radius: var(--radius-panel);
  padding: 18px 20px;
}
</style>
