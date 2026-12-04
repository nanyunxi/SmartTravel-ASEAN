<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import CityLogo from '@/components/CityLogo.vue'
import DestinationFilters from '@/components/DestinationFilters.vue'
import ScenicTypeIcon from '@/components/ScenicTypeIcon.vue'
import {
  allScenicRecords,
  dedupeScenicRecords,
  filterScenicRecordsMulti,
  scenicByCity,
  summarizeScenic,
  type ScenicRecord
} from '@/data/scenic'
import { destinations, getUrbanDistrictNames, groupDistricts, isDistrictGroup, type District, type DistrictNode } from '@/data/destinations'
import { districtLabel } from '@/data/scenic-i18n/fields'
import { useScenicFilters, type ScenicFilterState } from '@/composables/scenicFilters'
import type { Locale } from '@/api/types'

const EXPANDED_KEY = 'zhiyou.destinations.expandedCity'
const router = useRouter()
const { locale, t } = useI18n()
const savedCity = sessionStorage.getItem(EXPANDED_KEY) ?? ''
const expandedCity = ref(destinations.some(destination => destination.key === savedCity) ? savedCity : '')
const showsOriginal = computed(() => locale.value === 'vi-VN' || locale.value === 'th-TH')
const { state: filterState, reset: resetFilters } = useScenicFilters(ref('destinations'))
const matchedRecords = computed(() => filterScenicRecordsMulti(allScenicRecords, filterState.value.levels, filterState.value.categories))

const cities = computed(() => destinations.map(destination => {
  const records = dedupeScenicRecords(scenicByCity[destination.key] ?? [])
  const matches = filterScenicRecordsMulti(records, filterState.value.levels, filterState.value.categories)
  return {
    ...destination,
    name: t(`dest.${destination.key}.name`),
    desc: t(`dest.${destination.key}.desc`),
    totalCount: records.length,
    matchedCount: matches.length,
    districtNodes: (() => {
      const rows = destination.districts.map(district => {
        const districtRecords = records.filter(record => record.district === district.zh)
        const districtMatches = filterScenicRecordsMulti(districtRecords, filterState.value.levels, filterState.value.categories)
        return {
          ...district,
          totalCount: districtRecords.length,
          matchedCount: districtMatches.length,
          summary: summarizeScenic(hasFilters.value && !districtMatches.length ? [] : districtMatches.length ? districtMatches : districtRecords)
        }
      })
      const rowsBySlug = new Map(rows.map(row => [row.slug, row]))
      return groupDistricts(destination.districts).map((node: DistrictNode) => {
        if (!isDistrictGroup(node)) return rowsBySlug.get(node.slug)!
        const children = node.children.map(child => rowsBySlug.get(child.slug)!)
        const urbanNames = new Set(getUrbanDistrictNames(destination.key))
        const combined = records.filter(record => urbanNames.has(record.district))
        const combinedMatches = filterScenicRecordsMulti(combined, filterState.value.levels, filterState.value.categories)
        const totalCount = combined.length
        const matchedCount = combinedMatches.length
        return {
          ...node,
          children,
          totalCount,
          matchedCount,
          summary: summarizeScenic(hasFilters.value && !combinedMatches.length ? [] : combinedMatches.length ? combinedMatches : combined)
        }
      })
    })()
  }
}))

const hasFilters = computed(() => filterState.value.levels.length > 0 || filterState.value.categories.length > 0)

/* ---- 城市搜索：匹配中文名 / 拼音全拼（即 city key）/ 英文名，不分大小写、中间匹配 ---- */
const searchQuery = computed(() => filterState.value.query.trim())
const isSearching = computed(() => searchQuery.value.length > 0)

function cityHaystack(key: string) {
  const zh = t(`dest.${key}.name`)
  const en = t(`dest.${key}.name`, {}, { locale: 'en' })
  return `${zh}\n${en}\n${key}`.toLowerCase()
}

const visibleCities = computed(() => {
  if (!isSearching.value) return cities.value
  const query = searchQuery.value.toLowerCase()
  return cities.value.filter(city => cityHaystack(city.key).includes(query))
})

