<script setup lang="ts">
import { computed } from 'vue'
import type { SseEvent } from '@/api/types'

const props = defineProps<{ state: string; streaming: boolean }>()
const STEPS = ['EXTRACT', 'RETRIEVE', 'SOLVE', 'VALIDATE', 'EXPLAIN']
const idx = computed(() => {
  const i = STEPS.indexOf(props.state)
  return i < 0 ? (props.streaming ? 0 : -1) : i
})
</script>

<template>
  <div v-if="streaming || idx >= 0" class="prog">
    <div class="prog__river">
      <div class="prog__flow" :style="{ width: `${((idx + 1) / STEPS.length) * 100}%` }" />
    </div>
    <div class="prog__steps">
      <div v-for="(s, i) in STEPS" :key="s" class="prog__step" :class="{ 'prog__step--done': i < idx, 'prog__step--on': i === idx }">
        <span class="prog__dot" />
        <span class="prog__label">{{ $t(`chat.states.${s}`) }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.prog { padding: 10px 14px; background: var(--surface); border: 1px solid var(--line-soft); border-radius: var(--r-md); }
.prog__river { height: 5px; border-radius: 4px; background: var(--paper-2); overflow: hidden; }
.prog__flow {
  height: 100%;
  background: repeating-linear-gradient(90deg, var(--jade-500) 0 14px, var(--jade-300) 14px 28px);
  background-size: 28px 100%;
  animation: river-flow 0.9s linear infinite;
  border-radius: 4px;
  transition: width 0.4s var(--ease-out);
}
.prog__steps { display: flex; justify-content: space-between; margin-top: 8px; gap: 2px; }
.prog__step { display: flex; flex-direction: column; align-items: center; gap: 3px; flex: 1; min-width: 0; }
.prog__dot { width: 7px; height: 7px; border-radius: 50%; background: var(--line); transition: background 0.3s; }
.prog__step--done .prog__dot { background: var(--jade-500); }
.prog__step--on .prog__dot { background: var(--cinnabar); animation: pulse-dot 1s infinite; }
.prog__label { font-size: 10.5px; color: var(--text-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }
.prog__step--on .prog__label { color: var(--ink-800); font-weight: 700; }
.prog__step--done .prog__label { color: var(--jade-700); }
</style>