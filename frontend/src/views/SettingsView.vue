<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { RouterLink } from 'vue-router'
import {
  settingsApi,
  type AIKind,
  type AIProfile,
  type AIProfilePatch,
  type AITestRequest,
  type AppSettings,
  type ClipsSettings,
  type ConnectionTestResult,
  type MetadataSettings,
  type ProviderName,
  type SettingsPatch,
  type SMTPSecurity,
  type SMTPSettingsPatch,
} from '@/api'
import { discoverApi, type DiscoverSource } from '@/api'
import AddCatalogueDialog from '@/components/AddCatalogueDialog.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import InfoTip from '@/components/InfoTip.vue'
import { sourceStatus } from '@/lib/discover'
import { formatBytes, formatRelative, plural } from '@/lib/format'
import NavToggle from '@/components/NavToggle.vue'
import { useAuthStore } from '@/stores/auth'
import { buildTree, flattenTree, useFoldersStore } from '@/stores/folders'
import { useLibrariesStore } from '@/stores/libraries'
import { useOfflineStore } from '@/stores/offline'
import { useSettingsStore } from '@/stores/settings'

const auth = useAuthStore()
const settings = useSettingsStore()
const offline = useOfflineStore()
const clearingOffline = ref(false)
const error = ref<string | null>(null)
const saveState = ref<'idle' | 'saving' | 'saved' | 'error'>('idle')

interface Draft {
  base_url: string
  model: string
  /** null: keep the stored key; '' with replacing: remove it. */
  api_key: string | null
  replacing: boolean
}

const drafts = reactive<Record<AIKind, Draft>>({
  text: { base_url: '', model: '', api_key: null, replacing: false },
  vision: { base_url: '', model: '', api_key: null, replacing: false },
})

function reset(kind: AIKind, profile: AIProfile) {
  drafts[kind] = {
    base_url: profile.base_url ?? '',
    model: profile.model ?? '',
    api_key: null,
    replacing: !profile.api_key_set,
  }
}

onMounted(async () => {
  try {
    const s = await settings.load(true)
    reset('text', s.ai.text)
    reset('vision', s.ai.vision)
    resetSmtp(s)
  } catch (e) {
    error.value = (e as Error).message
  }
})

const cards: { kind: AIKind; title: string; example: string; modelHint: string }[] = [
  {
    kind: 'text',
    title: 'Text model',
    example: 'deepseek-chat',
    modelHint: 'Cleans text PDFs, finds chapters and writes agentic rescue scripts. A fast, cheap chat model is enough.',
  },
  {
    kind: 'vision',
    title: 'Vision model',
    example: 'google/gemini-2.5-flash',
    modelHint: 'Reads scanned PDF pages. Needs a model that accepts images.',
  },
]

const URL_HINT =
  'Any OpenAI-compatible endpoint. DeepSeek: https://api.deepseek.com · OpenRouter: https://openrouter.ai/api/v1 · Gemini: https://generativelanguage.googleapis.com/v1beta/openai · OpenAI: https://api.openai.com/v1'

function profile(kind: AIKind): AIProfile | null {
  return settings.data?.ai[kind] ?? null
}

function patchFor(kind: AIKind): AIProfilePatch | null {
  const p = profile(kind)
  const d = drafts[kind]
  if (!p) return null
  const patch: AIProfilePatch = {}
  if (d.base_url.trim() !== (p.base_url ?? '')) patch.base_url = d.base_url.trim() || null
  if (d.model.trim() !== (p.model ?? '')) patch.model = d.model.trim() || null
  if (d.replacing && d.api_key !== null && (d.api_key.trim() || p.api_key_set)) {
    patch.api_key = d.api_key.trim() || null
  }
  return Object.keys(patch).length ? patch : null
}

const dirty = computed(() => cards.some((c) => patchFor(c.kind) !== null))

function status(kind: AIKind): { label: string; cls: string } {
  const p = profile(kind)
  if (!p?.configured) return { label: 'Not set', cls: 'text-ink-muted' }
  return p.api_key_set
    ? { label: 'Ready', cls: 'text-success' }
    : { label: 'No API key', cls: 'text-ink-muted' }
}

const keyInputs = ref<Partial<Record<AIKind, HTMLInputElement | null>>>({})

async function replaceKey(kind: AIKind) {
  drafts[kind].replacing = true
  drafts[kind].api_key = ''
  await nextTick()
  keyInputs.value[kind]?.focus()
}

function keepKey(kind: AIKind) {
  drafts[kind].replacing = false
  drafts[kind].api_key = null
}

async function save() {
  const ai: Partial<Record<AIKind, AIProfilePatch>> = {}
  for (const c of cards) {
    const p = patchFor(c.kind)
    if (p) ai[c.kind] = p
  }
  saveState.value = 'saving'
  error.value = null
  try {
    const s = await settings.update({ ai })
    reset('text', s.ai.text)
    reset('vision', s.ai.vision)
    saveState.value = 'saved'
    setTimeout(() => saveState.value === 'saved' && (saveState.value = 'idle'), 1800)
  } catch (e) {
    error.value = (e as Error).message
    saveState.value = 'error'
  }
}

interface TestState {
  testing: boolean
  result: ConnectionTestResult | null
}

const aiTests = reactive<Record<AIKind, TestState>>({
  text: { testing: false, result: null },
  vision: { testing: false, result: null },
})

async function testAi(kind: AIKind) {
  const d = drafts[kind]
  const payload: AITestRequest = {
    kind,
    base_url: d.base_url.trim() || null,
    model: d.model.trim() || null,
  }
  if (d.replacing && d.api_key !== null) {
    payload.api_key = d.api_key.trim() || null
  }
  aiTests[kind].testing = true
  aiTests[kind].result = null
  try {
    aiTests[kind].result = await settingsApi.testAi(payload)
  } catch (e) {
    aiTests[kind].result = { ok: false, message: (e as Error).message, latency_ms: null, model: null }
  } finally {
    aiTests[kind].testing = false
  }
}

