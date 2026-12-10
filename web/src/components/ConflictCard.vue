<script setup lang="ts">
import type { ConflictOption } from '@/api/types'
import Icon from './Icon.vue'

defineProps<{ options: ConflictOption[]; reasonKey: string; active: boolean }>()
const emit = defineEmits<{ choose: [key: 'less' | 'more'] }>()

function cost(o: ConflictOption): number {
  if (!selectable(o)) return 0
  return o.plan.days.reduce((s, d) => s + d.cost_cny, 0)
}
function stops(o: ConflictOption): number {
  if (!selectable(o)) return 0
  return o.plan.days.reduce((s, d) => s + d.stops.length, 0)
}
/* 该项是否可点：后端在「两套放宽都不可行」时返回 plan=null 的说明项，
   经 adapters.normalizePlan(null) 后变成 {days: [], unplanned: []}。
   所以判据是 **days 为空**（而不是 plan 为 null）——点了空方案会生成一条空行程，
   不如不给按钮，只做说明。 */
function selectable(o: ConflictOption): boolean {
  return !!o.plan && o.plan.days.length > 0
}
</script>

<template>
  <div class="conf card" :class="{ 'conf--done': !active }">
    <div class="conf__head">
      <Icon name="warn" :size="16" />
      <div>
        <b>{{ $t('chat.conflictTitle') }}</b>
        <p>{{ $t(reasonKey) }}</p>
      </div>
    </div>
    <div class="conf__opts">
      <div v-for="o in options" :key="o.key" class="conf__opt" :class="`conf__opt--${o.key}`">
        <div class="conf__opttitle">{{ $t(o.title_key) }}</div>
        <div class="conf__optdesc">
          {{ o.key === 'more' && o.stats.extra_cost != null
            ? $t(o.desc_key, { n: o.stats.extra_cost })
            : o.key === 'more' && o.stats.taxi_legs != null
              ? $t(o.desc_key, { n: o.stats.taxi_legs })
              : $t(o.desc_key) }}
        </div>
        <div class="conf__stats">
          <template v-if="selectable(o)">
            <span class="tag tag--jade">{{ $t('itinerary.stops', { n: stops(o) }) }}</span>
            <span class="tag tag--gold num">¥{{ cost(o) }}</span>
          </template>
        </div>
        <div v-if="o.stats.dropped?.length" class="conf__dropped">
          {{ $t('conflict.dropped') }}：{{ o.stats.dropped.join('、') }}
        </div>
        <div class="conf__relax">
          <span v-for="r in o.stats.relaxations" :key="r" class="tag tag--warn">{{ $t('conflict.relaxed') }}：{{ r }}</span>
        </div>
        <!-- 无可行方案时不给按钮：plan 为 null 的项只是说明，点了也不会有行程 -->
        <button
          v-if="selectable(o)"
          class="btn btn--sm conf__btn" :class="o.key === 'less' ? 'btn--primary' : 'btn--seal'"
          :disabled="!active" @click="emit('choose', o.key)"
        >
          {{ $t('chat.conflictChoose') }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.conf { padding: 12px 14px; border-color: var(--cinnabar-soft); }
.conf--done { opacity: 0.9; }
.conf__head { display: flex; gap: 9px; color: var(--cinnabar-deep); margin-bottom: 12px; }
.conf__head b { font-size: 14px; display: block; }
.conf__head p { font-size: 12px; color: var(--text-2); margin-top: 2px; }
.conf__opts { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.conf__opt { border: 1.5px solid var(--line-soft); border-radius: 12px; padding: 11px 12px; background: var(--paper); display: flex; flex-direction: column; gap: 7px; }
.conf__opt--less { border-top: 3px solid var(--jade-500); }
.conf__opt--more { border-top: 3px solid var(--cinnabar); }
.conf__opttitle { font-family: var(--font-display); font-weight: 900; font-size: 14px; color: var(--ink-900); }
.conf__optdesc { font-size: 12px; color: var(--text-2); line-height: 1.55; }
.conf__stats { display: flex; gap: 6px; flex-wrap: wrap; }
.conf__dropped { font-size: 12px; color: var(--text-3); }
.conf__relax { display: flex; flex-wrap: wrap; gap: 4px; }
.conf__btn { margin-top: auto; }
@media (max-width: 420px) { .conf__opts { grid-template-columns: 1fr; } }
</style>