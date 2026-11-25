<script setup lang="ts">
import type { TimelineNode } from '@/api/types'
import Icon from './Icon.vue'

defineProps<{ nodes: TimelineNode[]; activeId?: number }>()
const emit = defineEmits<{ jump: [messageId: number] }>()

const ICONS: Record<TimelineNode['type'], string> = {
  plan_created: 'doc', replan: 'refresh', lock: 'lock', segment_marker: 'flag'
}
</script>

<template>
  <div class="rail">
    <div class="rail__title"><Icon name="clock" :size="14" /> {{ $t('chat.timeline') }}</div>
    <div v-if="!nodes.length" class="rail__empty">{{ $t('chat.timelineEmpty') }}</div>
    <div v-else class="rail__list">
      <button
        v-for="n in nodes" :key="n.id"
        class="rail__node"
        :class="{ 'rail__node--on': activeId === n.id }"
        @click="emit('jump', n.message_id)"
      >
        <span class="rail__dot"><Icon :name="ICONS[n.type]" :size="11" /></span>
        <span class="rail__label">{{ n.label }}</span>
        <span class="rail__time num">{{ n.created_at.slice(11, 16) }}</span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.rail { padding: 12px; }
.rail__title { display: flex; align-items: center; gap: 6px; font-size: 12.5px; font-weight: 800; color: var(--ink-800); letter-spacing: 0.05em; margin-bottom: 10px; }
.rail__empty { font-size: 12px; color: var(--text-3); }
.rail__list { display: flex; flex-direction: column; position: relative; padding-left: 4px; }
.rail__list::before { content: ''; position: absolute; left: 13px; top: 8px; bottom: 8px; width: 2px; background: linear-gradient(180deg, var(--jade-300), var(--jade-100)); border-radius: 2px; }
.rail__node {
  display: flex; align-items: center; gap: 9px;
  background: none; border: none; cursor: pointer;
  padding: 7px 6px; border-radius: 10px; text-align: left;
  position: relative;
  transition: background var(--dur-fast);
}
.rail__node:hover { background: var(--jade-050); }
.rail__node--on { background: var(--jade-100); }
.rail__dot {
  display: grid; place-items: center; width: 20px; height: 20px;
  background: var(--surface); border: 2px solid var(--jade-400);
  border-radius: 50%; color: var(--jade-700); flex: none; z-index: 1;
}
.rail__node--on .rail__dot { border-color: var(--cinnabar); color: var(--cinnabar); }
.rail__label { flex: 1; font-size: 12px; font-weight: 600; color: var(--text); min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rail__time { font-size: 10.5px; color: var(--text-3); }
</style>