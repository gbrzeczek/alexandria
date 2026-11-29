<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { plural } from '@/lib/format'
import { useBooksStore } from '@/stores/books'
import { buildTree, flattenTree, useFoldersStore } from '@/stores/folders'
import { useLibrariesStore } from '@/stores/libraries'
import BaseDialog from './BaseDialog.vue'

export type MoveCopyMode = 'move' | 'copy'

const props = defineProps<{ libraryId: number; bookIds: number[]; initialMode: MoveCopyMode }>()
const emit = defineEmits<{ done: [message: string] }>()
const open = defineModel<boolean>('open', { required: true })

const libraries = useLibrariesStore()
const folders = useFoldersStore()
const books = useBooksStore()

const mode = ref<MoveCopyMode>('move')
const targetLibraryId = ref<number | null>(null)
const targetFolderId = ref<number | null>(null)
const busy = ref(false)
const error = ref<string | null>(null)
const newFolderName = ref('')
const addingFolder = ref(false)

const otherLibraries = computed(() => libraries.items.filter((l) => l.id !== props.libraryId))
const folderLibraryId = computed(() =>
  mode.value === 'move' ? props.libraryId : targetLibraryId.value,
)
const folderRows = computed(() =>
  folderLibraryId.value === null ? [] : flattenTree(buildTree(folders.list(folderLibraryId.value))),
)

watch(open, (isOpen) => {
  if (!isOpen) return
  mode.value = props.initialMode
  error.value = null
  addingFolder.value = false
  targetFolderId.value = null
  targetLibraryId.value = otherLibraries.value[0]?.id ?? null
})

watch(folderLibraryId, (id) => {
  targetFolderId.value = null
  if (id !== null && !folders.byLibrary[id]) folders.load(id).catch(() => {})
})

const destinationName = computed(() => {
  if (mode.value === 'move') {
    return targetFolderId.value === null
      ? (libraries.byId(props.libraryId)?.name ?? 'library')
      : (folders.get(props.libraryId, targetFolderId.value)?.name ?? 'folder')
  }
  return libraries.byId(targetLibraryId.value ?? -1)?.name ?? 'library'
})

async function createFolder() {
  const name = newFolderName.value.trim()
  if (!name || folderLibraryId.value === null) return
  try {
    const f = await folders.create(folderLibraryId.value, name, targetFolderId.value)
    targetFolderId.value = f.id
    newFolderName.value = ''
    addingFolder.value = false
  } catch (e) {
    error.value = (e as Error).message
  }
}

async function submit() {
  busy.value = true
  error.value = null
  try {
    if (mode.value === 'move') {
      await books.bulk(props.libraryId, {
        book_ids: props.bookIds,
        action: 'move',
        folder_id: targetFolderId.value,
      })
      emit('done', `Moved ${plural(props.bookIds.length, 'book', 'books')} to ${destinationName.value}`)
    } else {
      if (targetLibraryId.value === null) return
      const res = await books.bulk(props.libraryId, {
        book_ids: props.bookIds,
        action: 'copy',
        target_library_id: targetLibraryId.value,
        target_folder_id: targetFolderId.value,
      })
      const skipped = res.skipped.length ? `, ${res.skipped.length} already there` : ''
      emit('done', `Copied ${plural(res.created.length, 'book', 'books')} to ${destinationName.value}${skipped}`)
    }
    open.value = false
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <BaseDialog v-model:open="open" :title="plural(bookIds.length, 'book', 'books')" :width="440">
    <div
      class="grid grid-cols-2 overflow-hidden rounded-[2px] border-[0.5px] border-line-strong"
      role="group"
      aria-label="Action"
    >
      <button
        v-for="m in (['move', 'copy'] as const)"
        :key="m"
        type="button"
        class="min-h-10 text-[13px] transition-colors duration-[120ms]"
        :class="mode === m ? 'bg-ink text-ground' : 'text-ink-muted hover:text-ink'"
        :aria-pressed="mode === m"
        :disabled="m === 'copy' && !otherLibraries.length"
        @click="mode = m"
      >
        {{ m === 'move' ? 'Move to folder' : 'Copy to library' }}
      </button>
    </div>

    <fieldset v-if="mode === 'copy'" class="flex flex-col">
      <legend class="label-caps mb-1.5">Library</legend>
      <label
        v-for="lib in otherLibraries"
        :key="lib.id"
        class="flex min-h-11 cursor-pointer items-center gap-3 border-b-[0.5px] border-line"
      >
        <input v-model="targetLibraryId" type="radio" :value="lib.id" class="h-[18px] w-[18px] accent-accent" />
        <span class="font-display text-[16px]">{{ lib.name }}</span>
      </label>
    </fieldset>

    <fieldset class="-mx-1 flex min-h-0 flex-col overflow-y-auto px-1">
      <legend class="label-caps mb-1.5">
        {{ mode === 'move' ? libraries.byId(libraryId)?.name : 'Folder' }}
      </legend>
      <label class="flex min-h-11 cursor-pointer items-center gap-3 border-b-[0.5px] border-line">
        <input v-model="targetFolderId" type="radio" :value="null" class="h-[18px] w-[18px] accent-accent" />
        <span class="font-display text-[16px] text-ink-muted">No folder</span>
      </label>
      <label
        v-for="row in folderRows"
        :key="row.folder.id"
        class="flex min-h-11 cursor-pointer items-center gap-3 border-b-[0.5px] border-line"
        :style="{ paddingLeft: `${row.depth * 26}px` }"
      >
        <input
          v-model="targetFolderId"
          type="radio"
          :value="row.folder.id"
          class="h-[18px] w-[18px] accent-accent"
        />
        <span class="font-display text-[16px]">{{ row.folder.name }}</span>
      </label>
      <form v-if="addingFolder" class="mt-2 flex items-center gap-3" @submit.prevent="createFolder">
        <input
          v-model="newFolderName"
          class="field font-display text-[16px]"
          placeholder="Folder name"
          aria-label="New folder name"
          autofocus
        />
        <button type="submit" class="link text-[14px]">Create</button>
      </form>
      <button
        v-else
        type="button"
        class="link mt-2 min-h-10 self-start text-[15px]"
        @click="addingFolder = true"
      >
        New folder
      </button>
    </fieldset>

    <p v-if="error" class="text-[13px] text-danger">{{ error }}</p>
    <template #footer>
      <button type="button" class="link px-2 text-[15px]" @click="open = false">Cancel</button>
      <button
        type="button"
        class="btn btn-primary"
        :disabled="busy || (mode === 'copy' && targetLibraryId === null)"
        @click="submit"
      >
        {{ mode === 'move' ? `Move to ${destinationName}` : `Copy to ${destinationName}` }}
      </button>
    </template>
  </BaseDialog>
</template>
