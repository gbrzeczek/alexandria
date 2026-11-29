<script setup lang="ts">
import { RouterLink } from 'vue-router'
import type { FolderNode } from '@/stores/folders'
import AppIcon from './AppIcon.vue'
import RowMenu from './RowMenu.vue'

defineProps<{
  nodes: FolderNode[]
  slug: string
  activeId: number | null
  expanded: ReadonlySet<number>
}>()
const emit = defineEmits<{
  toggle: [id: number]
  create: [parentId: number]
  rename: [node: FolderNode]
  remove: [node: FolderNode]
}>()
</script>

<template>
  <ul class="flex flex-col">
    <li v-for="node in nodes" :key="node.folder.id">
      <div class="nav-row group" :style="{ paddingLeft: `${node.depth * 14}px` }">
        <button
          v-if="node.children.length"
          type="button"
          class="tree-toggle -ml-1 flex h-6 w-5 items-center justify-center text-ink-faint hover:text-ink"
          :class="{ 'is-open': expanded.has(node.folder.id) }"
          :aria-label="expanded.has(node.folder.id) ? 'Collapse' : 'Expand'"
          :aria-expanded="expanded.has(node.folder.id)"
          @click="emit('toggle', node.folder.id)"
        >
          <AppIcon name="chevron" :size="12" />
        </button>
        <span v-else class="nav-dot" :class="{ 'is-active': activeId === node.folder.id }" />
        <RouterLink
          :to="{ name: 'folder', params: { slug, folderId: node.folder.id } }"
          class="nav-link min-w-0 flex-1 truncate"
          :class="{ 'is-active': activeId === node.folder.id }"
        >
          {{ node.folder.name }}
        </RouterLink>
        <span class="row-count">{{ node.folder.book_count || '' }}</span>
        <RowMenu
          :label="`Actions for ${node.folder.name}`"
          :actions="[
            { label: 'New subfolder', run: () => emit('create', node.folder.id) },
            { label: 'Rename', run: () => emit('rename', node) },
            { label: 'Delete', danger: true, run: () => emit('remove', node) },
          ]"
        />
      </div>
      <FolderTree
        v-if="node.children.length && expanded.has(node.folder.id)"
        :nodes="node.children"
        :slug="slug"
        :active-id="activeId"
        :expanded="expanded"
        @toggle="emit('toggle', $event)"
        @create="emit('create', $event)"
        @rename="emit('rename', $event)"
        @remove="emit('remove', $event)"
      />
    </li>
  </ul>
</template>

<style scoped>
.tree-toggle :deep(svg) {
  transition: transform 160ms var(--ease-calm);
}
.tree-toggle.is-open :deep(svg) {
  transform: rotate(90deg);
}
</style>
