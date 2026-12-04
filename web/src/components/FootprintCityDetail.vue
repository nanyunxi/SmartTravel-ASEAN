<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import type { SpotVisit } from '@/api/mock/footprints'
import { findDestination } from '@/data/destinations'
import { guangxiCities } from '@/data/guangxiCities'
import { scenicByCity, getScenicDistrictSlug, getScenicId, type ScenicRecord } from '@/data/scenic'
import { districtLabel, scenicName } from '@/data/scenic-i18n/fields'
import type { Locale } from '@/api/types'
import ScenicTypeIcon from './ScenicTypeIcon.vue'
import ScenicLevelBadge from './ScenicLevelBadge.vue'
import Icon from './Icon.vue'

const props = defineProps<{ cityId: string; spotVisits: SpotVisit[] }>()
const emit = defineEmits<{ close: [] }>()
const router = useRouter()
const { t, locale } = useI18n()
const expandedDistrict = ref('')

const cityName = computed(() => {
  const key = `me.map.cities.${props.cityId}`
  const value = t(key)
  return value && value !== key ? value : guangxiCities.find(city => city.slug === props.cityId)?.nameZh ?? props.cityId
})
function districtNameOf(name: string) {
  return districtLabel(locale.value as Locale, props.cityId, name)
}
function spotName(spot: ScenicRecord) {
  return scenicName(getScenicId(spot), locale.value as Locale, spot.name)
}
const districts = computed(() => {
  const destination = findDestination(props.cityId)
  const records = scenicByCity[props.cityId] ?? []
  const names = [...new Set([...(destination?.districts.map(item => item.zh) ?? []), ...records.map(item => item.district).filter(Boolean)])]
  return names.map(name => {
    const spots = records.filter(record => record.district === name)
    const visited = props.spotVisits.filter(item => item.cityId === props.cityId && item.district === name)
    return {
      name,
      slug: destination?.districts.find(item => item.zh === name)?.slug ?? encodeURIComponent(name),
      spots,
      visited,
      visitedCount: visited.length,
      total: spots.length
    }
  }).sort((a, b) => b.visitedCount - a.visitedCount)
})

watch(() => props.cityId, () => {
  expandedDistrict.value = districts.value.find(item => item.visitedCount > 0)?.name ?? districts.value[0]?.name ?? ''
}, { immediate: true })

function shortDate(value?: string) {
  return value ? value.slice(5) : ''
}

function spotVisit(name: string, district: string) {
  return props.spotVisits.find(item => item.cityId === props.cityId && item.district === district && item.name === name)
}

function openSpot(district: { name: string; slug: string }, spot: ScenicRecord) {
  void router.push({ path: `/destinations/${props.cityId}/${getScenicDistrictSlug(spot)}/${getScenicId(spot)}` })
}
</script>

<template>
  <section class="footprint-city" :aria-label="cityName">
    <div class="footprint-city__head">
      <h3>{{ cityName }}</h3>
      <button type="button" class="footprint-city__close" :aria-label="t('common.close')" @click="emit('close')"><Icon name="close" :size="16" /></button>
    </div>
    <div class="footprint-city__districts">
      <section v-for="district in districts" :key="district.name" class="footprint-city__district" :class="{ 'footprint-city__district--dim': district.visitedCount === 0 }">
        <button type="button" class="footprint-city__row" :aria-expanded="expandedDistrict === district.name" @click="expandedDistrict = expandedDistrict === district.name ? '' : district.name">
          <span class="footprint-city__districtname">{{ districtNameOf(district.name) }}</span>
          <span v-if="district.visitedCount" class="footprint-city__count">{{ t('me.map.districtCount', { visited: district.visitedCount, total: district.total }) }}</span>
          <span v-else class="footprint-city__count">{{ t('me.map.notLitDistrict') }}</span>
          <Icon name="chevron" :size="14" :style="{ transform: expandedDistrict === district.name ? 'rotate(90deg)' : 'none' }" />
        </button>
        <div v-if="expandedDistrict === district.name" class="footprint-city__spots">
          <button v-for="spot in district.spots" :key="spot.name" type="button" class="footprint-city__spot" @click="openSpot(district, spot)">
            <span class="footprint-city__dot" :class="{ 'footprint-city__dot--on': !!spotVisit(spot.name, district.name) }"></span>
            <ScenicTypeIcon :category="spot.category" />
            <span class="footprint-city__spotname">{{ spotName(spot) }}</span>
            <span v-if="spotVisit(spot.name, district.name)" class="footprint-city__spotmeta">
              <b>{{ t('me.map.visited', { n: spotVisit(spot.name, district.name)?.visits }) }}</b>
              <small>{{ shortDate(spotVisit(spot.name, district.name)?.lastVisitAt) }}</small>
            </span>
            <span v-else-if="district.visitedCount" class="footprint-city__spotmeta footprint-city__spotmeta--muted">{{ t('me.map.notLit', { name: spotName(spot) }) }}</span>
            <ScenicLevelBadge :level="spot.level" :interactive="false" />
          </button>
        </div>
      </section>
    </div>
  </section>