// --- Email for Kindle (SMTP) --------------------------------------------------------------------

const DEFAULT_PORTS: Record<SMTPSecurity, number> = { starttls: 587, ssl: 465, none: 25 }
const smtp = reactive({
  host: '',
  port: '',
  security: 'starttls' as SMTPSecurity,
  username: '',
  from_email: '',
  /** null: keep the stored password. */
  password: null as string | null,
  replacing: true,
  limit: '20',
})
const smtpState = ref<'idle' | 'saving' | 'saved' | 'error'>('idle')
const smtpError = ref<string | null>(null)
const passwordInput = ref<HTMLInputElement | null>(null)

function resetSmtp(s: AppSettings) {
  Object.assign(smtp, {
    host: s.smtp.host ?? '',
    port: s.smtp.port ? String(s.smtp.port) : '',
    security: s.smtp.security,
    username: s.smtp.username ?? '',
    from_email: s.smtp.from_email ?? '',
    password: null,
    replacing: !s.smtp.password_set,
    limit: String(s.kindle.size_limit_mb),
  })
}

function useGmail() {
  smtp.host = 'smtp.gmail.com'
  smtp.port = '587'
  smtp.security = 'starttls'
  if (!smtp.from_email && smtp.username.includes('@')) smtp.from_email = smtp.username
}

function smtpPatch(): { smtp?: SMTPSettingsPatch; kindle?: { size_limit_mb: number } } {
  const cur = settings.data
  if (!cur) return {}
  const patch: SMTPSettingsPatch = {}
  const text = (v: string) => v.trim() || null
  if (text(smtp.host) !== cur.smtp.host) patch.host = text(smtp.host)
  const port = smtp.port.trim() ? Number(smtp.port) : null
  if (port !== cur.smtp.port) patch.port = port
  if (smtp.security !== cur.smtp.security) patch.security = smtp.security
  if (text(smtp.username) !== cur.smtp.username) patch.username = text(smtp.username)
  if (text(smtp.from_email) !== cur.smtp.from_email) patch.from_email = text(smtp.from_email)
  if (smtp.replacing && smtp.password !== null && (smtp.password.trim() || cur.smtp.password_set)) {
    patch.password = smtp.password.trim() || null
  }
  const out: { smtp?: SMTPSettingsPatch; kindle?: { size_limit_mb: number } } = {}
  if (Object.keys(patch).length) out.smtp = patch
  const limit = Number(smtp.limit)
  if (smtp.limit.trim() && Number.isFinite(limit) && limit !== cur.kindle.size_limit_mb) {
    out.kindle = { size_limit_mb: limit }
  }
  return out
}

const smtpDirty = computed(() => Object.keys(smtpPatch()).length > 0)

const smtpStatus = computed(() => {
  const s = settings.data?.smtp
  if (!s?.configured) return { label: 'Not set', cls: 'text-ink-muted' }
  if (s.username && !s.password_set) return { label: 'No password', cls: 'text-ink-muted' }
  return { label: 'Ready', cls: 'text-success' }
})

async function replacePassword() {
  smtp.replacing = true
  smtp.password = ''
  await nextTick()
  passwordInput.value?.focus()
}

async function saveSmtp() {
  smtpState.value = 'saving'
  smtpError.value = null
  try {
    const s = await settings.update(smtpPatch())
    resetSmtp(s)
    smtpState.value = 'saved'
    setTimeout(() => smtpState.value === 'saved' && (smtpState.value = 'idle'), 1800)
  } catch (e) {
    smtpError.value = (e as Error).message
    smtpState.value = 'error'
  }
}

const smtpTest = reactive<TestState>({ testing: false, result: null })

async function testSmtp() {
  const payload: SMTPSettingsPatch = {
    host: smtp.host.trim() || null,
    port: smtp.port.trim() ? Number(smtp.port) : null,
    security: smtp.security,
    username: smtp.username.trim() || null,
    from_email: smtp.from_email.trim() || null,
  }
  if (smtp.replacing && smtp.password !== null) {
    payload.password = smtp.password.trim() || null
  }
  smtpTest.testing = true
  smtpTest.result = null
  try {
    smtpTest.result = await settingsApi.testSmtp(payload)
  } catch (e) {
    smtpTest.result = { ok: false, message: (e as Error).message, latency_ms: null, model: null }
  } finally {
    smtpTest.testing = false
  }
}

// --- Discover sources (saved on change) ------------------------------------------------------

const SOURCE_TIPS: Record<string, string> = {
  wolnelektury:
    'Polish public-domain literature and freely licensed translations from Fundacja Nowoczesna Polska (about 2,500 works).',
  gutenberg:
    'About 75,000 public-domain books, mostly English. Public domain by US rules: some may still be protected in the EU.',
}
const MIRROR_TIP =
  'Downloads try this address first and fall back to www.gutenberg.org. It must serve Gutenberg’s usual file layout (…/cache/epub/<number>/). The catalogue always comes from the main site. See gutenberg.org/MIRRORS.ALL for the list of mirrors.'

const discoverSources = ref<DiscoverSource[]>([])
const discoverError = ref<string | null>(null)
const mirrorDraft = ref('')
const mirrorState = ref<'idle' | 'saving' | 'saved' | 'error'>('idle')
const mirrorError = ref<string | null>(null)
let discoverTimer: ReturnType<typeof setTimeout> | undefined

function setSources(list: DiscoverSource[]) {
  discoverSources.value = list
  clearTimeout(discoverTimer)
  // Follow a running catalogue download until it finishes.
  if (list.some((s) => s.syncing)) discoverTimer = setTimeout(loadDiscover, 2000)
}

async function loadDiscover() {
  try {
    setSources(await discoverApi.sources())
    const pg = discoverSources.value.find((s) => s.kind === 'gutenberg')
    if (mirrorState.value === 'idle') mirrorDraft.value = pg?.mirror_url ?? ''
    discoverError.value = null
  } catch (e) {
    discoverError.value = (e as Error).message
  }
}

