<script setup lang="ts">
import { ref, computed } from 'vue'
import type { DayPlan } from '@/api/types'
import Icon from './Icon.vue'
import StopCard from './StopCard.vue'

const props = withDefaults(defineProps<{ day: DayPlan; editable?: boolean; defaultOpen?: boolean }>(), { editable: false, defaultOpen: true })
const emit = defineEmits<{
  lock: [poiId: number]
  remove: [poiId: number]
  feedback: [poiId: number]
  add: []
}>()
const open = ref(props.defaultOpen)
const costNote = computed(() => {
  const m = props.day.cost_note?.match(/¥(\d+) \+ .*?¥(\d+)/)
  return m ? { ticket: m[1], transit: m[2] } : null
})
</script>

<template>
  <section class="day card">
    <button class="day__head" @click="open = !open">
      <div class="day__badge">
        <span class="day__n">{{ $t('itinerary.day', { n: day.day_index }) }}</span>
        <span class="day__date num">{{ day.date }}</span>
      </div>
      <div class="day__stats">
        <span><Icon name="flag" :size="12" /> {{ $t('itinerary.stops', { n: day.stops.length }) }}</span>
        <span><Icon name="walk" :size="12" /> {{ $t('itinerary.walk', { n: day.walk_minutes }) }}</span>
        <span class="day__cost"><Icon name="ticket" :size="12" /> <b class="num">¥{{ day.cost_cny }}</b></span>
      </div>
      <Icon name="chevron" :size="16" class="day__chev" :class="{ 'day__chev--open': open }" />
    </button>
    <div v-if="costNote" class="day__costnote">{{ $t('itinerary.costNote') }}：{{ $t('itinerary.costFormula', costNote) }}</div>
    <div v-show="open" class="day__body">
      <div class="day__span num">{{ day.start_time }} — {{ day.end_time }}</div>
      <StopCard
        v-for="s in day.stops" :key="s.poi_id"
        :stop="s" :editable="editable"
        @lock="emit('lock', s.poi_id)"
        @remove="emit('remove', s.poi_id)"
        @feedback="emit('feedback', s.poi_id)"
      />
      <button v-if="editable" class="day__add" @click="emit('add')">
        <Icon name="plus" :size="14" /> {{ $t('itinerary.addPoi') }}
      </button>
    </div>
  </section>
</template>

<style scoped>
.day { overflow: hidden; }
.day__head {
  display: flex; align-items: center; gap: 10px; width: 100%;
  padding: 12px 14px;
  background: linear-gradient(150deg, var(--ink-800), var(--ink-900));
  border: none; cursor: pointer; text-align: left;
  color: var(--text-inverse);
}
.day__badge { display: flex; flex-direction: column; }
.day__n { font-family: var(--font-display); font-weight: 900; font-size: 16px; }
.day__date { font-size: 11px; opacity: 0.7; }
.day__stats { flex: 1; display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: 11.5px; opacity: 0.92; justify-content: flex-end; }
.day__stats span { display: inline-flex; align-items: center; gap: 4px; }
.day__cost { color: #f2d9a0; }
.day__chev { transition: transform var(--dur-med) var(--ease-out); opacity: 0.7; }
.day__chev--open { transform: rotate(90deg); }
.day__costnote { font-size: 11px; color: var(--text-3); padding: 6px 14px 0; }
.day__body { padding: 12px 14px 14px; display: flex; flex-direction: column; gap: 4px; }
.day__span { font-size: 11.5px; color: var(--text-3); margin-bottom: 6px; letter-spacing: 0.05em; }
.day__add {
  margin-top: 10px;
  display: flex; align-items: center; justify-content: center; gap: 6px;
  border: 1.5px dashed var(--jade-300);
  background: var(--jade-050);
  color: var(--jade-700);
  border-radius: 12px; padding: 10px;
  font-size: 13px; font-weight: 700; cursor: pointer;
  transition: all var(--dur-fast);
}
.day__add:hover { background: var(--jade-100); border-color: var(--jade-500); }
</style>