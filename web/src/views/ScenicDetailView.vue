<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { Popup as VanPopup } from 'vant'
import Icon from '@/components/Icon.vue'
import ScenicCategoryIcon from '@/components/ScenicCategoryIcon.vue'
import ScenicLevelBadge from '@/components/ScenicLevelBadge.vue'
import ScenicReviewSection from '@/components/ScenicReviewSection.vue'
import FeedbackSheet from '@/components/FeedbackSheet.vue'
import { findDestination } from '@/data/destinations'
import { findScenicRecord } from '@/data/scenic'
import { getCategorySlug, categoryToSlug, type Slug } from '@/data/scenicCategory'
import { getScenicImage } from '@/data/scenicImages'
import { getScenicDetail, type ScenicDetailImage } from '@/data/scenic-details'
import { getScenicBooking } from '@/data/scenic-booking'
import { getScenicIntro, introLocaleOf } from '@/data/scenic-i18n'
import { districtLabel, scenicAddress, scenicName, scenicOpenHours, scenicTicket, sourceLabel } from '@/data/scenic-i18n/fields'
import type { Locale } from '@/api/types'
import { amapMapUri, googleMapsUri, type MapLinkTarget } from '@/utils/mapLink'
import { fxFromCny, firstPriceCny } from '@/utils/currency'
import { openStatusOf, nowMinutes } from '@/utils/openHours'
import { useWaypointStore } from '@/stores/waypoints'
import { useUiStore } from '@/stores/ui'

const route = useRoute()
const router = useRouter()
const { locale, t } = useI18n()
const waypoints = useWaypointStore()
const ui = useUiStore()
const showGallery = ref(false)
const activeImage = ref<ScenicDetailImage | null>(null)
const showFeedback = ref(false)

const city = computed(() => findDestination(route.params.city as string | undefined))
const record = computed(() => findScenicRecord(String(route.params.city ?? ''), String(route.params.district ?? ''), String(route.params.scenicId ?? '')))
const district = computed(() => city.value?.districts.find(item => item.slug === route.params.district))
const scenicId = computed(() => String(route.params.scenicId ?? ''))
const detail = computed(() => getScenicDetail(scenicId.value))
const recordName = computed(() => record.value ? scenicName(scenicId.value, locale.value as Locale, record.value.name) : '')
const image = computed(() => record.value ? getScenicImage(record.value.city, record.value.name) : undefined)
const heroImage = computed(() => image.value?.hero
  ? { webp: image.value.hero.webp, jpg: image.value.hero.jpg }
  : detail.value?.images[0])
const cityName = computed(() => city.value ? t(`dest.${city.value.key}.name`) : String(route.params.city ?? ''))
const districtName = computed(() => {
  if (!district.value) return ''
  if (district.value.zh === '市区') return t('destinations.urban')
  return districtLabel(locale.value as Locale, city.value?.key ?? '', district.value.zh, district.value.en)
})
const waypoint = computed(() => record.value && city.value ? waypoints.fromRecord(record.value, city.value.key) : undefined)
const inItinerary = computed(() => !!waypoint.value && waypoints.isInItinerary(waypoint.value))
const parentPath = computed(() => `/destinations/${route.params.city}/${route.params.district}`)
const parentLabel = computed(() => districtName.value ? t('scenicDetail.backDistrict', { name: districtName.value }) : t('scenicDetail.backCity', { name: cityName.value }))

const breadcrumbs = computed(() => {
  const items = [
    { label: t('scenicDetail.guangxi'), path: '/destinations' },
    { label: cityName.value, path: `/destinations/${route.params.city}` }
  ]
  if (district.value?.districtType === 'urban') items.push({ label: t('destinations.urban'), path: `/destinations/${route.params.city}/urban` })
  if (districtName.value) items.push({ label: districtName.value, path: parentPath.value })
  items.push({ label: recordName.value, path: '' })
  return items
})

const gallery = computed<ScenicDetailImage[]>(() => {
  const items = [...(detail.value?.images ?? [])]
  if (image.value?.hero && !items.some(item => item.jpg === image.value?.hero?.jpg)) {
    items.unshift({ webp: image.value.hero.webp, jpg: image.value.hero.jpg, source: t('scenic.imageSource') })
  }
  return items
})