function replaceSource(updated: DiscoverSource) {
  setSources(discoverSources.value.map((s) => (s.name === updated.name ? updated : s)))
}

async function toggleSource(source: DiscoverSource, enabled: boolean) {
  replaceSource({ ...source, enabled }) // optimistic
  try {
    replaceSource(await discoverApi.updateSource(source.name, { enabled }))
  } catch (e) {
    replaceSource(source)
    discoverError.value = (e as Error).message
  }
}

async function refreshCatalogue(source: DiscoverSource) {
  replaceSource({ ...source, syncing: true, last_error: null })
  try {
    replaceSource(await discoverApi.sync(source.name))
  } catch (e) {
    replaceSource(source)
    discoverError.value = (e as Error).message
  }
}

const addingCatalogue = ref(false)
const removingSource = ref<DiscoverSource | null>(null)
const removeOpen = computed({
  get: () => removingSource.value !== null,
  set: (v) => {
    if (!v) removingSource.value = null
  },
})

function sourceTip(src: DiscoverSource): string | null {
  if (SOURCE_TIPS[src.kind]) return SOURCE_TIPS[src.kind] ?? null
  return src.url ? `OPDS catalogue at ${src.url}. Only free downloads are listed.` : null
}

function onCatalogueAdded(source: DiscoverSource) {
  setSources([...discoverSources.value, source])
}

async function doRemoveSource() {
  const src = removingSource.value
  if (!src) return
  await discoverApi.removeSource(src.name)
  setSources(discoverSources.value.filter((s) => s.name !== src.name))
}

async function saveMirror(source: DiscoverSource) {
  const value = mirrorDraft.value.trim()
  if (value === (source.mirror_url ?? '')) return
  mirrorState.value = 'saving'
  try {
    const updated = await discoverApi.updateSource(source.name, { mirror_url: value || null })
    replaceSource(updated)
    mirrorDraft.value = updated.mirror_url ?? ''
    mirrorState.value = 'saved'
    mirrorError.value = null
    setTimeout(() => mirrorState.value === 'saved' && (mirrorState.value = 'idle'), 1600)
  } catch (e) {
    mirrorError.value = (e as Error).message
    mirrorState.value = 'error'
  }
}

onMounted(loadDiscover)
onBeforeUnmount(() => clearTimeout(discoverTimer))

// --- Web clips (saved on change) ----------------------------------------------------------------

const libraries = useLibrariesStore()
const folders = useFoldersStore()
const clipState = ref<'idle' | 'saved' | 'error'>('idle')
const clipError = ref<string | null>(null)
let clipTimer: ReturnType<typeof setTimeout> | undefined

onMounted(async () => {
  if (!libraries.loaded) await libraries.load().catch(() => {})
  await Promise.all(libraries.items.map((l) => folders.load(l.id).catch(() => {})))
})

/** Every library, then each of its folders indented: `"<library>:<folder or empty>"`. */
const clipDestinations = computed(() =>
  libraries.items.flatMap((l) => [
    { value: `${l.id}:`, label: l.name },
    ...flattenTree(buildTree(folders.list(l.id))).map((n) => ({
      value: `${l.id}:${n.folder.id}`,
      label: [l.name, ...folders.pathOf(l.id, n.folder.id).map((f) => f.name)].join(' / '),
    })),
  ]),
)
const clipDestination = computed(() => {
  const c = settings.data?.clips
  return c?.library_id ? `${c.library_id}:${c.folder_id ?? ''}` : ''
})

async function setClips(patch: Partial<ClipsSettings>) {
  if (!settings.data) return
  const before = { ...settings.data.clips }
  settings.data.clips = { ...before, ...patch } // optimistic
  try {
    await settings.update({ clips: patch })
    clipState.value = 'saved'
    clipError.value = null
  } catch (e) {
    if (settings.data) settings.data.clips = before
    clipError.value = (e as Error).message
    clipState.value = 'error'
  }
  clearTimeout(clipTimer)
  clipTimer = setTimeout(() => clipState.value === 'saved' && (clipState.value = 'idle'), 1800)
}

function setClipDestination(value: string) {
  const [lib, folder] = value.split(':')
  setClips({ library_id: lib ? Number(lib) : null, folder_id: folder ? Number(folder) : null })
}

// --- Metadata (saved on change) -----------------------------------------------------------------

const PROVIDERS: { name: ProviderName; label: string; tip: string }[] = [
  {
    name: 'bn',
    label: 'Biblioteka Narodowa',
    tip: 'The Polish national library catalogue (data.bn.org.pl): authoritative records for Polish editions. No covers.',
  },
  {
    name: 'google_books',
    label: 'Google Books',
    tip: 'Good for English books and ISBN lookups; often has covers and descriptions.',
  },
  {
    name: 'open_library',
    label: 'Open Library',
    tip: 'The Internet Archive’s open catalogue: English and older books, covers.',
  },
]

const metaState = ref<'idle' | 'saved' | 'error'>('idle')
const metaError = ref<string | null>(null)
let metaTimer: ReturnType<typeof setTimeout> | undefined

async function setMetadata(patch: NonNullable<SettingsPatch['metadata']>) {
  const before = settings.data ? structuredClone(settings.data.metadata) : null
  if (settings.data) {
    // Optimistic: the switch moves at once, the request follows.
    const m: MetadataSettings = settings.data.metadata
    settings.data.metadata = {
      ...m,
      ...patch,
      providers: { ...m.providers, ...(patch.providers ?? {}) },
    } as MetadataSettings
  }
  try {
    await settings.update({ metadata: patch })
    metaState.value = 'saved'
    metaError.value = null
  } catch (e) {
    if (settings.data && before) settings.data.metadata = before
    metaError.value = (e as Error).message
    metaState.value = 'error'
  }
  clearTimeout(metaTimer)
  metaTimer = setTimeout(() => metaState.value === 'saved' && (metaState.value = 'idle'), 1800)
}

