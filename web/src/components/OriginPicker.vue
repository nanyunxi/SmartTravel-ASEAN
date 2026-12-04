<script setup lang="ts">
import { api } from '@/api/client'
import Icon from './Icon.vue'

defineProps<{ active: boolean }>()
const emit = defineEmits<{ pick: [poiId: number, name: string] }>()
const candidates = api.originCandidates()
</script>

<template>
  <div class="origin card" :class="{ 'origin--done': !active }">
    <div class="origin__head">
      <Icon name="flag" :size="15" />
      <b>{{ $t('chat.originTitle') }}</b>
    </div>
    <p class="origin__desc">{{ $t('chat.originDesc') }}</p>
    <div class="origin__grid">
      <button
        v-for="p in candidates" :key="p!.id"
        class="origin__opt"
        :disabled="!active"
        @click="emit('pick', p!.id, p!.name_zh)"
      >
        <Icon :name="p!.category === 'transport' ? 'bus' : p!.category === 'hotel' ? 'home' : 'flag'" :size="16" />
        <span class="origin__name" lang="zh-CN">{{ p!.name_zh }}</span>
        <span class="origin__sub">{{ p!.name_en }}</span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.origin { padding: 12px 14px; border-color: var(--river-blue); }
.origin--done { opacity: 0.9; }
.origin__head { display: flex; align-items: center; gap: 7px; font-size: 14px; color: var(--ink-800); margin-bottom: 4px; }
.origin__desc { font-size: 12px; color: var(--text-3); margin-bottom: 10px; }
.origin__grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.origin__opt {
  display: flex; flex-direction: column; align-items: flex-start; gap: 2px;
  border: 1.5px solid var(--line-strong);
  background: var(--surface);
  border-radius: 12px;
  padding: 10px 12px; min-height: 44px;
  cursor: pointer; text-align: left;
  color: var(--river-blue-deep);
  transition: all var(--dur-fast) var(--ease-out);
}
.origin__opt:hover:not(:disabled) { border-color: var(--river-blue); background: var(--blue-soft); transform: translateY(-1px); }
.origin__opt:disabled { cursor: default; opacity: 0.7; }
.origin__name { font-size: 13.5px; font-weight: 800; color: var(--ink-900); }
.origin__sub { font-size: 11.5px; color: var(--text-3); }
</style>