const introSource = computed(() => ({
  raw: detail.value?.source.name ?? record.value?.source_name ?? '',
  name: sourceLabel(detail.value?.source.name ?? record.value?.source_name ?? '', locale.value as Locale),
  capturedAt: detail.value?.source.capturedAt ?? t('scenicDetail.dateUnavailable')
}))
const basicSource = computed(() => {
  const basic = detail.value?.basicSource
  if (!basic) return introSource.value
  return {
    raw: basic.name,
    name: sourceLabel(basic.name, locale.value as Locale),
    capturedAt: basic.capturedAt ?? t('scenicDetail.dateUnavailable')
  }
})

const openHoursRaw = computed(() => detail.value?.openHours || record.value?.open_hours || '')
const ticketRaw = computed(() => detail.value?.ticket || record.value?.ticket || '')
const addressRaw = computed(() => detail.value?.address || record.value?.address || '')
const openHoursValue = computed(() => scenicOpenHours(scenicId.value, locale.value as Locale, openHoursRaw.value))
const ticketValue = computed(() => scenicTicket(scenicId.value, locale.value as Locale, ticketRaw.value))
const addressValue = computed(() => scenicAddress(scenicId.value, locale.value as Locale, addressRaw.value))

function infoRow(label: string, hasValue: boolean, display: string, source: { name: string; capturedAt: string }) {
  return {
    label,
    value: hasValue ? display : t('scenicDetail.noOfficialData'),
    sourceName: hasValue ? source.name : '',
    capturedAt: hasValue ? source.capturedAt : ''
  }
}

const infoRows = computed(() => [
  infoRow(t('scenicDetail.openHours'), !!openHoursRaw.value, openHoursValue.value, basicSource.value),
  infoRow(t('scenicDetail.ticket'), !!ticketRaw.value, ticketValue.value, basicSource.value),
  infoRow(t('scenicDetail.address'), !!addressRaw.value, addressValue.value, introSource.value)
])

/* 票价就地换算（仅展示层）：从票价文本提取金额换算成本币估算；zh-CN / 无数字票价不显示 */
const ticketFx = computed(() => {
  const cny = firstPriceCny(ticketRaw.value)
  return cny ? fxFromCny(cny, locale.value as Locale) : null
})

/* 预约 / 提前购票卡：只读覆盖表（scenic-booking.ts），无可靠出处的景点不显示 */
const booking = computed(() => getScenicBooking(scenicId.value))

/* 开放状态徽标：只对可结构化的 HH:MM-HH:MM 给出 open/closed，其余显示「按景区公告」置灰 */
const openBadge = computed(() => openStatusOf(openHoursRaw.value, nowMinutes()))

const introLocale = computed(() => introLocaleOf(locale.value as 'zh-CN' | 'en' | 'vi-VN' | 'th-TH'))
const translatedIntro = ref('')
const showOriginalIntro = ref(false)

watch([introLocale, () => detail.value?.intro], async () => {
  translatedIntro.value = ''
  showOriginalIntro.value = false
  const target = introLocale.value
  if (!target || !detail.value?.intro) return
  translatedIntro.value = await getScenicIntro(target, String(route.params.scenicId ?? ''))
}, { immediate: true })

const introText = computed(() => {
  if (!detail.value?.intro) return ''
  if (!translatedIntro.value || showOriginalIntro.value) return detail.value.intro
  return translatedIntro.value
})
const showMachineNotice = computed(() => !!translatedIntro.value && !showOriginalIntro.value)

function goParent() {
  void router.push({ path: parentPath.value, query: route.query })
}

function toggleWaypoint() {
  if (!waypoint.value) return
  if (inItinerary.value) waypoints.remove(waypoint.value)
  else waypoints.addOne(waypoint.value)
}