// --- Access (Authentication) --------------------------------------------------------------------

const authCurrent = ref('')
const authNew = ref('')
const authConfirm = ref('')
const authBusy = ref(false)
const authState = ref<'idle' | 'saved' | 'error'>('idle')
const authMessage = ref<string | null>(null)
const authDisabling = ref(false)

function clearAuthForm() {
  authCurrent.value = ''
  authNew.value = ''
  authConfirm.value = ''
  authDisabling.value = false
}

async function savePassword() {
  authMessage.value = null
  if (authNew.value.length < 8) {
    authState.value = 'error'
    authMessage.value = 'Password must be at least 8 characters.'
    return
  }
  if (authNew.value !== authConfirm.value) {
    authState.value = 'error'
    authMessage.value = 'Passwords do not match.'
    return
  }
  authBusy.value = true
  try {
    await auth.updateSettings({
      mode: 'password',
      current_password: auth.enabled ? authCurrent.value : null,
      new_password: authNew.value,
    })
    clearAuthForm()
    authState.value = 'saved'
    authMessage.value = auth.enabled ? 'Password saved' : 'Password enabled'
    setTimeout(() => authState.value === 'saved' && (authState.value = 'idle'), 2200)
  } catch (e) {
    authState.value = 'error'
    authMessage.value = (e as Error).message
  } finally {
    authBusy.value = false
  }
}

async function disablePassword() {
  authMessage.value = null
  if (!authCurrent.value) {
    authState.value = 'error'
    authMessage.value = 'Enter your current password to turn off authentication.'
    return
  }
  authBusy.value = true
  try {
    await auth.updateSettings({ mode: 'none', current_password: authCurrent.value })
    clearAuthForm()
    authState.value = 'saved'
    authMessage.value = 'Password protection turned off'
    setTimeout(() => authState.value === 'saved' && (authState.value = 'idle'), 2200)
  } catch (e) {
    authState.value = 'error'
    authMessage.value = (e as Error).message
  } finally {
    authBusy.value = false
  }
}
</script>

