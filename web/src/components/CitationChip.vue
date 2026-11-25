<script setup lang="ts">
import { ref } from 'vue'
import type { Citation } from '@/api/types'
import CitationSheet from './CitationSheet.vue'

const props = defineProps<{ citation: Citation }>()
const open = ref(false)
const sealChar = props.citation.fact_key.includes('ticket') ? '票'
  : props.citation.fact_key.includes('hours') || props.citation.fact_key.includes('sunrise') || props.citation.fact_key.includes('sunset') ? '时'
    : props.citation.fact_key.includes('transfer') || props.citation.fact_key.includes('bus') || props.citation.fact_key.includes('shuttle') || props.citation.fact_key.includes('taxi') ? '驳'
      : '据'
</script>

<template>
  <button class="cite" :title="citation.source_title" @click="open = true">
    <span class="cite__seal">{{ sealChar }}</span>
    <span class="cite__label">{{ citation.source_title.length > 12 ? citation.source_title.slice(0, 12) + '…' : citation.source_title }}</span>
  </button>
  <CitationSheet v-model:show="open" :citation="citation" />
</template>

<style scoped>
.cite {
  display: inline-flex; align-items: center; gap: 5px;
  border: 1px solid var(--cinnabar-soft);
  background: linear-gradient(160deg, #fffdf7, var(--cinnabar-soft));
  border-radius: 8px;
  padding: 3px 8px 3px 4px;
  cursor: pointer;
  transition: transform var(--dur-fast) var(--ease-out), box-shadow var(--dur-fast);
  max-width: 100%;
}
.cite:hover { transform: translateY(-1px); box-shadow: var(--shadow-seal); }
.cite__seal {
  display: grid; place-items: center;
  width: 18px; height: 18px;
  background: linear-gradient(160deg, var(--cinnabar), var(--cinnabar-deep));
  color: #fdf3ec;
  font-family: var(--font-display);
  font-weight: 900; font-size: 10.5px;
  border-radius: 4px;
  transform: rotate(-3deg);
  flex: none;
}
.cite__label { font-size: 11px; color: var(--cinnabar-deep); font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
</style>