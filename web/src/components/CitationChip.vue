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
  position: relative;
  display: inline-flex; align-items: center; gap: 5px;
  border: 1px solid var(--line-strong);
  background: var(--surface);
  border-radius: 8px;
  padding: 5px 9px 5px 5px;
  cursor: pointer;
  transition: background var(--dur-fast), border-color var(--dur-fast);
  max-width: 100%;
}
/* 视觉 30px，命中区补足 44px，行距已留 12px 不重叠 */
.cite::after { content: ''; position: absolute; left: 0; right: 0; top: -7px; bottom: -7px; }
.cite:hover { border-color: var(--jade-400); background: var(--jade-050); }
.cite__seal {
  display: grid; place-items: center;
  width: 20px; height: 20px;
  background: var(--gold-bright);
  color: var(--ink-950);
  font-family: var(--font-display);
  font-weight: 900; font-size: 11px;
  border-radius: 4px;
  transform: rotate(-3deg);
  flex: none;
}
.cite__label { font-size: 12px; color: var(--text-2); font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
</style>