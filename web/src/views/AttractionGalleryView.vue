<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import WaypointBar from '@/components/WaypointBar.vue'
import CityLogo from '@/components/CityLogo.vue'
import DestinationFilters from '@/components/DestinationFilters.vue'
import ScenicCategoryIcon from '@/components/ScenicCategoryIcon.vue'
import ScenicLevelBadge from '@/components/ScenicLevelBadge.vue'
import LodgingHint from '@/components/itinerary/LodgingHint.vue'
import { useWaypointStore } from '@/stores/waypoints'
import { categoryToSlug, getCategorySlug, type Slug } from '@/data/scenicCategory'
import { findDestination, getDistrictType, getUrbanDistrictNames, type District } from '@/data/destinations'
import { getScenicImage } from '@/data/scenicImages'
import { districtLabel, scenicName, scenicOpenHours, scenicTicket } from '@/data/scenic-i18n/fields'
import type { Locale } from '@/api/types'
import {
  dedupeScenicRecords,
  getScenicDistrictSlug,
  getScenicId,
  scenicByCity,
  type ScenicRecord
} from '@/data/scenic'
import {
  applyScenicFilters,
  hasActiveFilters,
  useScenicFilters,
  useVisitedSpots,
  type ScenicFilterState
} from '@/composables/scenicFilters'

const levelOrder: ScenicRecord['level'][] = ['5A', '4A', '3A', '2A', '未评级', '未知']
const route = useRoute()
const router = useRouter()
const { locale, t } = useI18n()
const waypoints = useWaypointStore()
const city = computed(() => findDestination(route.params.city as string | undefined))
const queryDistrict = computed(() => String(route.query.district ?? ''))
const districtParam = computed(() => String(route.params.district ?? ''))
const isUrbanAggregate = computed(() => districtParam.value === 'urban')
/* 住宿区域建议上下文：桂林市区（城市级/市区聚合）→ guilin；阳朔县 → yangshuo；其余无 */
const lodgingContextKey = computed<'guilin' | 'yangshuo' | null>(() => {
  if (!city.value) return null
  if (city.value.key === 'guilin') {
    if (isUrbanAggregate.value) return 'guilin'
    if (!districtParam.value) return 'guilin'
    if (district.value?.zh === '阳朔县') return 'yangshuo'
  }
  return null
})
const district = computed<District | undefined>(() => isUrbanAggregate.value
  ? { slug: 'urban', zh: '市区', en: 'Urban core', districtType: 'urban' }
  : city.value?.districts.find(item => item.slug === districtParam.value)
    ?? (queryDistrict.value ? { slug: queryDistrict.value, zh: queryDistrict.value, en: queryDistrict.value, districtType: getDistrictType(city.value?.key, queryDistrict.value) ?? 'county' } : undefined))
const querySpot = computed(() => String(route.query.spot ?? ''))
const records = computed(() => city.value ? dedupeScenicRecords(scenicByCity[city.value.key] ?? []) : [])
const urbanDistrictNames = computed(() => new Set(getUrbanDistrictNames(city.value?.key)))
const scopedRecords = computed(() => isUrbanAggregate.value
  ? records.value.filter(record => urbanDistrictNames.value.has(record.district))
  : records.value)
// 筛选按城市隔离存储（sessionStorage），进入新城市不继承上一级的筛选条件
const cityKeyRef = computed(() => city.value?.key ?? route.params.city as string ?? '')
const { state: filterState, reset: resetFilters } = useScenicFilters(cityKeyRef)
const { isVisited } = useVisitedSpots(cityKeyRef)
const hasFilters = computed(() => hasActiveFilters(filterState.value))
const cityName = computed(() => city.value ? t(`dest.${city.value.key}.name`) : String(route.params.city ?? ''))
function districtText(item: { zh: string; en?: string }) {
  if (item.zh === '市区') return t('destinations.urban')
  return districtLabel(locale.value as Locale, city.value?.key ?? '', item.zh, item.en)
}
function displayName(record: ScenicRecord) {
  return scenicName(getScenicId(record), locale.value as Locale, record.name)
}
function displayFacts(record: ScenicRecord) {
  const id = getScenicId(record)
  const l = locale.value as Locale
  return [
    scenicTicket(id, l, record.ticket),
    scenicOpenHours(id, l, record.open_hours)
  ].filter(Boolean).join(' · ')
}
function districtNameOf(zh: string) {
  return districtLabel(locale.value as Locale, city.value?.key ?? '', zh)
}
const districtName = computed(() => district.value ? districtText(district.value) : '')
const pageTitle = computed(() => isUrbanAggregate.value
  ? t('scenic.cityUrbanTitle', { city: cityName.value })
  : district.value ? `${cityName.value} · ${districtName.value}` : cityName)
