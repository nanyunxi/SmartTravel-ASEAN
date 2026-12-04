<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ category: string }>()
const paths = computed<Record<string, string>>(() => ({
  自然山水: 'M3 19 9 7l3 5 3-8 6 15H3Zm3-2h12M9 7l1.5 2.5L12 7',
  历史人文: 'M3 10h18M5 10v9m5-9v9m4-9v9m5-9v9M4 10l8-6 8 6M2 21h20',
  主题乐园: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm0 0v18M3 12h18M5.6 5.6l12.8 12.8m0-12.8L5.6 18.4M8 21h8',
  红色: 'm12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9L12 3Z',
  工业: 'M9 3h6l1 3 3 1 2 5-2 5-3 1-1 3H9l-1-3-3-1-2-5 2-5 3-1 1-3Zm3 5a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z',
  乡村: 'M3 18c3-3 5 3 9 0s6 3 9 0M3 13c3-3 5 3 9 0s6 3 9 0M12 3v7m0 0-4-3m4 3 4-3'
}))
const fallback = computed(() => !Object.prototype.hasOwnProperty.call(paths.value, props.category))
</script>

<template>
  <svg class="scenic-type-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <circle v-if="fallback" cx="12" cy="12" r="2" fill="currentColor" stroke="none" />
    <path v-else :d="paths[category]" />
  </svg>
</template>

<style scoped>
.scenic-type-icon { flex: none; width: 16px; height: 16px; color: var(--text-3); }
</style>
