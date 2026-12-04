<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import type { CityVisit, SpotVisit } from '@/api/mock/footprints'
import { GUANGXI_CITIES } from '@/data/guangxi-map'
import { findDestination } from '@/data/destinations'
import { scenicByCity, type ScenicRecord } from '@/data/scenic'
import ScenicTypeIcon from './ScenicTypeIcon.vue'
import ScenicLevelBadge from './ScenicLevelBadge.vue'
import Icon from './Icon.vue'

const props = defineProps<{ cityVisits: CityVisit[]; spotVisits: SpotVisit[] }>()
const router = useRouter()
const { t } = useI18n()
const selectedCity = ref<string | null>(null)
const expandedDistrict = ref('')
const legendOpen = ref(true)
const animate = ref(true)

const visitMap = computed(() => new Map(props.cityVisits.map(item => [item.cityId, item])))
const selectedDefinition = computed(() => GUANGXI_CITIES.find(city => city.key === selectedCity.value))
const selectedVisit = computed(() => selectedCity.value ? visitMap.value.get(selectedCity.value) : undefined)
const viewBox = computed(() => {
  const center = selectedDefinition.value?.center
  if (!center) return '0 0 360 340'
  return `${center[0] - 90} ${center[1] - 94.5} 180 189`
})

const districts = computed(() => {
  if (!selectedCity.value) return []
  const destination = findDestination(selectedCity.value)
  const records = scenicByCity[selectedCity.value] ?? []
  const names = [...new Set([...(destination?.districts.map(item => item.zh) ?? []), ...records.map(item => item.district).filter(Boolean)])]
  return names.map(name => {
    const spots = records.filter(record => record.district === name)
    const visited = props.spotVisits.filter(item => item.cityId === selectedCity.value && item.district === name)
    return {
      name,
      slug: destination?.districts.find(item => item.zh === name)?.slug ?? encodeURIComponent(name),
      spots,
      visited,
      visitedCount: visited.length,
      total: spots.length
    }
  })
})

watch(selectedCity, value => {
  expandedDistrict.value = value ? districts.value.find(item => item.visitedCount > 0)?.name ?? districts.value[0]?.name ?? '' : ''
})

onMounted(() => {
  window.setTimeout(() => { animate.value = false }, 650)
})

function tier(cityId: string) {
  const visits = visitMap.value.get(cityId)?.visits ?? 0
  return visits >= 4 ? 3 : visits >= 2 ? 2 : visits === 1 ? 1 : 0
}

function polygonPoints(value: string) {
  const numbers = value.match(/\d+(?:\.\d+)?/g) ?? []
  const points: string[] = []
  for (let i = 0; i + 1 < numbers.length; i += 2) points.push(`${numbers[i]},${numbers[i + 1]}`)
  return points.join(' ')
}

function animationOrder(cityId: string) {
  return Math.max(0, GUANGXI_CITIES
    .filter(item => tier(item.key) > 0)
    .sort((a, b) => (visitMap.value.get(a.key)?.visits ?? 0) - (visitMap.value.get(b.key)?.visits ?? 0))
    .findIndex(item => item.key === cityId))
}

function selectCity(cityId: string) {
  selectedCity.value = cityId
}

function back() {
  selectedCity.value = null
  expandedDistrict.value = ''
}

function shortDate(value?: string) {
  return value ? value.slice(5).replace('-', '-') : ''
}

function spotVisit(name: string, district: string) {
  return props.spotVisits.find(item => item.cityId === selectedCity.value && item.district === district && item.name === name)
}

function openSpot(district: { name: string; slug: string }, spot: ScenicRecord) {
  if (!selectedCity.value) return
  void router.push({ path: `/destinations/${selectedCity.value}/${district.slug}`, query: { spot: spot.name, district: district.name } })
}

function onCityKey(event: KeyboardEvent, cityId: string) {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    selectCity(cityId)
  }
}
</script>