watch(isSearching, value => {
  // 搜索时收起展开面板，避免城市行被过滤后展开内容还挂着
  if (value && expandedCity.value) {
    expandedCity.value = ''
    sessionStorage.setItem(EXPANDED_KEY, '')
  }
})

function clearSearch() {
  filterState.value = { ...filterState.value, query: '' }
}

/* ---- 滚动方向收起：向下累计超阈值收起搜索行，向上滑回；聚焦/有输入不收；顶部固定 ---- */
const HIDE_THRESHOLD = 10
const searchHidden = ref(false)
const searchFocused = ref(false)
let lastScrollY = window.scrollY
let accumulated = 0

function onWindowScroll() {
  const y = window.scrollY
  const delta = y - lastScrollY
  lastScrollY = y
  if (y <= 4) {
    searchHidden.value = false
    accumulated = 0
    return
  }
  if (searchFocused.value || isSearching.value) {
    searchHidden.value = false
    return
  }
  if (delta === 0) return
  accumulated = Math.sign(delta) === Math.sign(accumulated) ? accumulated + delta : delta
  if (accumulated > HIDE_THRESHOLD && delta > 0) searchHidden.value = true
  else if (accumulated < -HIDE_THRESHOLD) searchHidden.value = false
}

function onFocusChange(event: FocusEvent) {
  const target = event.target as HTMLElement | null
  searchFocused.value = Boolean(target?.closest('.sfilter__searchfield'))
}

watch([searchFocused, isSearching], ([focused, searching]) => {
  if (focused || searching) searchHidden.value = false
})

onMounted(() => {
  window.addEventListener('scroll', onWindowScroll, { passive: true })
  document.addEventListener('focusin', onFocusChange)
  document.addEventListener('focusout', onFocusChange)
})

onBeforeUnmount(() => {
  window.removeEventListener('scroll', onWindowScroll)
  document.removeEventListener('focusin', onFocusChange)
  document.removeEventListener('focusout', onFocusChange)
})

watch(filterState, () => {
  const city = cities.value.find(item => item.key === expandedCity.value)
  if (city?.matchedCount === 0) {
    expandedCity.value = ''
    sessionStorage.setItem(EXPANDED_KEY, '')
  }
})

function districtName(cityKey: string, district: { zh: string; en?: string }) {
  if (district.zh === '市区') return t('destinations.urban')
  return districtLabel(locale.value as Locale, cityKey, district.zh, district.en)
}

function shortDistrictName(cityKey: string, district: District) {
  const full = districtName(cityKey, district)
  return locale.value === 'en' ? full.replace(/ (District|County|City|Autonomous County)$/, '') : full
}

function onFilterUpdate(value: ScenicFilterState) {
  filterState.value = value
}

function toggleCity(key: string) {
  const city = cities.value.find(item => item.key === key)
  if (!city?.matchedCount) return
  expandedCity.value = expandedCity.value === key ? '' : key
  sessionStorage.setItem(EXPANDED_KEY, expandedCity.value)
}

function openUrban(cityKey: string) {
  void router.push({ path: `/destinations/${cityKey}/urban` })
}

function openDistrict(cityKey: string, district: District & { matchedCount: number }) {
  if (!district.matchedCount) return
  void router.push({ path: `/destinations/${cityKey}/${district.slug}` })
}

/* 筛选条吸顶检测（sticky top:0），吸顶时加层次分隔阴影 */
const filterSentinel = ref<HTMLElement | null>(null)
const filtersStuck = ref(false)
let stuckObserver: IntersectionObserver | null = null

onMounted(() => {
  stuckObserver = new IntersectionObserver(entries => {
    filtersStuck.value = !entries[0].isIntersecting
  }, { rootMargin: '0px 0px 0px 0px', threshold: 0 })
  if (filterSentinel.value) stuckObserver.observe(filterSentinel.value)
})

onBeforeUnmount(() => {
  stuckObserver?.disconnect()
  stuckObserver = null
})
</script>