const summaryCity = computed(() => cityName.value)
const showsOriginal = computed(() => locale.value === 'vi-VN' || locale.value === 'th-TH')
const routeDistrict = computed(() => district.value?.zh ?? '')
const selectedDistrict = ref(routeDistrict.value)
const chipRail = ref<HTMLElement | null>(null)
const visibleCount = ref(20)
const otherExpanded = ref(false)

const districts = computed<District[]>(() => {
  const items = new Map<string, District>()
  for (const item of city.value?.districts ?? []) items.set(item.slug, item)
  for (const name of records.value.map(record => record.district).filter(Boolean)) {
    if (![...items.values()].some(item => item.zh === name)) {
      const slug = getScenicDistrictSlug(records.value.find(record => record.district === name)!)
      items.set(slug, { slug, zh: name, en: name, districtType: getDistrictType(city.value?.key, name) ?? 'county' })
    }
  }
  return [...items.values()].sort((a, b) => a.zh.localeCompare(b.zh, 'zh-CN'))
})

const districtOptions = computed(() => {
  const rows = districts.value.map(item => {
    const districtRecords = records.value.filter(record => record.district === item.zh)
    return {
      ...item,
      totalCount: districtRecords.length,
      matchedCount: applyScenicFilters(districtRecords, filterState.value, isVisited).length
    }
  })
  const urban = rows.filter(item => item.districtType === 'urban')
  const group = urban.length ? {
    slug: 'urban',
    zh: '市区',
    en: 'Urban core',
    districtType: 'urban' as const,
    totalCount: urban.reduce((sum, item) => sum + item.totalCount, 0),
    matchedCount: urban.reduce((sum, item) => sum + item.matchedCount, 0)
  } : null
  return [...(group ? [group] : []), ...rows.filter(item => item.districtType !== 'urban')]
})

const filterMatchedRecords = computed(() => applyScenicFilters(scopedRecords.value, filterState.value, isVisited))
const filteredRecords = computed(() => filterMatchedRecords.value
  .filter(record => !selectedDistrict.value
    || (selectedDistrict.value === '市区' ? urbanDistrictNames.value.has(record.district) : record.district === selectedDistrict.value))
  .sort((a, b) => {
    if (filterState.value.sort === 'name') {
      return a.name.localeCompare(b.name, 'zh-CN') || a.district.localeCompare(b.district, 'zh-CN')
    }
    const levelDiff = levelOrder.indexOf(a.level) - levelOrder.indexOf(b.level)
    if (levelDiff) return levelDiff
    const districtDiff = a.district.localeCompare(b.district, 'zh-CN')
    return districtDiff || a.name.localeCompare(b.name, 'zh-CN')
  }))

const levelGroups = computed(() => {
  const source = filteredRecords.value
  return [
    { key: '5A', items: source.filter(record => record.level === '5A') },
    { key: '4A', items: source.filter(record => record.level === '4A') },
    { key: '3A', items: source.filter(record => record.level === '3A') },
    { key: 'other', items: source.filter(record => !['5A', '4A', '3A'].includes(record.level)) }
  ].filter(group => group.items.length)
})

const visibleGroups = computed(() => {
  // 名称排序：平铺单组，无等级分栏头
  if (filterState.value.sort === 'name') {
    const items = filteredRecords.value
    if (!items.length) return []
    const visible = isUrbanAggregate.value ? items : items.slice(0, Math.max(20, visibleCount.value))
    return [{ key: 'name', items, visible }]
  }
  if (isUrbanAggregate.value) return levelGroups.value.map(group => ({ ...group, visible: group.items }))
  let remaining = filteredRecords.value.length > 50 ? Math.max(20, visibleCount.value) : filteredRecords.value.length
  return levelGroups.value.map(group => {
    if (group.key === 'other') return { ...group, visible: otherExpanded.value ? group.items : [] }
    const visible = group.items.slice(0, remaining)
    remaining -= visible.length
    return { ...group, visible }
  })
})

