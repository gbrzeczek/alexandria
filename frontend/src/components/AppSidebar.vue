<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { buildTree, useFoldersStore, type FolderNode } from '@/stores/folders'
import { useAuthStore } from '@/stores/auth'
import { useJobsStore } from '@/stores/jobs'
import { useLibrariesStore } from '@/stores/libraries'
import { useOfflineStore } from '@/stores/offline'
import { readPref, writePref } from '@/lib/storage'
import AppIcon from './AppIcon.vue'
import ConfirmDialog from './ConfirmDialog.vue'
import FolderTree from './FolderTree.vue'
import HintTip from './HintTip.vue'
import PromptDialog from './PromptDialog.vue'
import RowMenu from './RowMenu.vue'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const libraries = useLibrariesStore()
const folders = useFoldersStore()
const jobs = useJobsStore()
const offline = useOfflineStore()

async function signOut() {
  jobs.stop()
  await auth.logout()
  router.replace({ name: 'login' })
}

// Global pages opened directly (Jobs, Settings) fall back to the first library.
const library = computed(() => libraries.active ?? libraries.items[0] ?? null)
const tree = computed(() => (library.value ? buildTree(folders.list(library.value.id)) : []))
const activeFolderId = computed(() =>
  route.name === 'folder' ? Number(route.params.folderId) : null,
)
const expanded = ref<Set<number>>(new Set(readPref<number[]>('expanded-folders', [])))
watch(expanded, (v) => writePref('expanded-folders', [...v]), { deep: true })

// Expand ancestors of the active folder.
watch(
  [activeFolderId, () => library.value && folders.list(library.value.id)],
  () => {
    if (!library.value || activeFolderId.value === null) return
    const path = folders.pathOf(library.value.id, activeFolderId.value)
    const next = new Set(expanded.value)
    path.slice(0, -1).forEach((f) => next.add(f.id))
    if (next.size !== expanded.value.size) expanded.value = next
  },
  { immediate: true },
)

function toggle(id: number) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

// --- Dialog plumbing -----------------------------------------------------------------------

const prompt = ref({
  open: false,
  title: '',
  label: '',
  initial: '',
  confirm: '',
  action: async (_v: string): Promise<unknown> => undefined,
})
const confirm = ref({
  open: false,
  title: '',
  message: '',
  confirm: '',
  action: async (): Promise<unknown> => undefined,
})

function newLibrary() {
  prompt.value = {
    open: true,
    title: 'New library',
    label: 'Name',
    initial: '',
    confirm: 'Create library',
    action: async (name) => {
      const lib = await libraries.create(name)
      router.push({ name: 'library', params: { slug: lib.slug } })
    },
  }
}

function renameLibrary(id: number, name: string) {
  prompt.value = {
    open: true,
    title: 'Rename library',
    label: 'Name',
    initial: name,
    confirm: 'Rename',
    action: async (value) => {
      const lib = await libraries.rename(id, value)
      if (libraries.activeSlug !== lib.slug && library.value?.id === id) {
        router.replace({ ...route, params: { ...route.params, slug: lib.slug } } as never)
      }
    },
  }
}

function deleteLibrary(id: number, name: string, count: number) {
  confirm.value = {
    open: true,
    title: `Delete ${name}?`,
    message: `This removes the library, its folders and ${count} book entries. Files still used by another library are kept; others are deleted from disk.`,
    confirm: 'Delete library',
    action: async () => {
      await libraries.remove(id)
      if (library.value?.id === id || !library.value) {
        const first = libraries.items[0]
        router.push(first ? { name: 'library', params: { slug: first.slug } } : { name: 'home' })
      }
    },
  }
}

function newFolder(parentId: number | null) {
  const lib = library.value
  if (!lib) return
  prompt.value = {
    open: true,
    title: parentId === null ? 'New folder' : 'New subfolder',
    label: 'Name',
    initial: '',
    confirm: 'Create folder',
    action: async (name) => {
      const f = await folders.create(lib.id, name, parentId)
      if (parentId !== null) expanded.value = new Set([...expanded.value, parentId])
      router.push({ name: 'folder', params: { slug: lib.slug, folderId: f.id } })
    },
  }
}

function renameFolder(node: FolderNode) {
  const lib = library.value
  if (!lib) return
  prompt.value = {
    open: true,
    title: 'Rename folder',
    label: 'Name',
    initial: node.folder.name,
    confirm: 'Rename',
    action: (name) => folders.rename(lib.id, node.folder.id, name),
  }
}

function deleteFolder(node: FolderNode) {
  const lib = library.value
  if (!lib) return
  confirm.value = {
    open: true,
    title: `Delete ${node.folder.name}?`,
    message:
      'The folder and its subfolders are removed. Books inside are not deleted; they move up to the parent folder.',
    confirm: 'Delete folder',
    action: async () => {
      await folders.remove(lib.id, node.folder.id)
      if (activeFolderId.value !== null && !folders.get(lib.id, activeFolderId.value)) {
        router.push({ name: 'library', params: { slug: lib.slug } })
      }
    },
  }
}

