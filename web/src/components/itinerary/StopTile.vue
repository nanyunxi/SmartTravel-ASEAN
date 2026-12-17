<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { Stop } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { durationParts, placeLine, poiName, poiOf, stopLocated } from '@/utils/place'
import { amapMapUri, googleMapsUri } from '@/utils/mapLink'
import Icon from '@/components/Icon.vue'

/* 一个景点一张卡：名称 + 「⋯」/ 类型图标 · 停留 · 门票 / 区县 · 地址 + 定位状态
   没有数据的项整项不出现（不写「暂无」「未提供」） */
const props = withDefaults(defineProps<{ stop: Stop; editable?: boolean }>(), { editable: false })
const emit = defineEmits<{ menu: [] }>()

const { t } = useI18n()
const auth = useAuthStore()

const isStay = computed(() => props.stop.category === 'hotel')
/* 用餐占位（求解器插入的午餐/晚餐）：没有地址、没有门票、不需要导航 */
const isMeal = computed(() => props.stop.category === 'meal')
const name = computed(() => poiName(props.stop, auth.locale))
const address = computed(() => placeLine(props.stop.address_zh))
const located = computed(() => stopLocated(props.stop))

const TYPE_ICON: Record<string, string> = {
  scenic: 'mountain',
  market: 'shop',
  food: 'food',
  meal: 'food',
  hotel: 'bed',
  transport: 'bus'
}
const typeIcon = computed(() => TYPE_ICON[props.stop.category] ?? 'flag')

const stayText = computed(() => {
  if (props.stop.stay_minutes <= 0) return ''
  const { h, m } = durationParts(props.stop.stay_minutes)
  if (h > 0 && m > 0) return t('itinerary.stayHM', { h, m })
  if (h > 0) return t('itinerary.stayH', { h })
  return t('itinerary.stayM', { m })
})

const ticketText = computed(() => {
  if (!props.stop.ticket_known) return ''
  return props.stop.ticket_cny === 0 ? t('itinerary.free') : `¥${props.stop.ticket_cny}`
})

/* 交通腿（怎么去 / 多久 / 多远）：数据来自求解后的 amap 路径，estimated 标「估算」 */
const legIcon = computed(() => props.stop.travel?.mode === 'walking' ? 'walk' : props.stop.travel?.mode === 'transit' ? 'bus' : 'taxi')
const legMode = computed(() => props.stop.travel?.mode === 'walking' ? 'itinerary.walkMode' : props.stop.travel?.mode === 'transit' ? 'itinerary.transitMode' : 'itinerary.drivingMode')
const legKm = computed(() => {
  const m = props.stop.travel?.distance_m
  if (!m) return ''
  const km = m / 1000
  return km >= 10 ? String(Math.round(km)) : km.toFixed(1)
})

/* 跳转地图导航：有经纬度走坐标点位，没有就降级为「名称 + 城市」关键字搜索 */
const mapLinks = computed(() => {
  const poi = poiOf(props.stop.poi_id)
  const target = {
    name: props.stop.name_zh,
    address: props.stop.address_zh,
    lng: poi?.lng,
    lat: poi?.lat,
    city: splitCity(poi?.address_zh ?? props.stop.address_zh)
  }
  return { amap: amapMapUri(target), google: googleMapsUri(target) }
})
/* 从中文地址读城市名（高德 search 的 city 限定用），读不出就省略 */
function splitCity(address: string): string | undefined {
  const m = address.match(/^([\u4e00-\u9fa5]{2,4}市)/)
  return m?.[1]
}
</script>