function openImage(item: ScenicDetailImage) {
  activeImage.value = item
  showGallery.value = true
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

async function copyAddress() {
  const value = addressRaw.value
  if (!value) return
  try {
    await navigator.clipboard.writeText(value)
    ui.toast(t('scenicDetail.copied'), 'success')
  } catch { /* 浏览器不支持剪贴板时保留地址可选中 */ }
}

/* 一键跳转地图导航：台账无经纬度时由 mapLink 自动降级为关键字搜索 */
const mapTarget = computed<MapLinkTarget>(() => ({
  name: record.value?.name ?? '',
  address: addressRaw.value,
  city: record.value?.city
}))
const amapHref = computed(() => amapMapUri(mapTarget.value))
const googleHref = computed(() => googleMapsUri(mapTarget.value))
</script>

<template>
  <div class="scenic-detail">
    <header class="topbar scenic-detail__top">
      <button type="button" class="scenic-detail__back" :aria-label="parentLabel" @click="goParent">
        <Icon name="back" :size="17" />
        <span>{{ parentLabel }}</span>
      </button>
      <h1 class="topbar__title scenic-detail__title">{{ recordName || t('scenicDetail.notFound') }}</h1>
      <button
        type="button"
        class="scenic-detail__action"
        :class="{ 'scenic-detail__action--on': inItinerary }"
        @click="toggleWaypoint"
      >
        {{ inItinerary ? t('waypoints.inItinerary') : t('waypoints.addOne') }}
      </button>
    </header>

    <nav class="scenic-detail__crumbs" :aria-label="t('scenicDetail.breadcrumb')">
      <template v-for="(item, index) in breadcrumbs" :key="`${item.label}-${index}`">
        <button v-if="item.path" type="button" @click="router.push({ path: item.path, query: route.query })">{{ item.label }}</button>
        <span v-else>{{ item.label }}</span>
        <i v-if="index < breadcrumbs.length - 1" aria-hidden="true">›</i>
      </template>
    </nav>

    <main v-if="record" class="scenic-detail__body">
      <div v-if="heroImage" class="scenic-detail__hero">
        <picture>
          <source type="image/webp" :srcset="heroImage.webp" />
          <img :src="heroImage.jpg" :alt="heroImage.alt || recordName" width="1200" height="900" loading="eager" decoding="async">
        </picture>
        <span class="scenic-detail__shade" aria-hidden="true"></span>
      </div>

      <section class="scenic-detail__heading">
        <div class="scenic-detail__badges">
          <ScenicLevelBadge :level="record.level" />
          <ScenicCategoryIcon :slug="getCategorySlug(record.category)" :size="20" :state="categoryIconState(record.category)" />
        </div>
        <h2>{{ recordName }}</h2>
        <p>{{ [districtName, categoryLabel(record.category), t('scenicDetail.openStatus')].filter(Boolean).join(' · ') }}</p>
      </section>

      <!-- 预约 / 提前购票提示：只在覆盖表有可靠出处的景点显示 -->
      <section v-if="booking" class="scenic-detail__card scenic-detail__booking" aria-labelledby="scenic-booking-title">
        <h3 id="scenic-booking-title" class="scenic-detail__bookinghead">
          <Icon name="ticket" :size="16" />
          {{ t('scenicDetail.bookingTitle') }}
        </h3>
        <p>{{ booking.note || t('scenicDetail.bookingDefaultNote') }}</p>
        <p class="scenic-detail__bookingchannel"><b>{{ t('scenicDetail.bookingChannel') }}</b>{{ booking.channel }}</p>
        <small class="scenic-detail__bookingsrc">{{ booking.source.name }} · {{ booking.source.capturedAt }}</small>
      </section>

      <section class="scenic-detail__card" aria-labelledby="scenic-info-title">
        <h3 id="scenic-info-title">{{ t('scenicDetail.basicInfo') }}</h3>
        <div v-for="(row, ri) in infoRows" :key="row.label" class="scenic-detail__inforow">
          <span class="scenic-detail__infolabel">{{ row.label }}</span>
          <strong>
            {{ row.value }}
            <span
              v-if="ri === 0 && openBadge"
              class="scenic-detail__openbadge"
              :class="`scenic-detail__openbadge--${openBadge.state}`"
            >{{ t(openBadge.labelKey) }}</span>
          </strong>
          <small>{{ row.sourceName }}<template v-if="row.capturedAt"> · {{ row.capturedAt }}</template></small>
        </div>
        <div v-if="ticketFx" class="scenic-detail__inforow scenic-detail__fxrow">
          <span class="scenic-detail__infolabel">{{ t('currency.estimate') }}</span>
          <strong class="num">{{ ticketFx.text }}</strong>
          <small>{{ t('currency.reference', { date: ticketFx.capturedAt }) }}</small>
        </div>
      </section>

      <section class="scenic-detail__card" aria-labelledby="scenic-intro-title">
        <h3 id="scenic-intro-title">{{ t('scenicDetail.intro') }}</h3>
        <p class="scenic-detail__intro">{{ introText || t('scenicDetail.noOfficialIntro') }}</p>
        <div v-if="translatedIntro" class="scenic-detail__mt">
          <small v-if="showMachineNotice">{{ t('scenicDetail.machineTranslated') }}</small>
          <button type="button" @click="showOriginalIntro = !showOriginalIntro">
            {{ showOriginalIntro ? t('scenicDetail.viewTranslation') : t('scenicDetail.viewOriginal') }}
          </button>
        </div>
        <details v-if="detail?.rawQuote" class="scenic-detail__quote">
          <summary>{{ t('scenicDetail.rawQuote') }}</summary>
          <p>{{ detail.rawQuote }}</p>
          <a :href="detail.source.url" target="_blank" rel="noopener noreferrer">{{ introSource.name }} · {{ detail.source.capturedAt }}</a>
        </details>
      </section>

      <section v-if="gallery.length" class="scenic-detail__card" aria-labelledby="scenic-gallery-title">
        <h3 id="scenic-gallery-title">{{ t('scenicDetail.gallery') }}</h3>
        <div class="scenic-detail__gallery">
          <button v-for="(item, index) in gallery" :key="`${item.jpg}-${index}`" type="button" @click="openImage(item)">
            <picture>
              <source type="image/webp" :srcset="item.webp" />
              <img :src="item.jpg" :alt="item.alt || recordName" loading="lazy" decoding="async">
            </picture>
          </button>
        </div>
      </section>

      <ScenicReviewSection :scenic-id="scenicId" :scenic-name="recordName" />

      <!-- 纠错 / 补充：把事实反馈流接进 C 端，携带景点 id 与名称上下文 -->
      <button type="button" class="scenic-detail__report" @click="showFeedback = true">
        <Icon name="flag" :size="13" /> {{ t('scenicDetail.reportIssue') }}
      </button>

      <section class="scenic-detail__card scenic-detail__location" aria-labelledby="scenic-location-title">
        <h3 id="scenic-location-title">{{ t('scenicDetail.location') }}</h3>
        <p>{{ addressValue }}</p>
        <div class="scenic-detail__mapacts">
          <button type="button" class="scenic-detail__copy" @click="copyAddress">{{ t('scenicDetail.copyAddress') }}</button>
          <a class="scenic-detail__mapbtn" :href="amapHref" target="_blank" rel="noopener" :aria-label="t('scenicDetail.openInAmap')">
            <Icon name="pin" :size="14" /> {{ t('scenicDetail.openInAmap') }}
          </a>
          <a class="scenic-detail__mapbtn" :href="googleHref" target="_blank" rel="noopener" :aria-label="t('scenicDetail.openInGoogle')">
            <Icon name="pin" :size="14" /> {{ t('scenicDetail.openInGoogle') }}
          </a>
        </div>
      </section>
    </main>

    <div v-else class="scenic-detail__missing">
      <p>{{ t('scenicDetail.notFound') }}</p>
      <button type="button" class="btn btn--primary" @click="router.push('/destinations')">{{ t('destinations.title') }}</button>
    </div>

    <FeedbackSheet v-model:show="showFeedback" :fact-id="null" mode="scenic" :scenic-id="scenicId" :scenic-name="recordName || record?.name" />

    <van-popup v-model:show="showGallery" position="center" :style="{ width: '100%', height: '100dvh', background: '#000000' }">
      <div v-if="activeImage" class="scenic-detail__lightbox">
        <button type="button" class="scenic-detail__lightboxclose" :aria-label="t('common.close')" @click="showGallery = false"><Icon name="close" :size="20" /></button>
        <picture>
          <source type="image/webp" :srcset="activeImage.webp" />
          <img :src="activeImage.jpg" :alt="activeImage.alt || recordName">
        </picture>
        <p v-if="activeImage.source || activeImage.copyright" class="scenic-detail__lightboxmeta">{{ [activeImage.source, activeImage.copyright].filter(Boolean).join(' · ') }}</p>
      </div>
    </van-popup>
  </div>
</template>

<style scoped>
.scenic-detail { min-height: 100vh; padding-bottom: calc(60px + env(safe-area-inset-bottom) + 20px); overflow-x: clip; background: var(--mini-bg); }
.scenic-detail__top { gap: 6px; min-height: 64px; height: auto; padding-top: calc(6px + env(safe-area-inset-top)); padding-bottom: 6px; background: var(--mini-bg); border-bottom-color: var(--mini-line); }
.scenic-detail__back { display: inline-flex; flex: none; align-items: center; gap: 4px; min-width: 44px; min-height: 44px; padding: 0 6px; border: 0; background: transparent; color: var(--mini-primary-deep); font-size: 12px; font-weight: 700; white-space: nowrap; cursor: pointer; }
.scenic-detail__title { flex: 1; min-width: 0; overflow: hidden; font-size: 15px; line-height: 1.35; white-space: normal; text-overflow: clip; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.scenic-detail__action { flex: none; min-width: 96px; min-height: 44px; padding: 0 12px; border: 1px solid #1467e6; border-radius: 12px; background: #1467e6; color: #ffffff; font-size: 12px; font-weight: 700; white-space: nowrap; cursor: pointer; }
.scenic-detail__action--on { background: var(--mini-surface); color: #1467e6; }
.scenic-detail__crumbs { display: flex; align-items: center; gap: 6px; max-width: var(--app-max); min-height: 44px; margin: 0 auto; padding: 0 14px; overflow-x: auto; color: var(--text-3); font-size: 12px; white-space: nowrap; scrollbar-width: none; }
.scenic-detail__crumbs::-webkit-scrollbar { display: none; }
.scenic-detail__crumbs button { min-height: 44px; padding: 0; border: 0; background: transparent; color: var(--mini-primary-deep); font-size: inherit; cursor: pointer; }
.scenic-detail__crumbs i { font-style: normal; }
.scenic-detail__body { max-width: var(--app-max); margin: 0 auto; padding: 0 14px 16px; }
.scenic-detail__hero { position: relative; width: 100%; aspect-ratio: 16 / 9; overflow: hidden; border-radius: var(--mini-radius-md); background: var(--paper-2); }
.scenic-detail__hero picture { display: block; width: 100%; height: 100%; }
.scenic-detail__hero img { display: block; width: 100%; height: 100%; object-fit: cover; object-position: center 40%; }
.scenic-detail__shade { position: absolute; inset: auto 0 0; height: 40%; background: linear-gradient(to top, rgba(0, 0, 0, 0.28), rgba(0, 0, 0, 0)); pointer-events: none; }
.scenic-detail__heading { padding: 16px 2px 4px; }
.scenic-detail__badges { display: flex; align-items: center; gap: 8px; }
.scenic-detail__heading h2 { margin-top: 8px; color: var(--mini-text); font-size: 22px; font-weight: 800; line-height: 1.35; overflow-wrap: anywhere; }
.scenic-detail__heading p { margin-top: 6px; color: var(--text-3); font-size: 13px; line-height: 1.6; }
.scenic-detail__card { margin-top: 12px; padding: 14px; border: 1px solid var(--mini-line); border-radius: var(--mini-radius-md); background: var(--mini-surface); }
.scenic-detail__card h3 { color: var(--mini-text); font-size: 15px; font-weight: 800; }
.scenic-detail__inforow { display: grid; grid-template-columns: 72px minmax(0, 1fr); gap: 4px 10px; padding: 12px 0; border-bottom: 1px solid var(--mini-line-soft); }
.scenic-detail__inforow:last-child { border-bottom: 0; }
.scenic-detail__infolabel { color: var(--text-3); font-size: 12px; }
.scenic-detail__inforow strong { min-width: 0; color: var(--mini-text); font-size: 13px; font-weight: 600; line-height: 1.55; overflow-wrap: anywhere; }
.scenic-detail__inforow small { grid-column: 2; min-width: 0; color: var(--text-3); font-size: 10.5px; line-height: 1.5; text-align: right; overflow-wrap: anywhere; }
.scenic-detail__fxrow { border-top: 1px dashed var(--mini-line-soft); }
.scenic-detail__fxrow strong { color: var(--mini-primary-deep); }
.scenic-detail__openbadge { display: inline-block; margin-left: 6px; padding: 1px 7px; border-radius: 999px; font-size: 10.5px; font-weight: 700; vertical-align: 1px; white-space: nowrap; }
.scenic-detail__openbadge--open { background: rgba(31, 157, 116, 0.14); color: #146c50; }
.scenic-detail__openbadge--closed { background: var(--paper-2, #f1f4f3); color: var(--text-3); }
.scenic-detail__openbadge--unknown { background: transparent; color: var(--text-3); border: 1px solid var(--mini-line-soft); font-weight: 600; }
.scenic-detail__intro { margin-top: 10px; color: var(--mini-text); font-size: 14px; line-height: 1.85; white-space: pre-line; }
.scenic-detail__mt { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 10px; padding-top: 10px; border-top: 1px dashed var(--mini-line-soft); }
.scenic-detail__mt small { flex: 1 1 100%; color: var(--text-3); font-size: 11px; line-height: 1.5; }
.scenic-detail__mt button { min-height: 32px; padding: 0 12px; border: 1px solid var(--mini-line-soft); border-radius: 999px; background: var(--mini-bg); color: var(--mini-primary-deep); font-size: 12px; cursor: pointer; }
.scenic-detail__quote { margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--mini-line-soft); color: var(--text-3); font-size: 12px; }
.scenic-detail__quote summary { min-height: 44px; line-height: 44px; cursor: pointer; }
.scenic-detail__quote p { line-height: 1.7; white-space: pre-line; }
.scenic-detail__quote a { color: var(--mini-primary-deep); text-decoration: underline; text-underline-offset: 3px; }
.scenic-detail__gallery { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; margin-top: 10px; }
.scenic-detail__gallery button { min-width: 0; aspect-ratio: 1 / 1; padding: 0; overflow: hidden; border: 0; border-radius: 8px; background: var(--mini-bg); cursor: pointer; }
.scenic-detail__gallery picture { display: block; width: 100%; height: 100%; }
.scenic-detail__gallery img { display: block; width: 100%; height: 100%; object-fit: cover; }
.scenic-detail__location p { margin-top: 10px; color: var(--mini-text); font-size: 13px; line-height: 1.7; overflow-wrap: anywhere; }
.scenic-detail__mapacts { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
.scenic-detail__copy { min-height: 44px; margin-top: 0; padding: 0 12px; border: 1px solid var(--mini-line); border-radius: 10px; background: var(--mini-surface); color: var(--mini-primary-deep); font-size: 12px; font-weight: 700; cursor: pointer; }
.scenic-detail__mapbtn { display: inline-flex; align-items: center; gap: 5px; min-height: 44px; padding: 0 12px; border: 1px solid var(--mini-line); border-radius: 10px; background: var(--mini-bg); color: var(--mini-primary-deep); font-size: 12px; font-weight: 700; text-decoration: none; cursor: pointer; }
.scenic-detail__report { display: inline-flex; align-items: center; gap: 5px; min-height: 44px; margin-top: 12px; padding: 0 14px; border: 1px dashed var(--mini-line); border-radius: 999px; background: transparent; color: var(--text-3); font-size: 12px; font-weight: 600; cursor: pointer; }
.scenic-detail__booking { border-color: var(--amber, #c97b2e); background: var(--amber-soft, rgba(201, 123, 46, 0.08)); }
.scenic-detail__bookinghead { display: flex; align-items: center; gap: 6px; color: var(--amber-deep, #a2651f); }
.scenic-detail__booking p { margin-top: 8px; color: var(--mini-text); font-size: 13px; line-height: 1.7; overflow-wrap: anywhere; }
.scenic-detail__bookingchannel { display: flex; flex-wrap: wrap; gap: 4px 6px; }
.scenic-detail__bookingchannel b { flex: none; color: var(--amber-deep, #a2651f); font-size: 12px; }
.scenic-detail__bookingsrc { display: block; margin-top: 6px; color: var(--text-3); font-size: 10.5px; line-height: 1.5; overflow-wrap: anywhere; }
.scenic-detail__missing { display: flex; align-items: center; flex-direction: column; gap: 16px; padding: 60px 16px; color: var(--text-3); text-align: center; }
.scenic-detail__lightbox { position: relative; display: grid; place-items: center; width: 100%; height: 100%; padding: 44px 12px 12px; }
.scenic-detail__lightbox picture { display: block; width: 100%; height: 100%; }
.scenic-detail__lightbox img { display: block; width: 100%; height: 100%; object-fit: contain; }
.scenic-detail__lightboxmeta { position: absolute; right: 12px; bottom: 12px; left: 12px; color: rgba(255, 255, 255, 0.82); font-size: 10.5px; line-height: 1.5; text-align: center; overflow-wrap: anywhere; }
.scenic-detail__lightboxclose { position: absolute; z-index: 2; top: calc(8px + env(safe-area-inset-top)); right: 12px; display: grid; place-items: center; width: 44px; height: 44px; border: 1px solid rgba(255, 255, 255, 0.4); border-radius: 50%; background: rgba(0, 0, 0, 0.55); color: #ffffff; cursor: pointer; }
.scenic-detail__back:focus-visible, .scenic-detail__action:focus-visible, .scenic-detail__crumbs button:focus-visible, .scenic-detail__gallery button:focus-visible, .scenic-detail__copy:focus-visible, .scenic-detail__mapbtn:focus-visible { outline-color: #1467e6; }
</style>