const hasMore = computed(() => {
  if (isUrbanAggregate.value) return false
  if (filterState.value.sort === 'name') {
    const group = visibleGroups.value[0]
    return group ? group.visible.length < filteredRecords.value.length : false
  }
  return visibleGroups.value
    .filter(group => group.key !== 'other')
    .reduce((total, group) => total + group.visible.length, 0) < filteredRecords.value.filter(record => ['5A', '4A', '3A'].includes(record.level)).length
})
const summaryCount = computed(() => filteredRecords.value.length)
const visibleRows = computed(() => visibleGroups.value.flatMap(group => group.visible))
const firstRowKey = computed(() => visibleRows.value[0] ? recordKey(visibleRows.value[0]) : '')
const priorityRowKeys = computed(() => new Set(visibleRows.value.slice(0, 6).map(recordKey)))

function imageFor(record: ScenicRecord) {
  return getScenicImage(record.city, record.name)
}

function imageAlt(image?: { name: Record<string, string> }) {
  return image?.name[locale.value] ?? ''
}

watch(routeDistrict, value => {
  selectedDistrict.value = value
  visibleCount.value = 20
})

watch(selectedDistrict, async () => {
  visibleCount.value = 20
  await nextTick()
  chipRail.value?.querySelector<HTMLElement>('[aria-pressed="true"]')?.scrollIntoView({ block: 'nearest', inline: 'center' })
}, { immediate: true })

watch(filteredRecords, () => {
  visibleCount.value = 20
  otherExpanded.value = false
})

watch(querySpot, value => {
  const record = records.value.find(item => item.name === value)
  if (record && city.value) openDetail(record)
}, { immediate: true })

function groupTitle(key: string) {
  return t(`scenic.group${key === 'other' ? 'Other' : key}`)
}

const categoryLabelKeys: Record<Slug, string> = {
  shanshui: 'destinations.categoryNature',
  renwen: 'destinations.categoryHistory',
  leyuan: 'destinations.categoryTheme',
  hongse: 'destinations.categoryRed',
  gongye: 'destinations.categoryIndustry',
  xiangcun: 'destinations.categoryRural',
  qita: 'destinations.categoryOther'
}

function categoryLabel(category: string) {
  return t(categoryLabelKeys[getCategorySlug(category)])
}

function categoryIconState(category: string): 'idle' | 'disabled' {
  return categoryToSlug[category.trim()] ? 'idle' : 'disabled'
}

function recordKey(record: ScenicRecord) {
  return getScenicId(record)
}

function waypointFor(record: ScenicRecord) {
  return waypoints.fromRecord(record, city.value?.key ?? '')
}

function toggleWaypoint(record: ScenicRecord) {
  waypoints.toggle(waypointFor(record))
}

function toggleOther() {
  otherExpanded.value = !otherExpanded.value
}

function selectDistrict(value: string) {
  selectedDistrict.value = value
  visibleCount.value = 20
}

function onFilterUpdate(value: ScenicFilterState) {
  filterState.value = value
}

function openDetail(record: ScenicRecord) {
  if (!city.value) return
  void router.push({
    path: `/destinations/${city.value.key}/${getScenicDistrictSlug(record)}/${getScenicId(record)}`
  })
}

function loadMore() {
  visibleCount.value += 20
}

function goBack() {
  /* 有浏览器历史说明是从上级（目的地列表/城市页）下钻来的，
     router.back() 能回到真实来路——包括从搜索结果、足迹地图等入口进入的情况。
     深链直达（刷新/外部跳入）没有历史，才回退到固定父级。 */
  if (window.history.state && window.history.state.back != null) {
    router.back()
    return
  }
  if (!city.value) return
  void router.push(isUrbanAggregate.value || !district.value
    ? { path: '/destinations' }
    : { path: `/destinations/${city.value.key}` })
}

/* 筛选条吸顶检测：sentinel 滚出视口（扣除吸顶偏移）即处于吸顶态，加层次分隔阴影 */
const filterSentinel = ref<HTMLElement | null>(null)
const filtersStuck = ref(false)
let stuckObserver: IntersectionObserver | null = null