<template>
  <article class="tile" :id="`stop-${stop.poi_id}`">
    <div class="tile__head">
      <span v-if="isStay" class="tile__tag">{{ $t('itinerary.stayTag') }}</span>
      <span v-else-if="isMeal" class="tile__tag">{{ $t('itinerary.mealTag') }}</span>
      <h3 class="tile__name">{{ name }}</h3>
      <a
        v-if="!isMeal"
        class="tile__map"
        :href="mapLinks.amap"
        target="_blank" rel="noopener"
        :aria-label="`${$t('itinerary.openInMap')} · ${name}`"
        @click.stop
      >
        <Icon name="pin" :size="15" />
      </a>
      <a
        v-if="!isMeal"
        class="tile__map"
        :href="mapLinks.google"
        target="_blank" rel="noopener"
        :aria-label="`Google Maps · ${name}`"
        @click.stop
      >
        <Icon name="globe" :size="15" />
      </a>
      <button
        v-if="editable && !isMeal"
        class="tile__more"
        type="button"
        :aria-label="$t('itinerary.more')"
        @click="emit('menu')"
      >
        <Icon name="dots" :size="17" />
      </button>
    </div>

    <div v-if="stop.travel && !isMeal" class="tile__leg" :class="{ 'tile__leg--est': stop.travel.estimated }">
      <Icon :name="legIcon" :size="12" />
      <span class="tile__legtext">
        {{ $t('itinerary.from') }}「{{ stop.travel.from_zh }}」{{ $t(legMode) }}
        <b class="num">{{ stop.travel.minutes }}</b>{{ $t('common.minutes') }}
        <template v-if="legKm"> · <b class="num">{{ legKm }}</b>{{ $t('itinerary.km') }}</template>
      </span>
      <span v-if="stop.travel.estimated" class="tag tag--ghost">{{ $t('itinerary.estimated') }}</span>
    </div>

    <div v-if="isMeal || stayText || ticketText" class="tile__meta">
      <span class="tile__type"><Icon :name="typeIcon" :size="12" /></span>
      <span v-if="isMeal" class="tile__metaitem">{{ $t('itinerary.mealBreak') }}</span>
      <span v-if="stayText" class="tile__metaitem">{{ stayText }}</span>
      <span v-if="ticketText" class="tile__metaitem tile__metaitem--ticket">{{ ticketText }}</span>
    </div>

    <div v-if="!isMeal" class="tile__foot">
      <span class="tile__addr" lang="zh-CN">{{ address }}</span>
      <span class="tile__loc" :class="located ? 'tile__loc--on' : 'tile__loc--off'">
        {{ located ? $t('itinerary.located') : $t('itinerary.notLocated') }}
      </span>
    </div>
  </article>
</template>

<style scoped>
.tile {
  background: var(--surface);
  border-radius: 16px;
  padding: 14px;
  box-shadow: var(--shadow-1);
  min-width: 0;
}
.tile__head { display: flex; align-items: center; gap: 6px; min-width: 0; }
.tile__tag {
  flex: none;
  font-size: 10.5px; font-weight: 700; line-height: 1.5;
  color: var(--jade-700);
  background: var(--jade-100);
  border-radius: 6px;
  padding: 1px 6px;
}
.tile__name {
  flex: 1; min-width: 0;
  font-family: var(--font-display);
  font-size: 17px; font-weight: 600; line-height: 1.35;
  color: var(--ink-900);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.tile__more {
  flex: none;
  width: 30px; height: 30px; margin: -4px -6px -4px 0;
  display: grid; place-items: center;
  border: none; background: none; border-radius: 8px;
  color: var(--text-3); cursor: pointer;
}
.tile__more:hover { background: var(--paper-2); color: var(--ink-800); }
.tile__map {
  flex: none;
  width: 30px; height: 30px; margin: -4px 0 -4px -4px;
  display: grid; place-items: center;
  border-radius: 8px;
  color: var(--text-3); cursor: pointer;
}
.tile__map:hover { background: var(--jade-050); color: var(--jade-700); }
.tile__meta {
  display: flex; align-items: center; gap: 8px;
  margin-top: 6px; min-width: 0;
  font-size: 12px; color: var(--text-2);
}
.tile__type {
  flex: none; width: 18px; height: 18px;
  display: grid; place-items: center;
  border-radius: 5px;
  background: var(--paper-2); color: var(--text-3);
}
.tile__metaitem { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tile__metaitem--ticket { font-weight: 700; color: var(--ink-800); flex: none; }
.tile__foot {
  display: flex; align-items: center; gap: 8px;
  margin-top: 6px; font-size: 12px; min-width: 0;
}
.tile__addr { flex: 1; min-width: 0; color: var(--text-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tile__loc { flex: none; font-size: 11px; white-space: nowrap; }
.tile__loc--on { color: var(--ok); }
.tile__loc--off { color: var(--text-3); }

.tile__leg {
  display: flex; align-items: center; gap: 5px;
  margin-bottom: 7px; padding: 5px 9px;
  font-size: 12px; color: var(--text-2);
  background: var(--muted); border-radius: 8px;
}
.tile__leg--est { color: var(--text-3); border: 1px dashed var(--border); background: transparent; }
.tile__legtext { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