<template>
  <div class="destinations-page">
    <header class="topbar destinations-page__top">
      <h1 class="topbar__title">{{ t('destinations.title') }}</h1>
    </header>

    <main class="destinations-page__body">
      <p class="destinations-page__subtitle">{{ t('destinations.subtitle') }}</p>
      <div ref="filterSentinel" class="destinations-page__sentinel" aria-hidden="true"></div>
      <DestinationFilters
        class="destinations-page__filters"
        :class="{ 'destinations-page__filters--stuck': filtersStuck }"
        :state="filterState"
        :matched-count="matchedRecords.length"
        storage-key="destinations"
        :show-sort="false"
        :hide-head="searchHidden"
        :search-placeholder="t('destinations.searchCityPlaceholder')"
        show-search
        @update:state="onFilterUpdate"
        @clear="resetFilters"
      />

      <section v-if="visibleCities.length" class="destinations-page__list" :aria-label="t('destinations.title')">
        <article
          v-for="(city, index) in visibleCities"
          :key="city.key"
          :data-city="city.key"
          class="destinations-city"
          :class="{ 'destinations-city--open': expandedCity === city.key, 'destinations-city--empty': city.matchedCount === 0 }"
        >
          <button
            :id="`city-toggle-${city.key}`"
            type="button"
            class="destinations-city__toggle"
            :disabled="city.matchedCount === 0"
            :aria-expanded="expandedCity === city.key"
            :aria-controls="`city-panel-${city.key}`"
            :aria-label="`${expandedCity === city.key ? t('destinations.collapse') : t('destinations.expand')} ${city.name}`"
            @click="toggleCity(city.key)"
          >
            <CityLogo class="destinations-city__logo" :slug="city.key" :name="city.name" :loading="index === 0 ? 'eager' : 'lazy'" />
            <span class="destinations-city__copy">
              <strong>{{ city.name }}</strong>
              <span>{{ city.desc }}</span>
            </span>
            <span class="destinations-city__count">
              <span v-if="city.matchedCount === 0">{{ t('destinations.noCategoryRecords') }}</span>
              <span v-else-if="hasFilters">{{ t('destinations.cityMatchCount', { n: city.matchedCount, total: city.totalCount }) }}</span>
              <span v-else>{{ t('destinations.cityTotalCount', { n: city.totalCount }) }}</span>
            </span>
            <svg class="destinations-city__arrow" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
          </button>

          <div
            :id="`city-panel-${city.key}`"
            class="destinations-city__accordion"
            role="region"
            :aria-labelledby="`city-toggle-${city.key}`"
            :aria-hidden="expandedCity !== city.key"
            :inert="expandedCity !== city.key"
          >
            <div class="destinations-city__inner">
              <div class="destinations-districtgrid">
                <template v-for="node in city.districtNodes" :key="node.slug">
                  <button
                    v-if="isDistrictGroup(node)"
                    type="button"
                    class="destinations-district destinations-district--group"
                    :class="{ 'destinations-district--empty': node.matchedCount === 0 }"
                    data-district="urban"
                    :data-matched="node.matchedCount"
                    @click="openUrban(city.key)"
                  >
                    <span class="destinations-district__name">
                      <span class="destinations-district__main">
                        <ScenicTypeIcon :category="node.summary.category" />
                        <span>{{ districtName(city.key, node) }}</span>
                      </span>
                      <small class="destinations-district__subtitle">{{ node.children.map(child => shortDistrictName(city.key, child)).join(' · ') }}</small>
                      <small v-if="node.matchedCount === 0" class="destinations-district__empty">{{ t('destinations.noCategoryRecords') }}</small>
                    </span>
                    <span class="destinations-district__count">{{ t('destinations.districtScenicCount', { n: hasFilters ? node.matchedCount : node.totalCount }) }}</span>
                    <svg class="destinations-district__arrow" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
                  </button>
                  <button
                    v-else
                    type="button"
                    class="destinations-district"
                    :class="{ 'destinations-district--wide': node.zh.length >= 7, 'destinations-district--empty': node.matchedCount === 0 }"
                    :data-district="node.slug"
                    :data-matched="node.matchedCount"
                    :disabled="node.matchedCount === 0"
                    @click="openDistrict(city.key, node)"
                  >
                    <span class="destinations-district__name">
                      <span class="destinations-district__main">
                        <ScenicTypeIcon :category="node.summary.category" />
                        <span>{{ districtName(city.key, node) }}<small v-if="showsOriginal" class="destinations-district__original">{{ t('destinations.original') }}</small></span>
                      </span>
                      <small v-if="node.matchedCount === 0" class="destinations-district__empty">{{ t('destinations.noCategoryRecords') }}</small>
                    </span>
                    <span class="destinations-district__count">{{ t('destinations.districtScenicCount', { n: hasFilters ? node.matchedCount : node.totalCount }) }}</span>
                    <svg class="destinations-district__arrow" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
                  </button>
                </template>
              </div>
              <p v-if="!city.districtsComplete" class="destinations-city__pending">{{ t('destinations.districtsPending') }}</p>
            </div>
          </div>
        </article>
      </section>

      <section v-else class="destinations-page__empty" :aria-label="isSearching ? t('destinations.searchEmpty') : t('destinations.filterEmpty')">
        <p>{{ isSearching ? t('destinations.searchEmpty') : t('destinations.filterEmpty') }}</p>
        <button v-if="isSearching" type="button" class="btn btn--primary" @click="clearSearch">{{ t('destinations.clearSearch') }}</button>
        <button v-else-if="hasFilters" type="button" class="btn btn--primary" @click="resetFilters">{{ t('destinations.filterClear') }}</button>
      </section>
    </main>
  </div>
