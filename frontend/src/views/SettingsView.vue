<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { RouterLink } from 'vue-router'
import type {
  AIKind,
  AIProfile,
  AIProfilePatch,
  AppSettings,
  MetadataSettings,
  ProviderName,
  SettingsPatch,
  SMTPSecurity,
  SMTPSettingsPatch,
} from '@/api'
import InfoTip from '@/components/InfoTip.vue'
import NavToggle from '@/components/NavToggle.vue'
import { useSettingsStore } from '@/stores/settings'

const settings = useSettingsStore()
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

          <div class="mt-5 flex items-center gap-4">
            <button type="submit" class="btn btn-primary" :disabled="!smtpDirty || smtpState === 'saving'">Save changes</button>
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
