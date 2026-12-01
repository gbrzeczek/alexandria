<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import ClipFromWeb from '@/components/ClipFromWeb.vue'
import InfoTip from '@/components/InfoTip.vue'
import NavToggle from '@/components/NavToggle.vue'
import { extractUrls } from '@/lib/clips'
import { buildTree, flattenTree, useFoldersStore } from '@/stores/folders'
import { useLibrariesStore } from '@/stores/libraries'
import { useSettingsStore } from '@/stores/settings'

// The Android share target (manifest `share_target`, SPEC §3.11): GET /share?title=&text=&url=.
const route = useRoute()
const router = useRouter()
const libraries = useLibrariesStore()
const folders = useFoldersStore()
const settings = useSettingsStore()

const first = (v: unknown) => (Array.isArray(v) ? v[0] : v) as string | undefined
// Many apps put the link in `text` ("Look at this: https://…"), not in `url`.
const sharedUrl = computed(
  () => extractUrls(first(route.query.url) ?? '')[0] ?? extractUrls(first(route.query.text) ?? '')[0] ?? null,
)
const sharedTitle = computed(() => (first(route.query.title) ?? '').trim() || null)

const ready = ref(false)
const error = ref<string | null>(null)
const destination = ref('')
const autoSubmit = ref(true)

const options = computed(() =>
  libraries.items.flatMap((l) => [
    { value: `${l.id}:`, label: l.name },
    ...flattenTree(buildTree(folders.list(l.id))).map((n) => ({
      value: `${l.id}:${n.folder.id}`,
      label: [l.name, ...folders.pathOf(l.id, n.folder.id).map((f) => f.name)].join(' / '),
    })),
  ]),
)
const libraryId = computed(() => Number(destination.value.split(':')[0]) || 0)
const folderId = computed(() => Number(destination.value.split(':')[1]) || null)
const libraryName = computed(() => libraries.byId(libraryId.value)?.name ?? '')
const library = computed(() => libraries.byId(libraryId.value) ?? null)

onMounted(async () => {
  try {
    const [s] = await Promise.all([settings.load(), libraries.loaded ? null : libraries.load()])
    await Promise.all(libraries.items.map((l) => folders.load(l.id).catch(() => {})))
    const c = s.clips
    const lib = (c.library_id && libraries.byId(c.library_id)) || libraries.items[0]
    if (lib) destination.value = `${lib.id}:${lib.id === c.library_id && c.folder_id ? c.folder_id : ''}`
    autoSubmit.value = c.auto_submit
  } catch (e) {
    error.value = (e as Error).message
  }
  ready.value = true
})

function openBook(id: number) {
  router.push({ name: 'book', params: { id } })
}
</script>

<template>
  <div class="px-14 pb-24 pt-7 max-md:px-4 max-md:pt-4">
    <header class="flex items-end gap-3">
      <NavToggle class="mb-1.5" />
      <h1 class="page-title font-display flex flex-1 items-center text-[40px] leading-[1.1] text-ink max-sm:text-[30px]">
        Clip a page
        <InfoTip
          label="About web clips"
          text="Alexandria downloads the page and keeps the article as an EPUB: text, figures, code, tables, notes and links, without menus or ads. Paywalled, logged-in and JavaScript-only pages can't be clipped."
        />
      </h1>
    </header>

    <div class="mt-7 flex max-w-[640px] flex-col gap-5">
      <p v-if="error" class="text-[14px] text-danger">{{ error }}</p>

      <template v-if="!sharedUrl">
        <p class="text-[15px]">There was no link in what was shared.</p>
        <p v-if="sharedTitle || route.query.text" class="text-[14px] text-ink-muted">
          {{ sharedTitle ?? route.query.text }}
        </p>
      </template>

      <p v-else-if="ready && !libraries.items.length" class="text-[15px]">
        Create a library first, then share the page again.
      </p>

      <template v-else-if="ready">
        <p v-if="sharedTitle" class="font-display text-[20px] leading-snug">{{ sharedTitle }}</p>

        <div class="flex items-center gap-2.5 text-[14px]">
          <label for="share-dest" class="text-ink-muted">Into</label>
          <select id="share-dest" v-model="destination" class="field font-display flex-1 text-[16px]">
            <option v-for="o in options" :key="o.value" :value="o.value">{{ o.label }}</option>
          </select>
        </div>

        <ClipFromWeb
          :library-id="libraryId"
          :folder-id="folderId"
          :library-name="libraryName"
          :initial-url="sharedUrl"
          :auto-submit="autoSubmit"
          @open="openBook"
        />

        <p class="text-[14px]">
          <RouterLink v-if="library" :to="{ name: 'library', params: { slug: library.slug } }" class="link text-[15px]">
            Go to {{ library.name }}
          </RouterLink>
        </p>
      </template>
    </div>
  </div>
</template>