<template>
  <div class="footprint-map" :class="{ 'footprint-map--drill': selectedCity }">
    <div class="footprint-map__legend">
      <button type="button" class="footprint-map__legendtoggle" :aria-expanded="legendOpen" @click="legendOpen = !legendOpen">
        {{ $t('me.map.legend') }}<Icon name="chevron" :size="12" :style="{ transform: legendOpen ? 'rotate(90deg)' : 'none' }" />
      </button>
      <div v-if="legendOpen" class="footprint-map__legendpanel">
        <span><i class="footprint-map__swatch footprint-map__swatch--none"></i>{{ $t('me.map.never') }}</span>
        <span><i class="footprint-map__swatch footprint-map__swatch--once"></i>{{ $t('me.map.once') }}</span>
        <span><i class="footprint-map__swatch footprint-map__swatch--many"></i>{{ $t('me.map.many') }}</span>
      </div>
    </div>

    <svg class="footprint-map__svg" :viewBox="viewBox" role="img" :aria-label="$t('me.map.title')">
      <g
        v-for="city in GUANGXI_CITIES"
        :key="city.key"
        class="city"
        :class="{
          'city--lit': tier(city.key) > 0,
          'city--selected': selectedCity === city.key,
          'city--animate': animate && tier(city.key) > 0
        }"
        :style="{ '--city-opacity': tier(city.key) === 3 ? 1 : tier(city.key) === 2 ? 0.55 : 0.25, '--city-order': animationOrder(city.key) }"
        role="button"
        tabindex="0"
        :aria-label="`${city.name} ${$t('me.map.visits', { n: visitMap.get(city.key)?.visits ?? 0 })}`"
        @click="selectCity(city.key)"
        @keydown="onCityKey($event, city.key)"
      >
        <polygon class="city__shape" :points="polygonPoints(city.polygon)" />
        <rect class="city__hit" :x="city.center[0] - 25" :y="city.center[1] - 25" width="50" height="50" rx="8" />
        <text v-if="!city.label" class="city__label" :x="city.center[0]" :y="city.center[1] + 3">{{ city.name }}</text>
      </g>
      <g v-for="city in GUANGXI_CITIES.filter(item => item.label)" :key="`label-${city.key}`" class="city-label" :class="{ 'city-label--selected': selectedCity === city.key, 'city--animate': animate && tier(city.key) > 0 }" :style="{ '--city-order': animationOrder(city.key) }" role="button" tabindex="0" @click="selectCity(city.key)" @keydown="onCityKey($event, city.key)">
        <path class="city-label__leader" :d="city.leader" />
        <text class="city__label" :class="{ 'city__label--lit': tier(city.key) > 0 }" :x="city.label?.[0]" :y="city.label?.[1]">{{ city.name }}</text>
        <rect class="city__hit" :x="(city.label?.[0] ?? 0) - 25" :y="(city.label?.[1] ?? 0) - 25" width="50" height="50" rx="8" />
      </g>
    </svg>

    <div v-if="selectedDefinition" class="footprint-map__drill">
      <div class="footprint-map__breadcrumb">
        <button type="button" class="footprint-map__back" :aria-label="$t('common.back')" @click="back"><Icon name="back" :size="17" /></button>
        <span>{{ $t('me.map.region') }} / <b>{{ selectedDefinition.name }}</b></span>
      </div>
      <div class="footprint-map__cityhead">
        <h3>{{ selectedDefinition.name }}</h3>
        <span>{{ $t('me.map.visits', { n: selectedVisit?.visits ?? 0 }) }}<template v-if="selectedVisit"> · {{ $t('me.map.recent', { date: shortDate(selectedVisit.lastVisitAt) }) }}</template></span>
      </div>

      <div class="footprint-map__districts">
        <section v-for="district in districts" :key="district.name" class="district" :class="{ 'district--dim': district.visitedCount === 0 }">
          <button type="button" class="district__row" :aria-expanded="expandedDistrict === district.name" @click="expandedDistrict = expandedDistrict === district.name ? '' : district.name">
            <span class="district__name">{{ district.name }}</span>
            <span v-if="district.visitedCount" class="district__count">{{ $t('me.map.districtCount', { visited: district.visitedCount, total: district.total }) }}</span>
            <span v-else class="district__count">{{ $t('me.map.notLitDistrict') }}</span>
            <Icon name="chevron" :size="14" :style="{ transform: expandedDistrict === district.name ? 'rotate(90deg)' : 'none' }" />
          </button>
          <div v-if="expandedDistrict === district.name" class="district__spots">
            <button v-for="spot in district.spots" :key="spot.name" type="button" class="spot" @click="openSpot(district, spot)">
              <span class="spot__dot" :class="{ 'spot__dot--on': !!spotVisit(spot.name, district.name) }"></span>
              <ScenicTypeIcon :category="spot.category" />
              <span class="spot__name">{{ spot.name }}</span>
              <span v-if="spotVisit(spot.name, district.name)" class="spot__meta">
                <b>{{ $t('me.map.visited', { n: spotVisit(spot.name, district.name)?.visits }) }}</b>
                <small>{{ shortDate(spotVisit(spot.name, district.name)?.lastVisitAt) }}</small>
              </span>
              <span v-else-if="district.visitedCount" class="spot__meta spot__meta--muted">{{ $t('me.map.notLit', { name: spot.name }) }}</span>
              <ScenicLevelBadge :level="spot.level" :interactive="false" />
            </button>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.footprint-map { position: relative; min-width: 0; }