const isJobs = computed(() => route.name === 'jobs')
// Global pages (Discover, Kindle, Jobs, Settings) keep the last library in the sidebar but don't mark it current.
const inLibrary = computed(() => !['jobs', 'settings', 'kindle', 'discover'].includes(String(route.name)))
const isDiscover = computed(() => route.name === 'discover')
const isKindle = computed(() => route.name === 'kindle')
const isSettings = computed(() => route.name === 'settings')
const jobsLabel = computed(() =>
  jobs.active ? `Jobs, ${jobs.active} ${jobs.active === 1 ? 'job' : 'jobs'} queued or running` : 'Jobs',
)
const isLibraryRoot = computed(() => route.name === 'library')
const isFavorites = computed(() => route.name === 'favorites')
const isTrash = computed(() => route.name === 'trash')
</script>

<template>
  <nav aria-label="Main" class="sidebar flex flex-col gap-0.5 bg-ground-sunk px-5 pb-5 pt-6">
    <RouterLink
      :to="library ? { name: 'library', params: { slug: library.slug } } : { name: 'home' }"
      class="font-display mb-6 self-start text-[22px] leading-none text-accent"
    >
      Alexandria
    </RouterLink>
    <p v-if="!offline.online" class="offline-badge -mt-4 mb-5 flex items-center gap-1.5 text-[12px] text-ink-muted" role="status">
      <span class="offline-dot" aria-hidden="true" />
      Offline · saved books only
    </p>

    <template v-if="library">
      <div class="nav-row">
        <span class="nav-dot" :class="{ 'is-active': isLibraryRoot }" />
        <RouterLink
          :to="{ name: 'library', params: { slug: library.slug } }"
          class="nav-link flex-1"
          :class="{ 'is-active': isLibraryRoot }"
        >
          All books
        </RouterLink>
        <span class="row-count !opacity-100">{{ library.book_count || '' }}</span>
      </div>
      <div class="nav-row">
        <span class="nav-dot" :class="{ 'is-active': isFavorites }" />
        <RouterLink
          :to="{ name: 'favorites', params: { slug: library.slug } }"
          class="nav-link flex-1"
          :class="{ 'is-active': isFavorites }"
        >
          Favorites
        </RouterLink>
      </div>
      <div class="nav-row">
        <span class="nav-dot" :class="{ 'is-active': isTrash }" />
        <RouterLink
          :to="{ name: 'trash', params: { slug: library.slug } }"
          class="nav-link flex-1"
          :class="{ 'is-active': isTrash }"
        >
          Trash
        </RouterLink>
        <span class="row-count !opacity-100">{{ library.trash_count || '' }}</span>
      </div>
    </template>
    <div class="nav-row">
      <span class="nav-dot" :class="{ 'is-active': isDiscover }" />
      <RouterLink
        :to="{ name: 'discover', query: activeFolderId !== null ? { folder: activeFolderId } : {} }"
        class="nav-link flex-1"
        :class="{ 'is-active': isDiscover }"
      >
        Discover
      </RouterLink>
    </div>
    <div class="nav-row">
      <span class="nav-dot" :class="{ 'is-active': isKindle }" />
      <RouterLink :to="{ name: 'kindle' }" class="nav-link flex-1" :class="{ 'is-active': isKindle }">
        Kindle
      </RouterLink>
    </div>
    <div class="nav-row">
      <span class="nav-dot" :class="{ 'is-active': isJobs }" />
      <RouterLink
        :to="{ name: 'jobs' }"
        class="nav-link flex flex-1 items-baseline gap-1.5"
        :class="{ 'is-active': isJobs }"
        :aria-label="jobsLabel"
      >
        Jobs
        <Transition name="count">
          <span v-if="jobs.active" class="jobs-count" aria-hidden="true">· {{ jobs.active }}</span>
        </Transition>
      </RouterLink>
    </div>

    <div class="group mt-7 mb-1 flex items-center">
      <span class="label-caps flex-1">Libraries</span>
      <HintTip text="New library" side="right">
        <button type="button" class="add-btn" aria-label="New library" @click="newLibrary">
          <AppIcon name="plus" :size="14" />
        </button>
      </HintTip>
    </div>
    <div v-for="lib in libraries.items" :key="lib.id" class="nav-row group">
      <span class="nav-dot" :class="{ 'is-active': inLibrary && library?.id === lib.id }" />
      <RouterLink
        :to="{ name: 'library', params: { slug: lib.slug } }"
        class="nav-link min-w-0 flex-1 truncate"
        :class="{ 'is-active': inLibrary && library?.id === lib.id }"
      >
        {{ lib.name }}
      </RouterLink>
      <RowMenu
        :label="`Actions for ${lib.name}`"
        :actions="[
          { label: 'Rename', run: () => renameLibrary(lib.id, lib.name) },
          { label: 'Delete', danger: true, run: () => deleteLibrary(lib.id, lib.name, lib.book_count) },
        ]"
      />
    </div>

    <template v-if="library">
      <div class="group mt-7 mb-1 flex items-center">
        <span class="label-caps flex-1">Folders</span>
        <HintTip text="New folder" side="right">
          <button type="button" class="add-btn" aria-label="New folder" @click="newFolder(null)">
            <AppIcon name="plus" :size="14" />
          </button>
        </HintTip>
      </div>
      <p v-if="!tree.length" class="py-1 text-[13px] text-ink-muted">No folders yet</p>
      <FolderTree
        :nodes="tree"
        :slug="library.slug"
        :active-id="activeFolderId"
        :expanded="expanded"
        @toggle="toggle"
        @create="newFolder"
        @rename="renameFolder"
        @remove="deleteFolder"
      />
    </template>

    <div class="min-h-6 flex-1" />
    <div class="nav-row">
      <span class="nav-dot" :class="{ 'is-active': isSettings }" />
      <RouterLink :to="{ name: 'settings' }" class="nav-link flex-1" :class="{ 'is-active': isSettings }">
        Settings
      </RouterLink>
    </div>
    <div v-if="auth.enabled && auth.authenticated" class="nav-row">
      <span class="nav-dot" />
      <button type="button" class="nav-link flex-1 text-left" @click="signOut">
        Sign out
      </button>
    </div>

    <PromptDialog
      v-model:open="prompt.open"
      :title="prompt.title"
      :label="prompt.label"
      :initial="prompt.initial"
      :confirm-label="prompt.confirm"
      :action="prompt.action"
    />
    <ConfirmDialog
      v-model:open="confirm.open"
      :title="confirm.title"
      :message="confirm.message"
      :confirm-label="confirm.confirm"
      :action="confirm.action"
      danger
    />
  </nav>