<template>
  <div class="px-14 pb-24 pt-7 max-md:px-4 max-md:pt-4">
    <header class="flex items-end gap-3">
      <NavToggle class="mb-1.5" />
      <h1 class="page-title font-display flex-1 text-[40px] leading-[1.1] text-ink max-sm:text-[30px]">Settings</h1>
    </header>

    <div class="max-w-[920px]">
      <p v-if="error && !settings.data" class="mt-10 text-[14px] text-danger">{{ error }}</p>

      <form v-if="settings.data" id="ai" class="settings-section" @submit.prevent="save">
        <div class="section-lead">
          <h2 class="font-display text-[22px] font-normal">
            AI models
            <InfoTip
              label="About AI models"
              text="Any OpenAI-compatible provider, paid per use (DeepSeek, OpenRouter, Gemini, OpenAI…). Used only for PDFs. Keys are stored encrypted and never shown again."
            />
          </h2>
        </div>

        <div class="min-w-0 flex-[999_1_420px]">
          <div class="grid grid-cols-[repeat(auto-fit,minmax(260px,1fr))] gap-4">
            <fieldset v-for="card in cards" :key="card.kind" class="ai-card">
              <legend class="sr-only">{{ card.title }}</legend>
              <div class="flex items-baseline">
                <span class="font-display flex-1 text-[18px]" aria-hidden="true">{{ card.title }}</span>
                <span class="text-[12px]" :class="status(card.kind).cls">{{ status(card.kind).label }}</span>
              </div>

              <label class="flex flex-col gap-1">
                <span class="label-caps flex items-center">
                  Base URL
                  <InfoTip :label="`About the ${card.title.toLowerCase()} base URL`" :text="URL_HINT" />
                </span>
                <input
                  v-model="drafts[card.kind].base_url"
                  type="url"
                  inputmode="url"
                  class="field text-[14px]"
                  placeholder="https://api.deepseek.com"
                  spellcheck="false"
                  autocomplete="off"
                />
              </label>

              <div class="flex flex-col gap-1">
                <label :for="`key-${card.kind}`" class="label-caps">API key</label>
                <div
                  v-if="!drafts[card.kind].replacing && profile(card.kind)?.api_key_set"
                  class="flex min-h-9 items-center gap-2.5 border-b-[0.5px] border-line-strong"
                >
                  <span :id="`key-${card.kind}`" class="flex-1 truncate text-[14px] tabular-nums text-ink-muted">
                    {{ profile(card.kind)?.api_key_hint }}
                  </span>
                  <button type="button" class="link text-[15px]" @click="replaceKey(card.kind)">Replace</button>
                </div>
                <div v-else class="flex items-center gap-2.5">
                  <input
                    :id="`key-${card.kind}`"
                    :ref="(el) => (keyInputs[card.kind] = el as HTMLInputElement | null)"
                    v-model="drafts[card.kind].api_key"
                    type="password"
                    class="field flex-1 text-[14px]"
                    :placeholder="profile(card.kind)?.api_key_set ? 'New key (empty removes it)' : 'sk-…'"
                    autocomplete="off"
                    spellcheck="false"
                  />
                  <button
                    v-if="profile(card.kind)?.api_key_set"
                    type="button"
                    class="link text-[15px]"
                    @click="keepKey(card.kind)"
                  >
                    Keep
                  </button>
                </div>
              </div>

              <label class="flex flex-col gap-1">
                <span class="label-caps flex items-center">
                  Model
                  <InfoTip :label="`About the ${card.title.toLowerCase()}`" :text="card.modelHint" />
                </span>
                <input
                  v-model="drafts[card.kind].model"
                  class="field text-[14px]"
                  :placeholder="card.example"
                  spellcheck="false"
                  autocomplete="off"
                />
              </label>

              <div class="flex flex-wrap items-center gap-x-3 gap-y-1 pt-1">
                <button
                  type="button"
                  class="link text-[14px]"
                  :disabled="aiTests[card.kind].testing || !drafts[card.kind].base_url.trim() || !drafts[card.kind].model.trim()"
                  @click="testAi(card.kind)"
                >
                  {{ aiTests[card.kind].testing ? 'Testing…' : 'Test connection' }}
                </button>
                <span
                  v-if="aiTests[card.kind].result"
                  class="text-[12px]"
                  :class="aiTests[card.kind].result!.ok ? 'text-success' : 'text-danger'"
                  aria-live="polite"
                >
                  {{ aiTests[card.kind].result!.message }}
                  <template v-if="aiTests[card.kind].result!.ok && aiTests[card.kind].result!.latency_ms != null">
                    ({{ aiTests[card.kind].result!.latency_ms }} ms)
                  </template>
                </span>
              </div>
            </fieldset>
          </div>

          <div class="mt-5 flex items-center gap-4">
            <button type="submit" class="btn btn-primary" :disabled="!dirty || saveState === 'saving'">
              Save changes
            </button>
            <span
              class="text-[13px] transition-opacity duration-200"
              :class="[
                saveState === 'error' ? 'text-danger' : 'text-ink-muted',
                saveState === 'saved' || saveState === 'error' ? 'opacity-100' : 'opacity-0',
              ]"
              aria-live="polite"
            >
              {{ saveState === 'error' ? error : 'Saved' }}
            </span>
          </div>
        </div>
      </form>

      <form v-if="settings.data" id="smtp" class="settings-section" @submit.prevent="saveSmtp">
        <div class="section-lead">
          <h2 class="font-display text-[22px] font-normal">
            Email for Kindle
            <InfoTip
              label="About sending email"
              text="Books go to your Kindles as email attachments through this account. Add its address to Amazon's Approved Personal Document E-mail List. The password is stored encrypted and never shown again."
            />
          </h2>
          <RouterLink :to="{ name: 'kindle' }" class="link mt-1 text-[15px]">Manage Kindles</RouterLink>
        </div>

        <div class="min-w-0 flex-[999_1_420px]">
          <fieldset class="ai-card">
            <legend class="sr-only">SMTP server</legend>
            <div class="flex items-baseline gap-3">
              <span class="font-display flex-1 text-[18px]" aria-hidden="true">SMTP server</span>
              <button type="button" class="link text-[15px]" @click="useGmail">Use Gmail</button>
              <InfoTip
                label="About Gmail"
                text="Fills in smtp.gmail.com, port 587 and STARTTLS. Gmail needs an App Password (Google Account › Security › App passwords), not your usual password; use your Gmail address as the username."
              />
              <span class="text-[12px]" :class="smtpStatus.cls">{{ smtpStatus.label }}</span>
            </div>

            <div class="grid grid-cols-[2fr_1fr_1fr] gap-5 max-sm:grid-cols-1">
              <label class="flex flex-col gap-1">
                <span class="label-caps">Server</span>
                <input v-model="smtp.host" class="field text-[14px]" placeholder="smtp.gmail.com" spellcheck="false" autocomplete="off" />
              </label>
              <label class="flex flex-col gap-1">
                <span class="label-caps">Port</span>
                <input
                  v-model="smtp.port"
                  class="field text-[14px] tabular-nums"
                  inputmode="numeric"
                  pattern="\d{1,5}"
                  :placeholder="String(DEFAULT_PORTS[smtp.security])"
                />
              </label>
              <label class="flex flex-col gap-1">
                <span class="label-caps">Security</span>
                <select v-model="smtp.security" class="field text-[14px]">
                  <option value="starttls">STARTTLS</option>
                  <option value="ssl">SSL/TLS</option>
                  <option value="none">None</option>
                </select>
              </label>
            </div>

            <div class="grid grid-cols-2 gap-5 max-sm:grid-cols-1">
              <label class="flex flex-col gap-1">
                <span class="label-caps">Username</span>
                <input v-model="smtp.username" class="field text-[14px]" placeholder="you@gmail.com" spellcheck="false" autocomplete="off" />
              </label>
              <div class="flex flex-col gap-1">
                <label for="smtp-password" class="label-caps">Password</label>
                <div
                  v-if="!smtp.replacing && settings.data.smtp.password_set"
                  class="flex min-h-9 items-center gap-2.5 border-b-[0.5px] border-line-strong"
                >
                  <span id="smtp-password" class="flex-1 truncate text-[14px] tabular-nums text-ink-muted">
                    {{ settings.data.smtp.password_hint }}
                  </span>
                  <button type="button" class="link text-[15px]" @click="replacePassword">Replace</button>
                </div>
                <div v-else class="flex items-center gap-2.5">
                  <input
                    id="smtp-password"
                    ref="passwordInput"
                    v-model="smtp.password"
                    type="password"
                    class="field flex-1 text-[14px]"
                    :placeholder="settings.data.smtp.password_set ? 'New password (empty removes it)' : 'App password'"
                    autocomplete="new-password"
                    spellcheck="false"
                  />
                  <button
                    v-if="settings.data.smtp.password_set"
                    type="button"
                    class="link text-[15px]"
                    @click="(smtp.replacing = false), (smtp.password = null)"
                  >
                    Keep
                  </button>
                </div>
              </div>
            </div>

            <div class="grid grid-cols-[2fr_1fr] gap-5 max-sm:grid-cols-1">
              <label class="flex flex-col gap-1">
                <span class="label-caps flex items-center">
                  From address
                  <InfoTip
                    label="About the sender address"
                    text="The address Amazon sees. It must be on your Approved Personal Document E-mail List. Empty uses the username."
                  />
                </span>
                <input
                  v-model="smtp.from_email"
                  type="email"
                  class="field text-[14px]"
                  :placeholder="smtp.username.includes('@') ? smtp.username : 'you@gmail.com'"
                  spellcheck="false"
                  autocomplete="off"
                />
              </label>
              <label class="flex flex-col gap-1">
                <span class="label-caps flex items-center">
                  Size limit (MB)
                  <InfoTip
                    label="About the size limit"
                    text="Larger EPUBs are not sent unless you choose to shrink their images. Mail encoding adds about a third, so 20 MB becomes roughly 27 MB on the wire."
                  />
                </span>
                <input v-model="smtp.limit" class="field text-[14px] tabular-nums" inputmode="decimal" />
              </label>
            </div>
          </fieldset>

          <div class="mt-5 flex flex-wrap items-center gap-4">
            <button type="submit" class="btn btn-primary" :disabled="!smtpDirty || smtpState === 'saving'">Save changes</button>
            <button
              type="button"
              class="btn btn-secondary"
              :disabled="smtpTest.testing || !smtp.host.trim()"
              @click="testSmtp"
            >
              {{ smtpTest.testing ? 'Testing…' : 'Test connection' }}
            </button>
            <span
              class="text-[13px] transition-opacity duration-200"
              :class="[
                smtpState === 'error' ? 'text-danger' : 'text-ink-muted',
                smtpState === 'saved' || smtpState === 'error' ? 'opacity-100' : 'opacity-0',
              ]"
              aria-live="polite"
            >
              {{ smtpState === 'error' ? smtpError : 'Saved' }}
            </span>
          </div>
          <p
            v-if="smtpTest.result"
            class="mt-3 text-[13px]"
            :class="smtpTest.result.ok ? 'text-success' : 'text-danger'"
            aria-live="polite"
          >
            {{ smtpTest.result.message }}
            <template v-if="smtpTest.result.ok && smtpTest.result.latency_ms != null">
              ({{ smtpTest.result.latency_ms }} ms)
            </template>
          </p>
        </div>
      </form>

      <section v-if="settings.data" id="metadata" class="settings-section" aria-labelledby="metadata-h">
        <div class="section-lead">
          <h2 id="metadata-h" class="font-display text-[22px] font-normal">
            Metadata
            <InfoTip
              label="About metadata lookups"
              text="Titles, authors, descriptions and covers come from the file first, then from these catalogues. Lookups run in the background and are cached; fields you typed yourself are never replaced automatically."
            />
          </h2>
          <span
            class="mt-1 block text-[13px] transition-opacity duration-200"
            :class="[metaState === 'error' ? 'text-danger' : 'text-ink-muted', metaState === 'idle' ? 'opacity-0' : 'opacity-100']"
            aria-live="polite"
          >
            {{ metaState === 'error' ? metaError : 'Saved' }}
          </span>
        </div>

        <div class="min-w-0 flex-[999_1_420px]">
          <fieldset class="ai-card !gap-0 !py-2">
            <legend class="sr-only">Catalogues</legend>
            <div
              v-for="(p, i) in PROVIDERS"
              :key="p.name"
              class="flex min-h-12 items-center gap-3"
              :class="{ 'border-b-[0.5px] border-line': i < PROVIDERS.length - 1 }"
            >
              <input
                :id="`provider-${p.name}`"
                type="checkbox"
                class="h-[18px] w-[18px] accent-accent"
                :checked="settings.data.metadata.providers[p.name]"
                @change="setMetadata({ providers: { [p.name]: ($event.target as HTMLInputElement).checked } })"
              />
              <label :for="`provider-${p.name}`" class="flex-1 cursor-pointer text-[14px]">{{ p.label }}</label>
              <InfoTip :label="`About ${p.label}`" :text="p.tip" />
            </div>
          </fieldset>

          <div class="mt-3 flex flex-col px-5">
            <div class="flex min-h-11 items-center gap-3">
              <input
                id="lookup-on-upload"
                type="checkbox"
                class="h-[18px] w-[18px] accent-accent"
                :checked="settings.data.metadata.lookup_on_upload"
                @change="setMetadata({ lookup_on_upload: ($event.target as HTMLInputElement).checked })"
              />
              <label for="lookup-on-upload" class="flex-1 cursor-pointer text-[14px]">Look up books when they are added</label>
              <InfoTip
                label="About automatic lookups"
                text="New books are looked up in the catalogues above. A sure match (same ISBN, or the same title and author) is applied on its own; otherwise use Find metadata on the book. The file's own metadata and cover are always read."
              />
            </div>
            <div class="flex min-h-11 items-center gap-3">
              <input
                id="ai-cleanup"
                type="checkbox"
                class="h-[18px] w-[18px] accent-accent"
                :checked="settings.data.metadata.ai_cleanup"
                @change="setMetadata({ ai_cleanup: ($event.target as HTMLInputElement).checked })"
              />
              <label for="ai-cleanup" class="flex-1 cursor-pointer text-[14px]">
                Clean up titles with the text model
                <span v-if="!settings.data.ai.text.configured" class="ml-1.5 text-[12px] text-ink-muted">needs a text model</span>
              </label>
              <InfoTip
                label="About AI clean-up"
                text="When a file has no usable title or author inside, the text model reads its name and first pages and suggests them. A few hundred tokens per book."
              />
            </div>
          </div>
        </div>
      </section>

      <section id="discover" class="settings-section" aria-labelledby="discover-h">
        <div class="section-lead">
          <h2 id="discover-h" class="font-display text-[22px] font-normal">
            Discover
            <InfoTip
              label="About Discover sources"
              text="Open libraries of public-domain and freely licensed books, searched on the Discover page. Each catalogue is copied to this server and refreshed weekly; books are downloaded only when you add them."
            />
          </h2>
          <p v-if="discoverError" class="mt-1 text-[13px] text-danger" role="alert">{{ discoverError }}</p>
        </div>

        <div class="min-w-0 flex-[999_1_420px]">
          <fieldset class="ai-card !gap-0 !py-2">
            <legend class="sr-only">Sources</legend>
            <div
              v-for="(src, i) in discoverSources"
              :key="src.name"
              class="py-2.5"
              :class="{ 'border-b-[0.5px] border-line': i < discoverSources.length - 1 }"
            >
              <div class="flex min-h-8 items-center gap-3">
                <input
                  :id="`source-${src.name}`"
                  type="checkbox"
                  class="h-[18px] w-[18px] accent-accent"
                  :checked="src.enabled"
                  @change="toggleSource(src, ($event.target as HTMLInputElement).checked)"
                />
                <label :for="`source-${src.name}`" class="flex-1 cursor-pointer text-[14px]">{{ src.label }}</label>
                <InfoTip v-if="sourceTip(src)" :label="`About ${src.label}`" :text="sourceTip(src) ?? ''" />
                <button
                  v-if="src.enabled"
                  type="button"
                  class="link text-[15px]"
                  :disabled="src.syncing"
                  @click="refreshCatalogue(src)"
                >
                  Refresh catalogue
                </button>
                <button
                  v-if="src.removable"
                  type="button"
                  class="link text-[15px]"
                  :disabled="src.syncing"
                  @click="removingSource = src"
                >
                  Remove
                </button>
              </div>
              <p
                class="ml-[30px] text-[13px]"
                :class="sourceStatus(src, formatRelative).danger ? 'text-danger' : 'text-ink-muted'"
                aria-live="polite"
              >
                {{ sourceStatus(src, formatRelative).text }}
              </p>
              <div v-if="src.kind === 'gutenberg' && src.enabled" class="ml-[30px] mt-3">
                <label :for="`mirror-${src.name}`" class="flex items-center text-[13px] text-ink-muted">
                  Download mirror
                  <InfoTip label="About Gutenberg mirrors" :text="MIRROR_TIP" />
                </label>
                <input
                  :id="`mirror-${src.name}`"
                  v-model="mirrorDraft"
                  type="url"
                  inputmode="url"
                  class="field w-full text-[14px]"
                  placeholder="https://www.gutenberg.org"
                  @keydown.enter.prevent="saveMirror(src)"
                  @blur="saveMirror(src)"
                />
                <span
                  class="mt-1 block text-[12px]"
                  :class="mirrorState === 'error' ? 'text-danger' : 'text-ink-muted'"
                  aria-live="polite"
                >
                  {{ mirrorState === 'error' ? mirrorError : mirrorState === 'saving' ? 'Saving…' : mirrorState === 'saved' ? 'Saved' : '' }}
                </span>
              </div>
            </div>
          </fieldset>
          <button type="button" class="btn btn-secondary mt-3" @click="addingCatalogue = true">
            Add OPDS catalogue…
          </button>
        </div>
        <AddCatalogueDialog v-model:open="addingCatalogue" @added="onCatalogueAdded" />
        <ConfirmDialog
          v-model:open="removeOpen"
          :title="`Remove ${removingSource?.label ?? 'catalogue'}?`"
          message="Its books disappear from Discover. Books you already added stay in your libraries."
          confirm-label="Remove"
          danger
          :action="doRemoveSource"
        />
      </section>

      <section v-if="settings.data" id="clips" class="settings-section" aria-labelledby="clips-h">
        <div class="section-lead">
          <h2 id="clips-h" class="font-display text-[22px] font-normal">
            Web clips
            <InfoTip
              label="About web clips"
              text="Add books › From the web, or Share › Alexandria on Android, turns an article into an EPUB: its text, figures, code, tables, notes and links, without menus or ads. Alexandria downloads the page itself, so paywalled, logged-in and JavaScript-only pages can't be clipped."
            />
          </h2>
          <span
            class="mt-1 block text-[13px] transition-opacity duration-200"
            :class="[clipState === 'error' ? 'text-danger' : 'text-ink-muted', clipState === 'idle' ? 'opacity-0' : 'opacity-100']"
            aria-live="polite"
          >
            {{ clipState === 'error' ? clipError : 'Saved' }}
          </span>
        </div>

        <div class="flex min-w-0 flex-[999_1_420px] flex-col gap-1 px-5">
          <label for="clip-destination" class="label-caps flex items-center">
            Shared links go to
            <InfoTip
              label="About the destination"
              text="Where links shared from another app land. In Add books, clips go where the dialog's Into says."
            />
          </label>
          <select
            id="clip-destination"
            class="field font-display text-[16px]"
            :value="clipDestination"
            @change="setClipDestination(($event.target as HTMLSelectElement).value)"
          >
            <option value="">{{ libraries.items[0] ? `The first library (${libraries.items[0].name})` : 'The first library' }}</option>
            <option v-for="d in clipDestinations" :key="d.value" :value="d.value">{{ d.label }}</option>
          </select>

          <div class="mt-3 flex min-h-11 items-center gap-3">
            <input
              id="clip-ai"
              type="checkbox"
              class="h-[18px] w-[18px] accent-accent"
              :checked="settings.data.clips.ai_select"
              @change="setClips({ ai_select: ($event.target as HTMLInputElement).checked })"
            />
            <label for="clip-ai" class="flex-1 cursor-pointer text-[14px]">
              Choose the article with the text model
              <span v-if="!settings.data.ai.text.configured" class="ml-1.5 text-[12px] text-ink-muted">needs a text model</span>
            </label>
            <InfoTip
              label="About AI selection"
              text="The text model sees an outline of the page (a line per paragraph, heading, image or code block) and picks the ones that belong to the article. It never rewrites the text: the book is built from the page itself. A few thousand tokens per clip; without a text model, a built-in heuristic chooses."
            />
          </div>
          <div class="flex min-h-11 items-center gap-3">
            <input
              id="clip-auto"
              type="checkbox"
              class="h-[18px] w-[18px] accent-accent"
              :checked="settings.data.clips.auto_submit"
              @change="setClips({ auto_submit: ($event.target as HTMLInputElement).checked })"
            />
            <label for="clip-auto" class="flex-1 cursor-pointer text-[14px]">Clip shared links without asking</label>
            <InfoTip
              label="About sharing"
              text="On Android, install Alexandria to the home screen, then use Share › Alexandria in any app. With this on, the link is clipped at once; off, you can change the destination first. iPhone and iPad can't share to web apps: copy the link and use Add books › From the web."
            />
          </div>
        </div>
      </section>

      <section id="offline" class="settings-section" aria-labelledby="offline-h">
        <div class="section-lead">
          <h2 id="offline-h" class="font-display text-[22px] font-normal">
            This device
            <InfoTip
              label="About offline reading"
              text="Every book you open in the reader is saved in this browser or installed app, with its cover and details, so you can read it without a connection. Reading positions from offline sessions are sent to the server when it can be reached again."
            />
          </h2>
          <p class="mt-1 text-[13px] text-ink-muted">{{ offline.online ? 'Online' : 'Offline' }}</p>
        </div>

        <div class="min-w-0 flex-[999_1_420px]">
          <div class="flex min-h-12 flex-wrap items-center gap-x-4 gap-y-2 text-[14px]">
            <span class="flex-1">
              {{ offline.list.length ? `${plural(offline.list.length, 'book', 'books')} saved for offline reading` : 'No books saved for offline reading yet' }}
            </span>
            <span v-if="offline.list.length" class="tabular-nums text-ink-muted">{{ formatBytes(offline.totalBytes) }}</span>
            <button v-if="offline.list.length" type="button" class="link text-[15px]" @click="clearingOffline = true">
              Remove all
            </button>
          </div>
        </div>
        <ConfirmDialog
          v-model:open="clearingOffline"
          title="Remove the saved books?"
          message="They stay in your libraries on the server; only the copies on this device are removed. Books you open again are saved again."
          confirm-label="Remove"
          danger
          :action="offline.clear"
        />
      </section>

      <section v-if="settings.data && auth.status" id="access" class="settings-section !border-b-0" aria-labelledby="access-h">
        <div class="section-lead">
          <h2 id="access-h" class="font-display text-[22px] font-normal">
            Access
            <InfoTip
              label="About access protection"
              text="Optional single-operator password sign-in with a 30-day HttpOnly session cookie. Can also be forced via ALEXANDRIA_AUTH_MODE."
            />
          </h2>
          <p class="mt-1 text-[13px]" :class="auth.enabled ? 'text-success' : 'text-ink-muted'">
            {{ auth.enabled ? 'Password protected' : 'No authentication' }}
          </p>
        </div>

        <div class="min-w-0 flex-[999_1_420px]">
          <p v-if="auth.lockedByEnv" class="mb-4 text-[13px] text-ink-muted">
            Authentication mode is locked to <code class="tabular-nums">{{ auth.status.mode }}</code> by
            <code>ALEXANDRIA_AUTH_MODE</code>.
          </p>

          <form
            v-if="auth.enabled || !auth.lockedByEnv"
            class="ai-card"
            @submit.prevent="authDisabling ? disablePassword() : savePassword()"
          >
            <div class="flex items-baseline gap-3">
              <span class="font-display flex-1 text-[18px]">
                {{ authDisabling ? 'Turn off password protection' : auth.enabled ? 'Change password' : 'Enable password protection' }}
              </span>
              <button
                v-if="auth.enabled && !auth.lockedByEnv"
                type="button"
                class="link text-[15px]"
                @click="(authDisabling = !authDisabling), (authMessage = null)"
              >
                {{ authDisabling ? 'Change password instead' : 'Turn off password' }}
              </button>
            </div>

            <label v-if="auth.enabled" class="flex flex-col gap-1">
              <span class="label-caps">Current password</span>
              <input
                v-model="authCurrent"
                type="password"
                class="field text-[14px]"
                autocomplete="current-password"
                required
              />
            </label>

            <template v-if="!authDisabling">
              <div class="grid grid-cols-2 gap-5 max-sm:grid-cols-1">
                <label class="flex flex-col gap-1">
                  <span class="label-caps">New password</span>
                  <input
                    v-model="authNew"
                    type="password"
                    class="field text-[14px]"
                    placeholder="At least 8 characters"
                    autocomplete="new-password"
                    minlength="8"
                    required
                  />
                </label>
                <label class="flex flex-col gap-1">
                  <span class="label-caps">Confirm password</span>
                  <input
                    v-model="authConfirm"
                    type="password"
                    class="field text-[14px]"
                    placeholder="Repeat password"
                    autocomplete="new-password"
                    minlength="8"
                    required
                  />
                </label>
              </div>
            </template>

            <div class="flex flex-wrap items-center gap-4 pt-1">
              <button
                type="submit"
                class="btn"
                :class="authDisabling ? 'btn-secondary' : 'btn-primary'"
                :disabled="authBusy"
              >
                {{
                  authBusy
                    ? 'Saving…'
                    : authDisabling
                      ? 'Turn off password'
                      : auth.enabled
                        ? 'Update password'
                        : 'Enable password'
                }}
              </button>
              <span
                v-if="authMessage"
                class="text-[13px]"
                :class="authState === 'error' ? 'text-danger' : 'text-ink-muted'"
                aria-live="polite"
              >
                {{ authMessage }}
              </span>
            </div>
          </form>
        </div>
      </section>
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
.settings-section {
  display: flex;
  flex-wrap: wrap;
  gap: 24px 48px;
  margin-top: 40px;
  padding-bottom: 36px;
  border-bottom: 0.5px solid var(--color-line);
}
.section-lead {
  flex: 1 1 200px;
  max-width: 240px;
}
.ai-card {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
  margin: 0;
  background: var(--color-ground-raised);
  border: 0.5px solid var(--color-line);
  border-radius: var(--radius-panel);
  padding: 18px 20px 20px;
}
</style>
