<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { DayPlan, Stop, TravelMode } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { poiName, poiOf } from '@/utils/place'
import { amapMapUri, googleMapsUri } from '@/utils/mapLink'
import Icon from '@/components/Icon.vue'

/* 动线概览（C1 · 方案②）：不嵌地图 SDK、零依赖。
   每天一条横向时序条：站点按 seq 排布节点，节点间连接线按交通方式着色
   （步行绿 / 公交蓝 / 打车橙），估算段虚线 + 「估算」标。
   点节点 → 回跳行程页站点锚点；点节点上的定位图标 → 在高德打开（有坐标走 marker，无坐标关键字搜索）。 */
const props = defineProps<{ days: DayPlan[] }>()
const emit = defineEmits<{ jump: [poiId: number] }>()
const { t } = useI18n()
const auth = useAuthStore()

interface OverviewStop {
  stop: Stop
  name: string
  time: string
  /* 到这一站的交通腿（第一个节点没有） */
  mode: TravelMode | null
  estimated: boolean
  amap: string
  google: string
}

const SEG_CLASS: Record<string, string> = {
  walking: 'ov__seg--walk',
  transit: 'ov__seg--transit',
  driving: 'ov__seg--drive'
}

const daysView = computed<OverviewStop[][]>(() => props.days.map(day => {
  const list: OverviewStop[] = []
  for (const stop of day.stops) {
    const poi = poiOf(stop.poi_id)
    const target = {
      name: stop.name_zh,
      address: stop.address_zh,
      lng: poi?.lng,
      lat: poi?.lat,
      city: (stop.address_zh.match(/^([\u4e00-\u9fa5]{2,4}市)/) ?? [])[1]
    }
    list.push({
      stop,
      name: poiName(stop, auth.locale),
      time: stop.arrive,
      mode: stop.travel?.mode ?? null,
      estimated: !!stop.travel?.estimated,
      amap: amapMapUri(target),
      google: googleMapsUri(target)
    })
  }
  return list
}))
</script>

<template>
  <div class="ov">
    <section v-for="(stops, di) in daysView" :key="days[di].day_index" class="ov__day" :aria-label="`${$t('itinerary.day', { n: days[di].day_index })} · ${$t('itinerary.overviewTitle')}`">
      <h4 class="ov__dayhead">
        <span class="ov__daynum num">{{ String(days[di].day_index).padStart(2, '0') }}</span>
        <span class="num ov__dayspan">{{ days[di].start_time }}–{{ days[di].end_time }}</span>
      </h4>
      <div v-if="stops.length" class="ov__strip" role="list">
        <template v-for="(item, si) in stops" :key="item.stop.poi_id">
          <!-- 连接线：按到这一站的交通方式着色，估算段虚线 -->
          <span
            v-if="si > 0"
            class="ov__seg"
            :class="[SEG_CLASS[item.mode ?? 'driving'], { 'ov__seg--est': item.estimated }]"
            :aria-hidden="true"
          >
            <Icon :name="item.mode === 'walking' ? 'walk' : item.mode === 'transit' ? 'bus' : 'taxi'" :size="10" />
          </span>
          <button
            type="button"
            class="ov__node"
            role="listitem"
            :title="$t('itinerary.jumpToStop')"
            @click="emit('jump', item.stop.poi_id)"
          >
            <span class="ov__name">{{ item.name }}</span>
            <span class="num ov__time">{{ item.time }}</span>
            <span v-if="item.estimated" class="ov__est">{{ $t('itinerary.estimated') }}</span>
            <span class="ov__links">
              <a :href="item.amap" target="_blank" rel="noopener" :aria-label="`${$t('scenicDetail.openInAmap')} · ${item.name}`" @click.stop><Icon name="pin" :size="12" /></a>
              <a :href="item.google" target="_blank" rel="noopener" :aria-label="`Google Maps · ${item.name}`" @click.stop><Icon name="globe" :size="12" /></a>
            </span>
          </button>
        </template>
      </div>
      <p v-else class="ov__empty">{{ $t('itinerary.dayEmpty') }}</p>
    </section>
    <p class="ov__note">{{ $t('itinerary.overviewNote') }}</p>
  </div>
</template>

<style scoped>
.ov { display: flex; flex-direction: column; gap: 14px; }
.ov__day { background: var(--surface); border: 1px solid var(--line-soft); border-radius: 16px; padding: 12px 14px; min-width: 0; }
.ov__dayhead { display: flex; align-items: baseline; gap: 8px; }
.ov__daynum { font-family: var(--font-display); font-size: 15px; font-weight: 800; color: var(--jade-700); }
.ov__dayspan { font-size: 11.5px; color: var(--text-3); }
.ov__strip {
  display: flex; align-items: stretch; gap: 6px;
  margin-top: 10px;
  overflow-x: auto; scrollbar-width: none;
  padding-bottom: 2px;
}
.ov__strip::-webkit-scrollbar { display: none; }
.ov__seg {
  flex: none; align-self: center;
  display: grid; place-items: center;
  width: 26px; height: 2px;
  position: relative;
}
.ov__seg svg { position: absolute; top: -13px; left: 50%; transform: translateX(-50%); }
.ov__seg--walk { background: var(--jade-400); color: var(--jade-600); }
.ov__seg--transit { background: var(--river-blue); color: var(--river-blue-deep); }
.ov__seg--drive { background: var(--amber, #c97b2e); color: var(--amber-deep, #a2651f); }
.ov__seg--est { background: repeating-linear-gradient(90deg, currentColor 0 4px, transparent 4px 8px); height: 2px; opacity: 0.75; }
.ov__node {
  flex: none; max-width: 132px;
  display: flex; flex-direction: column; align-items: flex-start; gap: 2px;
  padding: 7px 9px;
  border: 1px solid var(--line); border-radius: 12px;
  background: var(--paper-2); cursor: pointer;
  text-align: left;
  transition: border-color var(--dur-fast), background var(--dur-fast);
}
.ov__node:hover { border-color: var(--jade-300); background: var(--jade-050); }
.ov__name { max-width: 100%; font-size: 12px; font-weight: 700; color: var(--ink-900); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ov__time { font-size: 10.5px; color: var(--text-3); }
.ov__est { font-size: 10px; color: var(--text-3); border: 1px dashed var(--line-strong); border-radius: 6px; padding: 0 4px; }
.ov__links { display: flex; gap: 4px; margin-top: 2px; }
.ov__links a { display: grid; place-items: center; width: 24px; height: 24px; border-radius: 7px; color: var(--text-3); }
.ov__links a:hover { color: var(--jade-700); background: var(--jade-100); }
.ov__empty { margin-top: 8px; font-size: 12px; color: var(--text-3); }
.ov__note { font-size: 11px; color: var(--text-3); text-align: center; }
</style>
