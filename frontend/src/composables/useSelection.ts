import { computed, ref, shallowRef, watch, type Ref } from 'vue'

/** Multi-selection over an ordered list of ids (the books currently shown in the grid). */
export function useSelection(orderedIds: Ref<number[]>) {
  const selected = shallowRef<ReadonlySet<number>>(new Set())
  const anchor = ref<number | null>(null)

  const count = computed(() => selected.value.size)
  const active = computed(() => selected.value.size > 0)
  const ids = computed(() => orderedIds.value.filter((id) => selected.value.has(id)))

  // Drop ids that are no longer shown (deleted, filtered out, moved away).
  watch(orderedIds, (list) => {
    if (!selected.value.size) return
    const visible = new Set(list)
    const next = new Set([...selected.value].filter((id) => visible.has(id)))
    if (next.size !== selected.value.size) selected.value = next
    if (anchor.value !== null && !visible.has(anchor.value)) anchor.value = null
  })

  function set(next: Iterable<number>) {
    selected.value = new Set(next)
  }

  function has(id: number) {
    return selected.value.has(id)
  }

  function toggle(id: number) {
    const next = new Set(selected.value)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    selected.value = next
    anchor.value = id
  }

  /** Shift+click: select the range between the anchor and ``id``. */
  function range(id: number, additive: boolean) {
    const list = orderedIds.value
    const from = anchor.value === null ? -1 : list.indexOf(anchor.value)
    const to = list.indexOf(id)
    if (to < 0) return
    if (from < 0) {
      toggle(id)
      return
    }
    const [a, b] = from < to ? [from, to] : [to, from]
    const next = new Set(additive ? selected.value : [])
    for (let i = a; i <= b; i++) next.add(list[i]!)
    selected.value = next
  }

  function selectAll() {
    selected.value = new Set(orderedIds.value)
  }

  function clear() {
    if (selected.value.size) selected.value = new Set()
    anchor.value = null
  }

  return { selected, anchor, count, active, ids, set, has, toggle, range, selectAll, clear }
}

export type Selection = ReturnType<typeof useSelection>
