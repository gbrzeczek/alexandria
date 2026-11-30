import { defineStore } from 'pinia'
import { ref } from 'vue'
import { foldersApi, isOfflineError, type Folder } from '@/api'
import { offlineDb } from '@/lib/offlineDb'

/** The last folders the server gave per library, for the app offline (SPEC §3.9). */
const snapshot = (libraryId: number) => `folders:${libraryId}`

export interface FolderNode {
  folder: Folder
  depth: number
  children: FolderNode[]
}

export function buildTree(folders: Folder[]): FolderNode[] {
  const nodes = new Map<number, FolderNode>()
  for (const f of folders) nodes.set(f.id, { folder: f, depth: 0, children: [] })
  const roots: FolderNode[] = []
  for (const node of nodes.values()) {
    const parent = node.folder.parent_id === null ? null : nodes.get(node.folder.parent_id)
    if (parent) parent.children.push(node)
    else roots.push(node)
  }
  const collator = new Intl.Collator('pl', { sensitivity: 'base' })
  const walk = (list: FolderNode[], depth: number) => {
    list.sort((a, b) => collator.compare(a.folder.name, b.folder.name))
    for (const n of list) {
      n.depth = depth
      walk(n.children, depth + 1)
    }
  }
  walk(roots, 0)
  return roots
}

/** Depth-first list of folders with their depth, for pickers. */
export function flattenTree(nodes: FolderNode[]): FolderNode[] {
  return nodes.flatMap((n) => [n, ...flattenTree(n.children)])
}

export const useFoldersStore = defineStore('folders', () => {
  const byLibrary = ref<Record<number, Folder[]>>({})

  async function load(libraryId: number) {
    let folders: Folder[]
    try {
      folders = await foldersApi.list(libraryId)
      offlineDb.putSnapshot(snapshot(libraryId), folders).catch(() => {})
    } catch (e) {
      const saved = isOfflineError(e) ? await offlineDb.getSnapshot<Folder[]>(snapshot(libraryId)).catch(() => undefined) : undefined
      if (!saved) throw e
      folders = saved
    }
    byLibrary.value = { ...byLibrary.value, [libraryId]: folders }
    return folders
  }

  function list(libraryId: number): Folder[] {
    return byLibrary.value[libraryId] ?? []
  }

  function get(libraryId: number, id: number | null) {
    if (id === null) return null
    return list(libraryId).find((f) => f.id === id) ?? null
  }

  function pathOf(libraryId: number, id: number | null): Folder[] {
    const out: Folder[] = []
    let current = get(libraryId, id)
    while (current) {
      out.unshift(current)
      current = get(libraryId, current.parent_id)
    }
    return out
  }

  async function create(libraryId: number, name: string, parentId: number | null) {
    const folder = await foldersApi.create(libraryId, name, parentId)
    byLibrary.value = { ...byLibrary.value, [libraryId]: [...list(libraryId), folder] }
    return folder
  }

  async function rename(libraryId: number, id: number, name: string) {
    await foldersApi.update(id, { name })
    await load(libraryId)
  }

  async function remove(libraryId: number, id: number) {
    await foldersApi.remove(id)
    await load(libraryId)
  }

  return { byLibrary, load, list, get, pathOf, create, rename, remove }
})
