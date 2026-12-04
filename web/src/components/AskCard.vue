<script setup lang="ts">
import Icon from './Icon.vue'

defineProps<{ slot: string; questionKey: string; options: { label_key: string; value: unknown }[]; active: boolean }>()
const emit = defineEmits<{ answer: [slot: string, value: unknown, label: string] }>()
</script>

<template>
  <div class="ask card" :class="{ 'ask--done': !active }">
    <div class="ask__q">
      <Icon name="chat" :size="15" />
      <b>{{ $t(questionKey) }}</b>
    </div>
    <div class="ask__opts">
      <button
        v-for="o in options" :key="o.label_key"
        class="ask__opt"
        :disabled="!active"
        @click="emit('answer', slot, o.value, $t(o.label_key))"
      >{{ $t(o.label_key) }}</button>
    </div>
  </div>
</template>

<style scoped>
.ask { padding: 12px 14px; border-color: var(--amber); }
.ask--done { opacity: 0.9; }
.ask__q { display: flex; align-items: center; gap: 7px; font-size: 14px; color: var(--ink-800); margin-bottom: 10px; }
.ask__opts { display: flex; flex-wrap: wrap; gap: 8px; }
.ask__opt {
  border: 1.5px solid var(--jade-300);
  background: var(--jade-050);
  color: var(--jade-700);
  border-radius: 999px;
  padding: 8px 16px; min-height: 44px;
  font-size: 13.5px; font-weight: 700;
  cursor: pointer;
  transition: all var(--dur-fast) var(--ease-out);
}
.ask__opt:hover:not(:disabled) { background: var(--jade-100); transform: translateY(-1px); box-shadow: var(--shadow-1); }
.ask__opt:disabled { cursor: default; border-color: var(--line); background: var(--paper); color: var(--text-3); }
</style>