</template>

<style scoped>
.footprint-city { margin-top: 10px; }
.footprint-city__head { display: flex; align-items: center; justify-content: space-between; gap: 10px; min-height: 44px; }
.footprint-city__head h3 { color: var(--ink-900); font-size: 18px; font-weight: 800; }
.footprint-city__close { display: grid; place-items: center; flex: none; width: 44px; height: 44px; padding: 0; border: 1px solid var(--line); border-radius: 10px; background: var(--surface); color: var(--text); cursor: pointer; }
.footprint-city__districts { margin-top: 6px; overflow: hidden; border: 1px solid var(--line); border-radius: 14px; background: var(--surface); }
.footprint-city__district + .footprint-city__district { border-top: 1px solid var(--line-soft); }
.footprint-city__row { display: grid; grid-template-columns: minmax(0, 1fr) auto 16px; align-items: center; gap: 8px; width: 100%; min-height: 48px; padding: 8px 12px; border: 0; background: var(--surface); color: var(--text); text-align: left; cursor: pointer; }
.footprint-city__districtname { font-size: 14px; font-weight: 600; }
.footprint-city__count { color: var(--text-3); font-size: 11px; text-align: right; }
.footprint-city__district--dim .footprint-city__districtname, .footprint-city__district--dim .footprint-city__count { color: var(--text-3); }
.footprint-city__spots { border-top: 1px solid var(--line-soft); }
.footprint-city__spot { display: grid; grid-template-columns: 10px 16px minmax(0, 1fr) minmax(0, auto) 26px; align-items: center; gap: 7px; width: 100%; min-height: 52px; padding: 9px 10px; border: 0; border-bottom: 1px solid var(--line-soft); background: var(--surface); color: var(--text); text-align: left; cursor: pointer; }
.footprint-city__spot:last-child { border-bottom: 0; }
.footprint-city__dot { width: 8px; height: 8px; border: 1.5px dashed var(--text-3); border-radius: 50%; }
.footprint-city__dot--on { border: 0; background: var(--mini-primary); }
.footprint-city__spotname { min-width: 0; color: var(--ink-900); font-size: 13px; font-weight: 600; line-height: 1.45; overflow-wrap: anywhere; }
.footprint-city__spotmeta { display: flex; flex-direction: column; align-items: flex-end; color: var(--text-2); font-size: 10.5px; line-height: 1.35; text-align: right; }
.footprint-city__spotmeta b { font-weight: 600; }
.footprint-city__spotmeta small { color: var(--text-3); font-size: 10px; }
.footprint-city__spotmeta--muted { max-width: 118px; color: var(--text-3); font-weight: 400; }
@media (max-width: 359px) {
  .footprint-city__spot { grid-template-columns: 10px 16px minmax(0, 1fr) 26px; }
  .footprint-city__spotmeta { grid-column: 3 / 5; align-items: flex-start; text-align: left; }
  .footprint-city__spotmeta--muted { max-width: none; }
}
</style>