</template>

<style scoped>
.destinations-page { min-height: 100vh; padding-bottom: calc(60px + env(safe-area-inset-bottom) + 20px); overflow-x: clip; background: var(--mini-bg); }
.destinations-page__top { position: relative; z-index: 50; background: var(--mini-bg); border-bottom-color: var(--mini-line); }
.destinations-page__body { max-width: var(--app-max); margin: 0 auto; padding: 14px 14px 0; }
.destinations-page__subtitle { margin: 0 2px 10px; color: var(--text-3); font-size: 13px; line-height: 1.6; }
.destinations-page__filters { position: sticky; z-index: 40; top: 0; margin-bottom: 10px; padding-top: 8px; transition: box-shadow 200ms var(--mini-ease-out); }
/* 吸顶时极淡的底部阴影做层次分隔 */
.destinations-page__filters--stuck { box-shadow: 0 2px 8px rgba(31, 45, 61, 0.08); }
.destinations-page__sentinel { height: 1px; margin-bottom: -1px; }
.destinations-page__list { overflow: hidden; border: 1px solid var(--mini-line); border-radius: var(--mini-radius-md); background: var(--mini-surface); box-shadow: var(--mini-shadow-1); }
.destinations-city { min-width: 0; }
.destinations-city__toggle { display: flex; align-items: center; gap: 10px; width: 100%; min-height: 88px; padding: 12px; border: 0; background: var(--mini-surface); color: var(--mini-text); text-align: left; cursor: pointer; }
.destinations-city:not(:last-child) .destinations-city__toggle { border-bottom: 1px solid var(--mini-line-soft); }
.destinations-city__logo { border-radius: 12px; }
.destinations-city__copy { display: flex; flex: 1; min-width: 0; flex-direction: column; gap: 4px; }
.destinations-city__copy strong { overflow: hidden; color: var(--mini-text); font-size: 14px; font-weight: 600; line-height: 20px; white-space: nowrap; text-overflow: ellipsis; }
.destinations-city__copy > span { overflow: hidden; color: var(--text-3); font-size: 11px; line-height: 16px; white-space: nowrap; text-overflow: ellipsis; }
.destinations-city__count { flex: none; max-width: 116px; color: var(--text-3); font-size: 11px; font-weight: 600; line-height: 16px; text-align: right; white-space: normal; font-variant-numeric: tabular-nums; }
.destinations-city__arrow { flex: none; width: 20px; height: 20px; color: var(--text-3); transition: transform var(--mini-dur-med) var(--mini-ease-out); }
.destinations-city--open .destinations-city__arrow { transform: rotate(180deg); color: var(--mini-primary-deep); }
.destinations-city__toggle:disabled { background: var(--mini-bg); cursor: not-allowed; }
.destinations-city--empty .destinations-city__copy,
.destinations-city--empty .destinations-city__count,
.destinations-city--empty .destinations-city__arrow { opacity: 0.58; }
.destinations-city--empty :deep(.city-logo) { opacity: 0.55; }
.destinations-city__accordion { display: grid; grid-template-rows: 0fr; opacity: 0; visibility: hidden; transition: grid-template-rows var(--mini-dur-med) var(--mini-ease-out), opacity var(--mini-dur-med) var(--mini-ease-out), visibility 0s linear var(--mini-dur-med); }
.destinations-city--open .destinations-city__accordion { grid-template-rows: 1fr; opacity: 1; visibility: visible; transition: grid-template-rows var(--mini-dur-med) var(--mini-ease-out), opacity var(--mini-dur-med) var(--mini-ease-out), visibility 0s; }
.destinations-city__inner { min-height: 0; overflow: hidden; }
.destinations-districtgrid { display: grid; grid-template-columns: 1fr; gap: 8px; padding: 12px; border-bottom: 1px solid var(--mini-line-soft); background: var(--mini-bg); }
.destinations-district { display: flex; align-items: center; justify-content: space-between; gap: 6px; min-width: 0; min-height: 44px; padding: 6px 9px; border: 1px solid var(--mini-line); border-radius: 10px; background: var(--mini-surface); color: var(--mini-text); cursor: pointer; }
.destinations-district--wide { grid-column: 1 / -1; }
.destinations-district__name { display: flex; flex: 1; min-width: 0; flex-direction: column; gap: 2px; overflow: hidden; }
.destinations-district__main { display: flex; align-items: center; gap: 6px; min-width: 0; }
.destinations-district__main > span { min-width: 0; overflow: hidden; font-size: 14px; line-height: 20px; white-space: nowrap; text-overflow: ellipsis; }
.destinations-district__original { margin-left: 4px; color: var(--text-3); font-size: 8px; font-weight: 500; }
.destinations-district__empty { overflow: hidden; color: var(--text-3); font-size: 10px; line-height: 14px; white-space: nowrap; text-overflow: ellipsis; }
.destinations-district__subtitle { overflow: hidden; color: var(--text-3); font-size: 10px; line-height: 14px; white-space: nowrap; text-overflow: ellipsis; }
.destinations-district--group { grid-column: 1 / -1; }
.destinations-district__count { flex: none; color: var(--text-3); font-size: 10px; line-height: 16px; font-variant-numeric: tabular-nums; white-space: nowrap; }
.destinations-district__arrow { flex: none; width: 14px; height: 14px; color: var(--text-3); }
.destinations-district:disabled { background: var(--mini-bg); color: var(--text-3); cursor: not-allowed; }
.destinations-district:disabled .destinations-district__main,
.destinations-district:disabled .destinations-district__count,
.destinations-district:disabled .destinations-district__arrow { opacity: 0.62; }
.destinations-city__pending { min-height: 40px; padding: 11px 14px; background: var(--mini-bg); color: var(--text-3); font-size: 12px; line-height: 18px; }
.destinations-city--open .destinations-city__toggle { background: var(--mini-primary-soft); }
.destinations-page__empty { display: flex; align-items: center; flex-direction: column; gap: 16px; padding: 52px 16px; border: 1px solid var(--mini-line); border-radius: var(--mini-radius-md); background: var(--mini-surface); text-align: center; }
.destinations-page__empty p { color: var(--text-3); font-size: 13px; line-height: 1.6; }
.destinations-page__empty .btn--primary { min-width: 132px; background: var(--mini-primary-deep); color: #ffffff; box-shadow: none; }
:global(html[lang='en'] .destinations-districtgrid) { grid-template-columns: 1fr; }
:global(html[lang='vi-VN'] .destinations-district__main > span) { font-size: 13px; }
:global(html[lang='th-TH'] .destinations-district__main > span) { font-size: 13px; }
@media (min-width: 480px) {
  .destinations-districtgrid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 400px) {
  .destinations-city__toggle { gap: 8px; }
  .destinations-city__count { max-width: 96px; font-size: 10px; }
}
@media (hover: hover) and (pointer: fine) {
  .destinations-city__toggle:hover:not(:disabled) { background: var(--mini-primary-soft); }
  .destinations-district:hover:not(:disabled) { border-color: var(--mini-primary); background: var(--mini-primary-soft); }
}
.destinations-city__toggle:focus-visible,
.destinations-district:focus-visible { outline-color: var(--mini-primary-deep); }
</style>