.footprint-map__legend { position: relative; z-index: 3; display: flex; flex-direction: column; align-items: flex-end; margin-bottom: 2px; }
.footprint-map__legendtoggle { display: inline-flex; align-items: center; gap: 4px; min-height: 44px; padding: 0 8px; border: 0; background: var(--surface); color: var(--text-2); font-size: 11px; font-weight: 600; cursor: pointer; border-radius: 8px; }
.footprint-map__legendtoggle svg { transition: transform 150ms; }
.footprint-map__legendpanel { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 6px 10px; max-width: 230px; margin-top: 2px; padding: 8px 10px; border: 1px solid var(--line-soft); border-radius: 10px; background: var(--surface); box-shadow: var(--shadow-1); }
.footprint-map__legendpanel span { display: inline-flex; align-items: center; gap: 5px; color: var(--text-3); font-size: 11px; white-space: nowrap; }
.footprint-map__swatch { width: 10px; height: 10px; border-radius: 3px; background: #e6e8eb; }
.footprint-map__swatch--once { background: var(--mini-primary); opacity: .25; }
.footprint-map__swatch--many { background: var(--mini-primary); opacity: .55; }
.footprint-map__svg { display: block; width: 100%; max-width: 380px; margin: 0 auto; aspect-ratio: 36 / 34; overflow: visible; }
.city { cursor: pointer; outline: none; transform-box: fill-box; transform-origin: center; transition: opacity 150ms, transform 150ms; }
.city__shape { fill: #e6e8eb; stroke: #fff; stroke-width: 1; vector-effect: non-scaling-stroke; transition: fill 150ms, fill-opacity 150ms; }
.city--lit .city__shape { fill: var(--mini-primary); fill-opacity: var(--city-opacity); }
.city:active { transform: scale(1.02); }
.city:active .city__shape { fill-opacity: calc(var(--city-opacity) - .08); }
.city__hit { fill: transparent; stroke: transparent; pointer-events: all; }
.city__label, .city-label text { fill: var(--text-3); font-size: 10px; font-weight: 600; text-anchor: middle; pointer-events: none; }
.city--lit .city__label, .city__label--lit { fill: #fff; stroke: rgba(14, 95, 216, .72); stroke-width: 1.6px; paint-order: stroke; }
.city-label { cursor: pointer; outline: none; transform-box: fill-box; transform-origin: center; transition: opacity 150ms, transform 150ms; }
.city-label__leader { fill: none; stroke: var(--text-3); stroke-width: 1; }
.footprint-map--drill .city:not(.city--selected), .footprint-map--drill .city-label:not(.city-label--selected) { opacity: .25; }
.city--selected, .city-label--selected { opacity: 1; transform: scale(1.15); }
.city--animate .city__shape { animation: city-light 460ms var(--ease-out) both; animation-delay: calc(var(--city-order) * 70ms); }
.city--animate .city__label { animation: city-label-light 460ms var(--ease-out) both; animation-delay: calc(var(--city-order) * 70ms); }
@keyframes city-light {
  from { fill: #e6e8eb; fill-opacity: 1; }
  to { fill: var(--mini-primary); fill-opacity: var(--city-opacity); }
}
@keyframes city-label-light {
  from { fill: var(--text-3); stroke: transparent; }
  to { fill: #fff; stroke: rgba(14, 95, 216, .72); }
}
.footprint-map__drill { margin-top: 6px; }
.footprint-map__breadcrumb { display: flex; align-items: center; gap: 6px; min-height: 44px; color: var(--text-3); font-size: 12px; }
.footprint-map__breadcrumb b { color: var(--text); font-weight: 700; }
.footprint-map__back { display: grid; place-items: center; flex: none; width: 44px; height: 44px; border: 1px solid var(--line); border-radius: 10px; background: var(--surface); color: var(--text); cursor: pointer; }
.footprint-map__cityhead { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; padding: 4px 0 10px; }
.footprint-map__cityhead h3 { color: var(--ink-900); font-size: 20px; font-weight: 800; }
.footprint-map__cityhead span { color: var(--text-3); font-size: 11px; text-align: right; }
.footprint-map__districts { overflow: hidden; border: 1px solid var(--line); border-radius: 14px; background: var(--surface); }
.district + .district { border-top: 1px solid var(--line-soft); }
.district__row { display: grid; grid-template-columns: minmax(0, 1fr) auto 16px; align-items: center; gap: 8px; width: 100%; min-height: 48px; padding: 8px 12px; border: 0; background: var(--surface); color: var(--text); text-align: left; cursor: pointer; }
.district__name { font-size: 14px; font-weight: 600; }
.district__count { color: var(--text-3); font-size: 11px; text-align: right; }
.district--dim .district__name, .district--dim .district__count { color: var(--text-3); }
.district__spots { border-top: 1px solid var(--line-soft); }
.spot { display: grid; grid-template-columns: 10px 16px minmax(0, 1fr) minmax(0, auto) 26px; align-items: center; gap: 7px; width: 100%; min-height: 52px; padding: 9px 10px; border: 0; border-bottom: 1px solid var(--line-soft); background: var(--surface); color: var(--text); text-align: left; cursor: pointer; }
.spot:last-child { border-bottom: 0; }
.spot__dot { width: 8px; height: 8px; border: 1.5px dashed var(--text-3); border-radius: 50%; }
.spot__dot--on { border: 0; background: var(--mini-primary); }
.spot__name { min-width: 0; color: var(--ink-900); font-size: 13px; font-weight: 600; line-height: 1.45; overflow-wrap: anywhere; }
.spot__meta { display: flex; flex-direction: column; align-items: flex-end; color: var(--text-2); font-size: 10.5px; line-height: 1.35; text-align: right; }
.spot__meta b { font-weight: 600; }
.spot__meta small { color: var(--text-3); font-size: 10px; }
.spot__meta--muted { max-width: 118px; color: var(--text-3); font-weight: 400; }
@media (prefers-reduced-motion: reduce) {
  .city--animate .city__shape, .city--animate .city__label { animation: none; }
  .city, .city__shape { transition: none; }
}
@media (max-width: 359px) {
  .spot { grid-template-columns: 10px 16px minmax(0, 1fr) 26px; }
  .spot__meta { grid-column: 3 / 5; align-items: flex-start; text-align: left; }
  .spot__meta--muted { max-width: none; }
}
</style>
