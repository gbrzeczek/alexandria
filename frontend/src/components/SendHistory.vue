<script setup lang="ts">
// Delivery history table: the Kindle page (with a Book column) and the book page.
import { RouterLink } from 'vue-router'
import type { SendLog } from '@/api'
import { formatBytes, formatTime } from '@/lib/format'
import { shortDate } from '@/lib/send'

defineProps<{ logs: SendLog[]; showBook?: boolean; retrying?: ReadonlySet<number> }>()
defineEmits<{ retry: [log: SendLog] }>()
</script>

<template>
  <div class="overflow-x-auto">
    <table class="w-full min-w-[520px] border-collapse text-[14px]">
      <thead>
        <tr class="text-left text-[12px] text-ink-muted">
          <th v-if="showBook" class="th">Book</th>
          <th class="th">Kindle</th>
          <th class="th">Size</th>
          <th class="th">Sent</th>
          <th class="th text-right">Status</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="log in logs" :key="log.id">
          <td v-if="showBook" class="td font-display text-[15px]">
            <RouterLink :to="{ name: 'book', params: { id: log.book_id } }" class="hover:text-accent">
              {{ log.book_title }}
            </RouterLink>
          </td>
          <td class="td">
            <span v-if="log.target_name">{{ log.target_name }}</span>
            <span v-else class="text-ink-muted">{{ log.recipient ?? 'Removed Kindle' }}</span>
            <div v-if="log.status !== 'sent' && log.error_message" class="mt-0.5 max-w-[46ch] text-[12px] leading-snug text-danger">
              {{ log.error_message }}
            </div>
          </td>
          <td class="td tabular-nums text-ink-muted">
            {{ log.file_size_bytes != null ? formatBytes(log.file_size_bytes) : '—' }}
            <span v-if="log.compressed" class="text-[12px]">(shrunk)</span>
          </td>
          <td class="td tabular-nums text-ink-muted">{{ shortDate(log.sent_at) }}, {{ formatTime(log.sent_at) }}</td>
          <td class="td text-right">
            <span v-if="log.status === 'sent'" class="text-success">Sent</span>
            <span v-else class="inline-flex items-center justify-end">
              <span class="text-danger">Failed</span>
              <template v-if="log.kindle_target_id !== null">
                <span class="mx-1.5 text-ink-muted" aria-hidden="true">·</span>
                <button
                  type="button"
                  class="link text-[15px]"
                  :disabled="retrying?.has(log.id)"
                  @click="$emit('retry', log)"
                >
                  Retry
                </button>
              </template>
            </span>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.th {
  padding: 10px 12px 10px 0;
  border-bottom: 0.5px solid var(--color-line);
  font-weight: 400;
}
.td {
  padding: 11px 12px 11px 0;
  border-bottom: 0.5px solid var(--color-line);
  vertical-align: middle;
}
.th:last-child,
.td:last-child {
  padding-right: 0;
}
</style>