</template>

<style scoped>
.sidebar {
  position: sticky;
  top: 0;
  height: 100vh;
  height: 100dvh;
  overflow-y: auto;
  overscroll-behavior: contain;
  width: calc(var(--sidebar-w) + var(--safe-left));
  padding-top: calc(1.5rem + var(--safe-top));
  padding-bottom: calc(1.25rem + var(--safe-bottom));
  padding-left: calc(1.25rem + var(--safe-left));
  view-transition-name: sidebar;
}
/* Below md (phones, or a zoomed-in desktop) the sidebar becomes a slide-in drawer. */
@media (max-width: 767px) {
  .sidebar {
    position: fixed;
    left: 0;
    z-index: 50;
    width: calc(min(280px, 84vw) + var(--safe-left));
    transform: translateX(-100%);
    transition: transform 160ms var(--ease-calm);
    box-shadow: 0 0 40px -12px rgb(31 27 22 / 0.4);
    view-transition-name: none;
  }
  .sidebar.is-open {
    transform: none;
    transition-duration: 240ms;
  }
}
.jobs-count {
  font-size: 12px;
  color: var(--color-accent);
  font-variant-numeric: tabular-nums;
}
.count-enter-active {
  transition: opacity 160ms var(--ease-calm);
}
.count-leave-active {
  transition: opacity 120ms var(--ease-calm);
}
.count-enter-from,
.count-leave-to {
  opacity: 0;
}
.add-btn {
  display: flex;
  width: 22px;
  height: 22px;
  align-items: center;
  justify-content: center;
  border-radius: 2px;
  color: var(--color-ink-muted);
  opacity: 0;
  transition:
    opacity var(--duration-hover) var(--ease-calm),
    background-color var(--duration-hover) var(--ease-calm);
}
.group:hover .add-btn,
.add-btn:focus-visible {
  opacity: 1;
}
/* Touch screens have no hover to reveal them. */
@media (hover: none) {
  .add-btn {
    opacity: 1;
  }
}
.add-btn:hover {
  background: color-mix(in srgb, var(--color-line) 60%, transparent);
  color: var(--color-ink);
}
:deep(.nav-row) {
  display: flex;
  min-height: 32px;
  align-items: center;
  gap: 10px;
  font-size: 14px;
}
:deep(.nav-dot) {
  width: 5px;
  height: 5px;
  flex-shrink: 0;
  border-radius: 50%;
  background: var(--color-accent);
  opacity: 0;
  transition: opacity var(--duration-hover) var(--ease-calm);
}
:deep(.nav-dot.is-active) {
  opacity: 1;
}
:deep(.nav-link) {
  color: var(--color-ink-muted);
  padding: 5px 0;
  transition: color var(--duration-hover) var(--ease-calm);
}
:deep(.nav-link:hover),
:deep(.nav-link.is-active) {
  color: var(--color-ink);
}
:deep(.row-count) {
  font-size: 12px;
  color: var(--color-ink-faint);
  font-variant-numeric: tabular-nums;
}
:deep(.row-menu) {
  opacity: 0;
  transition: opacity var(--duration-hover) var(--ease-calm);
}
:deep(.nav-row:hover .row-menu),
:deep(.row-menu:focus-visible) {
  opacity: 1;
}
:deep(.nav-row:hover .row-count) {
  display: none;
}
.offline-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  border: 1px solid currentColor;
}
</style>