onMounted(() => {
  const headerRaw = getComputedStyle(document.documentElement).getPropertyValue('--header-h')
  const headerOffset = parseFloat(headerRaw) || 0
  stuckObserver = new IntersectionObserver(entries => {
    filtersStuck.value = !entries[0].isIntersecting
  }, { rootMargin: `-${headerOffset}px 0px 0px 0px`, threshold: 0 })
  if (filterSentinel.value) stuckObserver.observe(filterSentinel.value)
})

onBeforeUnmount(() => {
  stuckObserver?.disconnect()
  stuckObserver = null
})

/* 搜索行渐进收起：上滑每 1px 按比例显现/收起（无阈值布尔切换）；聚焦/有输入/顶部强制显示 */
const HEAD_RANGE = 64
const headOffset = ref(0)
const searchFieldFocused = ref(false)
let lastScrollY = window.scrollY

function onHeadScroll() {
  const y = window.scrollY
  const delta = y - lastScrollY
  lastScrollY = y
  if (y <= 4) {
    headOffset.value = 0
    return
  }
  if (searchFieldFocused.value || filterState.value.query.trim()) {
    headOffset.value = 0
    return
  }
  headOffset.value = Math.min(HEAD_RANGE, Math.max(0, headOffset.value + delta))
}

function onSearchFocusChange(event: FocusEvent) {
  const target = event.target as HTMLElement | null
  searchFieldFocused.value = Boolean(target?.closest('.sfilter__searchfield'))
}

watch([searchFieldFocused, () => filterState.value.query.trim()], ([focused, keyword]) => {
  if (focused || keyword) headOffset.value = 0
})

onMounted(() => {
  window.addEventListener('scroll', onHeadScroll, { passive: true })
  document.addEventListener('focusin', onSearchFocusChange)
  document.addEventListener('focusout', onSearchFocusChange)
})

onBeforeUnmount(() => {
  window.removeEventListener('scroll', onHeadScroll)
  document.removeEventListener('focusin', onSearchFocusChange)
  document.removeEventListener('focusout', onSearchFocusChange)
})
</script>

