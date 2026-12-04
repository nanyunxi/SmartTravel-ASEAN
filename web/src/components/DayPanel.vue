<script setup lang="ts">
import { ref, computed } from 'vue'
import type { DayPlan } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { formatDate } from '@/utils/format'
import Icon from './Icon.vue'
import StopCard from './StopCard.vue'

const props = withDefaults(defineProps<{ day: DayPlan; editable?: boolean; defaultOpen?: boolean }>(), { editable: false, defaultOpen: true })
const emit = defineEmits<{
  lock: [poiId: number]
  remove: [poiId: number]
  feedback: [poiId: number]
  add: []
}>()
const auth = useAuthStore()
const open = ref(props.defaultOpen)

const ticketTotal = computed(() => props.day.stops.reduce((s, x) => s + (x.ticket_known ? x.ticket_cny : 0), 0))
const dateLabel = computed(() => formatDate(props.day.date, auth.locale))
const costNote = computed(() => {
  const m = props.day.cost_note?.match(/¥(\d+) \+ .*?¥(\d+)/)
  return m ? { ticket: m[1], transit: m[2] } : null
})
const WARN_KEYS: Record<string, string> = {
  MULTI_SOURCE: 'itinerary.multiSource',
  REFERENCE_WINDOW: 'itinerary.referenceWindow',
  TICKET_UNKNOWN: 'itinerary.ticketUnknown',
  RAFT_AGE_LIMIT: 'itinerary.raftAge',
  FOOD_STREET_LEVEL: 'itinerary.foodStreet',
  FACT_EXPIRED: 'itinerary.factExpired'
}
const dayWarns = computed(() => {
  const codes = [...new Set(props.day.stops.flatMap(s => s.warnings))].filter(c => WARN_KEYS[c])
  return codes.map(c => ({ code: c, key: WARN_KEYS[c], cls: c === 'FACT_EXPIRED' || c === 'RAFT_AGE_LIMIT' ? 'tag--danger' : c === 'TICKET_UNKNOWN' ? 'tag--warn' : 'tag--info' }))
})
</script>

<template>
  <section class="day card">
    <button class="day__head" :aria-expanded="open" @click="open = !open">
      <span class="day__top">
        <span class="day__n">{{ $t('itinerary.day', { n: day.day_index }) }}</span>
        <span class="day__date num">{{ dateLabel }}</span>
        <Icon name="chevron" :size="16" class="day__chev" :class="{ 'day__chev--open': open }" />
      </span>
      <span class="day__stats">
        <span><Icon name="walk" :size="13" /> {{ $t('itinerary.walk', { n: day.walk_minutes }) }}</span>
        <span class="day__cost"><Icon name="ticket" :size="13" /> {{ $t('itinerary.ticket') }} <b class="num">¥{{ ticketTotal }}</b></span>
        <span><Icon name="flag" :size="13" /> {{ $t('itinerary.stops', { n: day.stops.length }) }}</span>
      </span>
    </button>
    <div v-if="dayWarns.length" class="day__warns">
      <span v-for="w in dayWarns" :key="w.code" class="tag" :class="w.cls">{{ $t(w.key) }}</span>
    </div>
    <div v-show="open" class="day__body">
      <div class="day__span num">{{ day.start_time }} — {{ day.end_time }}</div>
      <StopCard
        v-for="s in day.stops" :key="s.poi_id"
        :stop="s" :editable="editable"
        @lock="emit('lock', s.poi_id)"
        @remove="emit('remove', s.poi_id)"
        @feedback="emit('feedback', s.poi_id)"
      />
      <div v-if="costNote" class="day__costnote">{{ $t('itinerary.costNote') }}：{{ $t('itinerary.costFormula', costNote) }}</div>
      <button v-if="editable" class="day__add" @click="emit('add')">
        <Icon name="plus" :size="14" /> {{ $t('itinerary.addPoi') }}
      </button>
    </div>
  </section>
</template>

<style scoped>
.day { overflow: hidden; }
.day__head {
  display: flex; flex-direction: column; align-items: stretch; gap: 5px; width: 100%;
  padding: 14px 14px 12px;
  background: var(--surface);
  border: none; cursor: pointer; text-align: left;
  color: var(--text);
}
.day__top { display: flex; align-items: baseline; gap: 8px; }
.day__n { font-family: var(--font-display); font-weight: 800; font-size: 17px; color: var(--jade-700); flex: none; }
.day__date { font-size: 12px; color: var(--text-3); }
.day__stats { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 12px; color: var(--text-2); }
.day__stats span { display: inline-flex; align-items: center; gap: 4px; }
.day__cost { color: var(--ink-900); }
.day__chev { margin-left: auto; align-self: center; transition: transform var(--dur-med) var(--ease-out); color: var(--text-3); flex: none; }
.day__chev--open { transform: rotate(90deg); }
.day__warns { display: flex; flex-wrap: wrap; gap: 5px; padding: 0 14px 10px; }
.day__body { padding: 2px 14px 14px; display: flex; flex-direction: column; border-top: 1px solid var(--line-soft); }
.day__span { font-size: 12px; color: var(--text-3); margin: 10px 0 2px; letter-spacing: 0.05em; }
.day__costnote { font-size: 12px; color: var(--text-3); margin-top: 10px; }
.day__add {
  margin-top: 10px;
  display: flex; align-items: center; justify-content: center; gap: 6px;
  border: 1.5px dashed var(--jade-300);
  background: var(--jade-050);
  color: var(--jade-700);
  border-radius: 12px; padding: 10px; min-height: 44px;
  font-size: 13.5px; font-weight: 700; cursor: pointer;
  transition: all var(--dur-fast);
}
.day__add:hover { background: var(--jade-100); border-color: var(--jade-500); }
</style>