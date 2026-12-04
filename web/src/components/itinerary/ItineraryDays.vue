<script setup lang="ts">
import type { DayPlan } from '@/api/types'
import { cityOf } from '@/utils/place'
import Icon from '@/components/Icon.vue'
import DayGroup from './DayGroup.vue'

/* 行程列表的公共结构：一天一块 + 日与日之间的「城市 · 第 N 天」分隔行 / 换城「前往 XX」。
   可编辑页（/itinerary/:id）、只读分享页（/share/:token）、离线快照页共用，避免入口不同样式不同。 */
const props = withDefaults(defineProps<{ days: DayPlan[]; editable?: boolean }>(), { editable: false })
const emit = defineEmits<{
  add: [dayIndex: number]
  editOrigin: [dayIndex: number]
  menu: [dayIndex: number, poiId: number]
  reorder: [dayIndex: number, fromIndex: number, toIndex: number]
  removeStop: [dayIndex: number, poiId: number]
}>()

/* 当天所在城市：先看第一个景点地址，再看出发地地址；都读不出就不写城市名 */
function dayCity(day: DayPlan): string {
  return cityOf(day.stops[0]?.address_zh ?? '') || cityOf(day.origin?.address ?? '')
}
/* 换城市：前一天与当天城市都读得出且不同 → 加一行「前往 XX」 */
function cityChanged(i: number): boolean {
  const prev = props.days[i - 1]
  const cur = props.days[i]
  if (!prev || !cur) return false
  const a = dayCity(prev)
  const b = dayCity(cur)
  return !!a && !!b && a !== b
}
</script>

<template>
  <div class="days">
    <template v-for="(d, i) in days" :key="d.day_index">
      <div v-if="i > 0" class="sep">
        <div class="sep__row">
          <span class="sep__label">
            <template v-if="dayCity(d)">{{ dayCity(d) }} · </template>{{ $t('itinerary.day', { n: d.day_index }) }}
          </span>
        </div>
        <div v-if="cityChanged(i)" class="sep__move">
          <Icon name="arrow" :size="12" /> {{ $t('itinerary.goToCity', { city: dayCity(d) }) }}
        </div>
      </div>
      <DayGroup
        :day="d" :is-first="i === 0" :editable="editable"
        @add="emit('add', d.day_index)"
        @edit-origin="emit('editOrigin', d.day_index)"
        @menu="pid => emit('menu', d.day_index, pid)"
        @reorder="(from, to) => emit('reorder', d.day_index, from, to)"
        @remove-stop="pid => emit('removeStop', d.day_index, pid)"
      />
    </template>
  </div>
</template>

<style scoped>
.days { display: flex; flex-direction: column; gap: 24px; }
/* 日与日之间：24px 列表间距 + 8px margin = 32px 空白，再一条分隔行 */
.sep { display: flex; flex-direction: column; gap: 7px; margin-top: 8px; }
.sep__row { display: flex; align-items: center; gap: 10px; }
.sep__row::after { content: ''; flex: 1; height: 1px; background: var(--line); }
.sep__label { font-size: 12.5px; font-weight: 700; color: var(--text-2); white-space: nowrap; }
.sep__move {
  align-self: center;
  display: inline-flex; align-items: center; gap: 5px;
  padding: 4px 12px; border-radius: 999px;
  background: var(--paper-2);
  font-size: 11.5px; color: var(--text-2);
}
</style>