<template>
  <div class="attraction-page">
    <header class="topbar attraction-page__top">
      <button type="button" class="topbar__back" :aria-label="t('common.back')" @click="goBack">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m15 18-6-6 6-6" /></svg>
      </button>
      <h1 class="topbar__title attraction-page__title">
        <span>{{ pageTitle }}</span>
        <small v-if="showsOriginal && district" class="attraction-page__original">{{ t('destinations.original') }}</small>
      </h1>
    </header>

    <main class="attraction-page__body">
      <div ref="filterSentinel" class="attraction-page__sentinel" aria-hidden="true"></div>
      <DestinationFilters
        class="attraction-page__filters"
        :class="{ 'attraction-page__filters--stuck': filtersStuck }"
        :state="filterState"
        :matched-count="summaryCount"
        :storage-key="cityKeyRef"
        :head-offset="headOffset"
        show-search
        show-visit
        @update:state="onFilterUpdate"
        @clear="resetFilters"
      />

      <section class="attraction-page__summary" aria-labelledby="attraction-city-title">
        <div class="attraction-page__heading">
          <CityLogo v-if="city" :slug="city.key" :name="cityName" loading="eager" />
          <div class="attraction-page__headingtext">
            <h2 id="attraction-city-title">{{ summaryCity }}</h2>
            <span>{{ t('scenic.count', { n: summaryCount }) }}</span>
          </div>
        </div>
        <div ref="chipRail" v-if="!isUrbanAggregate && districtOptions.length" class="attraction-page__chips" role="group" :aria-label="t('scenic.filterLabel')">
          <button type="button" class="attraction-page__chip" :class="{ 'attraction-page__chip--on': !selectedDistrict }" :aria-pressed="!selectedDistrict" @click="selectDistrict('')">
            <span>{{ t('scenic.all') }}</span><small>{{ filterMatchedRecords.length }}</small>
          </button>
          <button
            v-for="item in districtOptions"
            :key="item.slug"
            type="button"
            class="attraction-page__chip"
            :class="{ 'attraction-page__chip--on': item.slug === 'urban' ? district?.districtType === 'urban' : selectedDistrict === item.zh }"
            :disabled="item.matchedCount === 0"
            :aria-pressed="item.slug === 'urban' ? district?.districtType === 'urban' : selectedDistrict === item.zh"
            :aria-label="`${districtText(item)}, ${item.matchedCount}`"
            @click="selectDistrict(item.slug === 'urban' ? '市区' : item.zh)"
          >
            <span>{{ districtText(item) }}<small v-if="showsOriginal" class="attraction-page__originalchip">{{ t('destinations.original') }}</small></span><small>{{ item.matchedCount }}</small>
          </button>
        </div>
      </section>

      <!-- 住宿区域建议（信息层）：桂林市区（城市级）或阳朔县（区县级）显示 -->
      <LodgingHint
        v-if="lodgingContextKey"
        class="attraction-page__lodging"
        :city-key="lodgingContextKey"
      />

      <div v-if="visibleGroups.length" class="attraction-page__list">
        <section v-for="group in visibleGroups" :key="group.key" class="scenic-group">
          <button v-if="group.key === 'other' && !isUrbanAggregate" type="button" class="scenic-group__head scenic-group__head--button" :aria-expanded="otherExpanded" @click="toggleOther">
            <span>{{ groupTitle(group.key) }}</span>
            <span class="scenic-group__count">{{ group.items.length }}</span>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
          </button>
          <div v-else-if="group.key !== 'name'" class="scenic-group__head">
            <span>{{ groupTitle(group.key) }}</span>
            <span class="scenic-group__count">{{ group.items.length }}</span>
          </div>
          <div v-if="group.key !== 'other' || isUrbanAggregate || otherExpanded" class="scenic-group__items">
            <div
              v-for="record in group.visible"
              :key="recordKey(record)"
              class="scenic-item"
              :class="{ 'scenic-item--selected': waypoints.isSelected(waypointFor(record)), 'scenic-item--in': waypoints.isInItinerary(waypointFor(record)) }"
            >
              <button
                type="button"
                class="scenic-item__check"
                :class="{ 'scenic-item__check--on': waypoints.isSelected(waypointFor(record)) || waypoints.isInItinerary(waypointFor(record)) }"
                :disabled="waypoints.isDisabled(waypointFor(record))"
                :aria-pressed="waypoints.isSelected(waypointFor(record)) || waypoints.isInItinerary(waypointFor(record))"
                :aria-label="`${displayName(record)}, ${waypoints.isInItinerary(waypointFor(record)) ? t('waypoints.inItinerary') : t('waypoints.select')}`"
                @click="toggleWaypoint(record)"
              >
                <span class="scenic-item__box" aria-hidden="true">
                  <svg v-if="waypoints.isSelected(waypointFor(record)) || waypoints.isInItinerary(waypointFor(record))" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 4 4L19 6" /></svg>
                </span>
              </button>
              <button type="button" class="scenic-item__content" @click="openDetail(record)">
                <picture v-if="imageFor(record)" class="scenic-item__thumb">
                  <source type="image/webp" :srcset="imageFor(record)?.thumb.webp" />
                  <img
                    :src="imageFor(record)?.thumb.jpg"
                    :alt="imageAlt(imageFor(record))"
                    width="56"
                    height="56"
                    :loading="priorityRowKeys.has(recordKey(record)) ? 'eager' : 'lazy'"
                    :fetchpriority="firstRowKey === recordKey(record) ? 'high' : undefined"
                    decoding="async"
                  >
                </picture>
                <span v-else class="scenic-item__thumb scenic-item__thumb--placeholder" aria-hidden="true">
                  <ScenicCategoryIcon :slug="getCategorySlug(record.category)" :size="24" :state="categoryIconState(record.category)" />
                </span>
                <span class="scenic-item__copy">
                  <span class="scenic-item__titleline">
                    <span class="scenic-item__name">{{ displayName(record) }}</span>
                  </span>
                  <span v-if="waypoints.isInItinerary(waypointFor(record))" class="scenic-item__in">{{ t('waypoints.inItinerary') }}</span>
                  <span v-if="record.ticket || record.open_hours" class="scenic-item__detail">{{ displayFacts(record) }}</span>
                </span>
                <span class="scenic-item__side">
                  <ScenicLevelBadge :level="record.level" />
                  <span class="scenic-item__meta">
                    <ScenicCategoryIcon :slug="getCategorySlug(record.category)" :size="16" :state="categoryIconState(record.category)" />
                    <span>{{ [districtNameOf(record.district), categoryLabel(record.category)].filter(Boolean).join(' · ') }}</span>
                  </span>
                </span>
              </button>
            </div>
          </div>
        </section>
      </div>
      <div v-else class="attraction-page__emptystate">
        <p>{{ hasFilters ? t('destinations.filterEmpty') : t('scenic.empty') }}</p>
        <button v-if="hasFilters" type="button" class="btn btn--primary" @click="resetFilters">{{ t('destinations.filterClear') }}</button>
      </div>
      <button v-if="hasMore" type="button" class="btn btn--ghost attraction-page__more" @click="loadMore">{{ t('scenic.loadMore') }}</button>
    </main>

    <WaypointBar />
  </div>
</template>

<style scoped>
.attraction-page { min-height: 100vh; padding-bottom: calc(var(--tabbar-h) + env(safe-area-inset-bottom)); overflow-x: clip; background: var(--mini-bg); }
.attraction-page__top { gap: 8px; background: var(--mini-bg); border-bottom-color: var(--mini-line); }
.attraction-page__title { display: flex; align-items: center; gap: 5px; overflow: visible; font-size: 16px; line-height: 1.3; white-space: normal; overflow-wrap: anywhere; }
.attraction-page__original { flex: none; color: var(--text-3); font-size: 8px; font-weight: 500; }
.attraction-page__body { max-width: var(--app-max); margin: 0 auto; padding: 0 14px 16px; }
.attraction-page__filters { position: sticky; z-index: 40; top: var(--header-h); margin: 0 -14px 10px; padding: 8px 14px 0; transition: box-shadow 200ms var(--mini-ease-out); }
/* 吸顶时极淡的底部阴影做层次分隔 */
.attraction-page__filters--stuck { box-shadow: 0 2px 8px rgba(31, 45, 61, 0.08); }
.attraction-page__sentinel { height: 1px; margin-bottom: -1px; }
.attraction-page__summary { min-width: 0; }
.attraction-page__lodging { display: inline-block; margin-bottom: 10px; }
.attraction-page__heading { display: flex; align-items: center; gap: 12px; }
.attraction-page__headingtext { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; flex: 1; min-width: 0; }
.attraction-page__heading h2 { min-width: 0; overflow: hidden; color: var(--mini-text); font-size: 20px; font-weight: 800; line-height: 1.3; white-space: nowrap; text-overflow: ellipsis; }
.attraction-page__headingtext > span { flex: none; color: var(--text-3); font-size: 12px; white-space: nowrap; }
.attraction-page__chips { display: flex; gap: 12px; margin: 12px -14px 0; padding: 0 14px 6px; overflow-x: auto; overscroll-behavior-x: contain; scrollbar-width: none; }
.attraction-page__chips::-webkit-scrollbar { display: none; }
.attraction-page__chip { position: relative; display: inline-flex; align-items: center; justify-content: center; flex: none; gap: 6px; min-height: 32px; padding: 7px 11px; border: 1px solid var(--mini-line); border-radius: 999px; background: var(--mini-surface); color: var(--text-3); font-size: 12px; font-weight: 500; line-height: 16px; white-space: nowrap; cursor: pointer; }
.attraction-page__chip::after { content: ''; position: absolute; inset: -6px -3px; }
.attraction-page__chip > small { color: var(--text-3); font-size: 10px; font-weight: 700; font-variant-numeric: tabular-nums; }
.attraction-page__chip--on { border-color: var(--mini-primary-deep); background: var(--mini-primary-deep); color: #ffffff; font-weight: 700; }
.attraction-page__chip--on > small { color: #ffffff; }
.attraction-page__chip:disabled { background: var(--mini-bg); color: var(--text-3); opacity: 0.58; cursor: not-allowed; }
.attraction-page__originalchip { margin-left: 3px; font-size: 8px; font-weight: 500; }
.attraction-page__list { display: flex; flex-direction: column; margin-top: 10px; overflow: hidden; border: 1px solid var(--mini-line); border-radius: var(--mini-radius-md); background: var(--mini-surface); }
.scenic-group + .scenic-group { border-top: 1px solid var(--mini-line); }
.scenic-group__head { display: flex; align-items: center; gap: 8px; min-height: 40px; padding: 0 12px; background: var(--mini-bg); color: var(--mini-primary-deep); font-size: 12px; font-weight: 600; line-height: 18px; }
.scenic-group__head--button { width: 100%; min-height: 44px; border: 0; text-align: left; cursor: pointer; }
.scenic-group__count { margin-left: auto; color: var(--text-3); font-size: 11px; font-weight: 500; }
.scenic-group__head svg { width: 16px; height: 16px; color: var(--text-3); transition: transform var(--mini-dur-med) var(--mini-ease-out); }
.scenic-group__head--button[aria-expanded='true'] svg { transform: rotate(180deg); }
.scenic-group__items { display: flex; flex-direction: column; }
.scenic-item { display: flex; align-items: stretch; width: 100%; min-height: 92px; border: 1px solid transparent; border-bottom: 1px solid var(--mini-line-soft); background: var(--mini-surface); color: var(--mini-text); }
.scenic-item:last-child { border-bottom: 0; }
.scenic-item--selected { border-color: #1467e6; }
.scenic-item__check { display: grid; place-items: center; flex: 0 0 44px; width: 44px; min-height: 44px; padding: 0; border: 0; background: transparent; color: #ffffff; cursor: pointer; }
.scenic-item__check:disabled { cursor: not-allowed; }
.scenic-item__check:disabled:not(.scenic-item__check--on) { opacity: 0.4; }
.scenic-item__box { display: grid; place-items: center; width: 22px; height: 22px; border: 1.5px solid var(--line-strong); border-radius: 6px; background: var(--mini-surface); }
.scenic-item__box svg { width: 15px; height: 15px; }
.scenic-item__check--on .scenic-item__box { border-color: #1467e6; background: #1467e6; }
.scenic-item__content { display: flex; flex: 1; align-items: center; gap: 10px; min-width: 0; padding: 13px 12px 13px 0; border: 0; background: transparent; color: var(--mini-text); text-align: left; cursor: pointer; }
.scenic-item__thumb { display: grid; place-items: center; flex: none; width: 56px; height: 56px; margin: 0; overflow: hidden; border-radius: 8px; background: var(--mini-primary-soft); color: var(--mini-primary-deep); }
.scenic-item__thumb img { display: block; width: 100%; height: 100%; object-fit: cover; }
.scenic-item__thumb--placeholder { background: var(--mini-bg); }
.scenic-item__copy { display: flex; flex: 1; min-width: 0; flex-direction: column; gap: 4px; }
.scenic-item__titleline { display: flex; align-items: flex-start; gap: 6px; min-width: 0; }
.scenic-item__name { display: -webkit-box; flex: 1; min-width: 0; overflow: hidden; color: var(--mini-text); font-size: 15px; font-weight: 600; line-height: 21px; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.scenic-item__side { display: flex; flex: 0 1 60%; align-items: center; justify-content: flex-end; gap: 6px; min-width: 0; }
.scenic-item__in { flex: none; color: var(--mini-primary-deep); font-size: 10px; font-weight: 700; white-space: nowrap; }
.scenic-item__meta { display: inline-flex; align-items: center; gap: 6px; min-width: 0; max-width: 100%; color: var(--text-3); font-size: 12px; line-height: 17px; white-space: nowrap; }
.scenic-item__meta > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.scenic-item__meta .scenic-category-icon { transform: translateY(1px); }
.scenic-item__detail { overflow: hidden; color: var(--text-3); font-size: 12px; line-height: 17px; white-space: nowrap; text-overflow: ellipsis; }
.attraction-page__emptystate { display: flex; align-items: center; flex-direction: column; gap: 16px; margin-top: 10px; padding: 48px 16px; border: 1px solid var(--mini-line); border-radius: var(--mini-radius-md); background: var(--mini-surface); text-align: center; }
.attraction-page__emptystate p { color: var(--text-3); font-size: 13px; line-height: 1.6; }
.attraction-page__emptystate .btn--primary { min-width: 132px; background: var(--mini-primary-deep); color: #ffffff; box-shadow: none; }
.attraction-page__more { width: 100%; margin-top: 14px; border-color: var(--mini-line); color: var(--mini-text); }
.attraction-page__chip:focus-visible,
.scenic-group__head--button:focus-visible,
.scenic-item__check:focus-visible,
.scenic-item__content:focus-visible { outline-color: #1467e6; }
@media (hover: hover) and (pointer: fine) {
  .attraction-page__chip:hover:not(:disabled) { border-color: var(--mini-primary); color: var(--mini-primary-deep); }
  .attraction-page__chip--on:hover { background: var(--mini-primary-deep); color: #ffffff; }
  .scenic-item:hover { background: var(--mini-primary-soft); }
}
</style>
