<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, nextTick, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { Popup as VanPopup } from 'vant'
import html2canvas from 'html2canvas'
import { USE_HTTP, api } from '@/api/client'
import type { DayOrigin, DayPlan, Stop } from '@/api/types'
import { recordItineraryVisit } from '@/api/mock/footprints'
import { deleteSnapshot } from '@/sw/snapshot'
import { usePlanStore } from '@/stores/plan'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import Icon from '@/components/Icon.vue'
import TrustBadge from '@/components/TrustBadge.vue'
import LangSwitch from '@/components/LangSwitch.vue'
import ContentLocaleNotice from '@/components/ContentLocaleNotice.vue'
import PoiPicker from '@/components/PoiPicker.vue'
import LocalCardView from '@/views/LocalCardView.vue'
import ItineraryDays from '@/components/itinerary/ItineraryDays.vue'
import RouteOverview from '@/components/itinerary/RouteOverview.vue'
import StopMenu from '@/components/itinerary/StopMenu.vue'
import PlaceEditor from '@/components/itinerary/PlaceEditor.vue'
import { poiName } from '@/utils/place'
import { fetchForecast, type WeatherResult } from '@/composables/weather'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const plan = usePlanStore()
const auth = useAuthStore()
const ui = useUiStore()

const planEl = ref<HTMLElement | null>(null)
const pickerDay = ref<number | null>(null)
const exporting = ref(false)
const showTrustDetail = ref(false)
const showExport = ref(false)
const showLocalCard = ref(false)
/* 分享管理抽屉 */
const showShare = ref(false)
const shareUrl = ref('')
const sharing = ref(false)
const checkinDone = ref(false)
/* 卡片「⋯」菜单与出发地面板 */
const menu = ref<{ dayIndex: number; poiId: number } | null>(null)
const editorDay = ref<number | null>(null)

const it = computed(() => plan.current)
const days = computed<DayPlan[]>(() => it.value?.plan_json.days ?? [])
const tripEndDate = computed(() => days.value.at(-1)?.date ?? '')
const checkinKey = computed(() => it.value ? `zhiyou.v1.checkin.${it.value.id}.${new Date().toISOString().slice(0, 10)}` : '')
const canCheckIn = computed(() => !!it.value && !!tripEndDate.value && tripEndDate.value < new Date().toISOString().slice(0, 10) && !checkinDone.value && !localStorage.getItem(checkinKey.value))
const isAnon = computed(() => !!it.value?.guest_id && !it.value?.user_id)
const excludeIds = computed(() => days.value.flatMap(d => d.stops.map(s => s.poi_id)))
const diffNote = computed(() => plan.diff ? plan.diff.note[auth.locale] ?? plan.diff.note.en : '')
const isEmptyTrip = computed(() => !days.value.length || days.value.every(d => !d.stops.length))

/* 「校验未通过」里最常见的一类：候选景点不足导致某天没有站点（EMPTY_DAY）。
   这不是系统算错，不该用「校验未通过」吓用户——单独给一句可操作的解释。 */
const daysShortfall = computed(() => {
  const pj = it.value?.plan_json
  const req = Number(pj?.days_requested ?? 0)
  const filled = Number(pj?.days_filled ?? 0)
  return req > 0 && filled > 0 && filled < req ? { req, filled } : null
})
const emptyDayNote = computed(() => {
  const rep = it.value?.validator_report
  if (!rep || it.value?.status !== 'failed') return ''
  const errs = (rep.errors ?? []).filter(e => e.code === 'EMPTY_DAY')
  if (!errs.length || errs.length !== (rep.errors ?? []).length) return ''
  const days = errs.map(e => (e.message ?? '').match(/第\s*(\S+?)\s*天/)?.[1]).filter(Boolean)
  return days.join('、')
})
const missingOriginDay = computed(() => days.value.find(d => !d.origin)?.day_index ?? null)
const unplannedCount = computed(() => it.value?.plan_json.unplanned?.length ?? 0)

const menuPos = computed(() => {
  if (!menu.value) return -1
  const d = days.value[menu.value.dayIndex - 1]
  return d ? d.stops.findIndex(s => s.poi_id === menu.value!.poiId) : -1
})
const menuStop = computed(() => {
  if (!menu.value) return null
  return days.value[menu.value.dayIndex - 1]?.stops.find(s => s.poi_id === menu.value!.poiId) ?? null
})
const menuStopName = computed(() => (menuStop.value ? poiName(menuStop.value, auth.locale) : ''))
const canUp = computed(() => menuPos.value > 0)
const canDown = computed(() => menuPos.value >= 0 && menuPos.value < (days.value[(menu.value?.dayIndex ?? 1) - 1]?.stops.length ?? 0) - 1)

const editorOrigin = computed<DayOrigin | null>(() => {
  if (editorDay.value == null) return null
  return days.value[editorDay.value - 1]?.origin ?? null
})

onMounted(() => plan.load(Number(route.params.id)))
watch(() => it.value?.id, () => { checkinDone.value = false })

/* 顶栏返回：深链打开（分享/刷新/外部跳入）时没有上一页，
   直接 router.back() 会退出应用。有历史才回退，否则回行程主页。 */
function goBack() {
  if (window.history.state && window.history.state.back != null) router.back()
  else void router.push('/trips')
}

/* ---- 今天视图：按当前时间在当天停留点序列中定位「正在/接下来」 ----
   到离时刻是求解/本地重排的估算值，迷你条永远标注「按方案估算时刻」。 */
const nowMin = ref(0)
let nowTimer: ReturnType<typeof setInterval> | null = null
function tickNow() {
  const d = new Date()
  nowMin.value = d.getHours() * 60 + d.getMinutes()
}
onMounted(() => { tickNow(); nowTimer = setInterval(tickNow, 60_000) })
onUnmounted(() => { if (nowTimer) clearInterval(nowTimer) })

function isoToday(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
const toMinH = (hhmm: string): number => Number(hhmm.slice(0, 2)) * 60 + Number(hhmm.slice(3, 5))

const todayPlan = computed<DayPlan | null>(() => days.value.find(d => d.date === isoToday()) ?? null)
/* todayStop: 正在游览的（now ∈ [arrive,leave]）优先，否则下一个未开始的；都过了 → null */
const todayStop = computed<Stop | null>(() => {
  const day = todayPlan.value
  if (!day) return null
  let next: Stop | null = null
  for (const s of day.stops) {
    if (nowMin.value >= toMinH(s.arrive) && nowMin.value < toMinH(s.leave)) return s
    if (nowMin.value < toMinH(s.arrive) && !next) next = s
  }
  return next
})
const todayStopIsCurrent = computed(() => {
  const s = todayStop.value
  return !!s && nowMin.value >= toMinH(s.arrive) && nowMin.value < toMinH(s.leave)
})
const nowClock = computed(() => `${String(Math.floor(nowMin.value / 60)).padStart(2, '0')}:${String(nowMin.value % 60).padStart(2, '0')}`)
const todayStopName = computed(() => (todayStop.value ? poiName(todayStop.value, auth.locale) : ''))
function scrollToStop(poiId: number) {
  document.getElementById(`stop-${poiId}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}

/* ---- 动线概览（C1）：列表 / 动线两种视图切换；动线点节点跳回列表锚点 ---- */
const viewMode = ref<'list' | 'overview'>('list')
function jumpFromOverview(poiId: number) {
  viewMode.value = 'list'
  void nextTick(() => scrollToStop(poiId))
}

/* ---- 出行天气（信息层）：Open-Meteo 直连；失败/离线静默隐藏，不阻塞行程渲染 ---- */
const weather = ref<WeatherResult | null>(null)
watch(days, async ds => {
  weather.value = null
  const dates = ds.map(d => d.date)
  if (!dates.length) return
  weather.value = await fetchForecast(dates)
}, { immediate: true })
const weatherTime = computed(() => weather.value
  ? new Date(weather.value.fetchedAt).toLocaleTimeString(auth.locale, { hour: '2-digit', minute: '2-digit' })
  : '')

function checkin() {
  if (!it.value) return
  if (!auth.isLoggedIn) {
    router.push({ path: '/login', query: { next: `/itinerary/${it.value.id}` } })
    return
  }
  recordItineraryVisit(it.value, tripEndDate.value)
  localStorage.setItem(checkinKey.value, '1')
  checkinDone.value = true
}

/* ---- 出发地（每天一个，同一天内唯一） ---- */
function editOrigin(dayIndex: number) { editorDay.value = dayIndex }
function saveOrigin(origin: DayOrigin) {
  if (editorDay.value == null) return
  plan.setDayOrigin(editorDay.value, origin)
  ui.toastKey('itinerary.originSaved', 'success')
}
function removeOrigin() {
  if (editorDay.value == null) return
  plan.setDayOrigin(editorDay.value, null)
  ui.toastKey('itinerary.originRemoved', 'success')
}

/* ---- 卡片「⋯」菜单：全部只改本地行程数据 ---- */
function openMenu(dayIndex: number, poiId: number) { menu.value = { dayIndex, poiId } }
/* 长按拖拽落位：只调整本地顺序，时间按新顺序就地重算 */
function reorderStop(dayIndex: number, fromIndex: number, toIndex: number) {
  const stop = days.value[dayIndex - 1]?.stops[fromIndex]
  if (!stop) return
  plan.moveStop(dayIndex, stop.poi_id, dayIndex, toIndex)
  ui.toast(t('itinerary.reorderDone'), 'success')
}
/* 删除入口（⋯ 菜单与长按浮条共用） */
async function removeStopAt(dayIndex: number, poiId: number) {
  const stop = days.value[dayIndex - 1]?.stops.find(s => s.poi_id === poiId)
  const ok = await ui.confirm('', t('itinerary.confirmDelete', { name: stop ? poiName(stop, auth.locale) : '' }))
  if (!ok) return
  plan.deleteStop(dayIndex, poiId)
  ui.toastKey('itinerary.deleted', 'success')
}
function moveUp() {
  if (!menu.value) return
  plan.moveStop(menu.value.dayIndex, menu.value.poiId, menu.value.dayIndex, menuPos.value - 1)
  ui.toastKey('itinerary.movedUp', 'success')
}
function moveDown() {
  if (!menu.value) return
  plan.moveStop(menu.value.dayIndex, menu.value.poiId, menu.value.dayIndex, menuPos.value + 1)
  ui.toastKey('itinerary.movedDown', 'success')
}
function moveOut() {
  if (!menu.value) return
  plan.removeStop(menu.value.dayIndex, menu.value.poiId)
  ui.toastKey('itinerary.movedOut', 'success')
}
function moveTo(dayIndex: number) {
  if (!menu.value) return
  plan.moveStop(menu.value.dayIndex, menu.value.poiId, dayIndex)
  ui.toast(t('itinerary.movedToDay', { n: dayIndex }), 'success')
}
async function deleteStop() {
  const m = menu.value
  if (!m) return
  await removeStopAt(m.dayIndex, m.poiId)
}

/* 删除整份已有行程：二次确认（不可恢复）→ DELETE 接口 → 清本机快照 → 回行程列表。
   仅本人可删：登录按 user_id、游客按本设备 guest_id；无权删除时后端 403，由错误码中枢提示。 */
async function deleteTrip() {
  if (!it.value) return
  const title = it.value.title ?? ''
  const ok = await ui.confirm('', t('itinerary.confirmDeleteTrip', { title }))
  if (!ok) return
  try {
    await api.deleteItinerary(it.value.id)
    await deleteSnapshot(it.value.id)
    ui.toastKey('itinerary.deletedTrip', 'success')
    plan.current = null
    await router.replace('/trips')
  } catch (e) {
    ui.handleApiError(e)
  }
}

async function addPoi(poiId: number) {
  if (pickerDay.value == null) return
  const day = pickerDay.value
  pickerDay.value = null
  // mock 同步完成；真实后端要等服务端重排，拿到结果后再提示
  const r = await plan.replan({ type: 'add_poi', poi_id: poiId, day_index: day })
  if (r) {
    plan.clearUnplanned(poiId)
    ui.toast(diffNote.value || 'OK', 'success')
  }
}
async function claim() {
  if (!auth.isLoggedIn) {
    router.push(`/login?next=/itinerary/${it.value?.id}`)
    return
  }
  try {
    await plan.claim()
    ui.toastKey('itinerary.claimOk', 'success')
  } catch (e) { ui.handleApiError(e) }
}
/* 分享链接：ItineraryDetail 不带 share_token，一律从分享状态接口取；从未分享过的在点「分享」时创建。
   点一下即复制（与原先一致），并打开管理抽屉，可换发新链接（旧链接立即失效）或停止分享。 */
async function share() {
  if (!it.value || sharing.value) return
  // 分享管理仅限已登录的所有者：未登录由错误码中枢引导登录；匿名行程要先认领
  if (USE_HTTP && auth.isLoggedIn && isAnon.value) {
    ui.toastKey('itinerary.shareNeedClaim', 'text')
    return
  }
  sharing.value = true
  showShare.value = true
  try {
    const id = it.value.id
    const status = await api.getShareStatus(id)
    const token = status.share_token ?? (await api.createShare(id)).share_token
    shareUrl.value = token ? `${location.origin}/share/${token}` : ''
    if (shareUrl.value) await copyShareUrl()
  } catch (e) {
    ui.handleApiError(e)
  } finally { sharing.value = false }
}
async function copyShareUrl() {
  try {
    await navigator.clipboard.writeText(shareUrl.value)
    ui.toastKey('itinerary.shareCopied', 'success')
  } catch {
    window.prompt('Copy link', shareUrl.value)
  }
}
async function rotateShare() {
  if (!it.value || sharing.value) return
  sharing.value = true
  try {
    const status = await api.createShare(it.value.id)
    shareUrl.value = status.share_token ? `${location.origin}/share/${status.share_token}` : ''
  } catch (e) {
    ui.handleApiError(e)
  } finally { sharing.value = false }
}
async function revokeShare() {
  if (!it.value || sharing.value) return
  sharing.value = true
  try {
    await api.revokeShare(it.value.id)
    shareUrl.value = ''
    ui.toastKey('itinerary.shareRevoked', 'success')
  } catch (e) {
    ui.handleApiError(e)
  } finally { sharing.value = false }
}
/* 1080 竖版图片导出 */
async function exportImage() {
  if (!planEl.value || exporting.value) return
  exporting.value = true
  showExport.value = false
  try {
    const scale = 1080 / planEl.value.offsetWidth
    const canvas = await html2canvas(planEl.value, { backgroundColor: '#f8faf9', scale, useCORS: true, logging: false })
    const a = document.createElement('a')
    a.download = `zhiyou-itinerary-v${it.value?.version ?? 1}.png`
    a.href = canvas.toDataURL('image/png')
    a.click()
    ui.toastKey('itinerary.exportImage', 'success')
  } catch {
    ui.toastKey('errors.generic', 'fail')
  } finally { exporting.value = false }
}
async function exportText() {
  if (!it.value) return
  showExport.value = false
  // 导出接口仅登录的所有者可用：未登录先去登录（错误码中枢对 401 也是同样处理）
  if (USE_HTTP && !auth.isLoggedIn) {
    router.push(`/login?next=/itinerary/${it.value.id}`)
    return
  }
  try {
    // mock 同步返回；真实后端 GET /itineraries/{id}/export?format=text
    const text = await api.exportText(it.value, auth.locale)
    const blob = new Blob([text], { type: 'text/plain;charset=utf-8' })
    const a = document.createElement('a')
    a.download = `zhiyou-itinerary-v${it.value.version}.txt`
    a.href = URL.createObjectURL(blob)
    a.click()
    URL.revokeObjectURL(a.href)
  } catch (e) { ui.handleApiError(e) }
}
function openLocalCard() {
  showExport.value = false
  showLocalCard.value = true
}
function backToChat() {
  if (it.value?.conversation_id) router.push(`/chat/${it.value.conversation_id}`)
}
</script>

<template>
  <div class="itinpage">
    <!-- 加载态 -->
    <div v-if="plan.loading" class="itin__state">
      <div class="skeleton" style="width: 220px; height: 24px" />
      <div class="skeleton" style="width: 100%; max-width: 480px; height: 90px; margin-top: 16px" />
      <div class="skeleton" style="width: 100%; max-width: 480px; height: 180px; margin-top: 12px" />
    </div>

    <!-- 错误态 -->
    <div v-else-if="plan.error || !it" class="itin__state">
      <Icon name="warn" :size="30" />
      <p>{{ $t('itinerary.noItinerary') }}</p>
      <div class="itin__stateacts">
        <button class="btn btn--ghost btn--sm" @click="plan.load(Number(route.params.id))">{{ $t('common.retry') }}</button>
        <button class="btn btn--ghost btn--sm" @click="router.push('/')">{{ $t('common.back') }}</button>
      </div>
    </div>

    <!-- 内容 -->
    <div v-else class="itin">
      <header class="topbar itin__top">
        <button class="topbar__back" @click="goBack"><Icon name="back" :size="16" /></button>
        <div class="topbar__title">{{ it.title }}</div>
        <span class="tag tag--ghost num">v{{ it.version }}</span>
      </header>

      <!-- 泰语界面：行程内容回退 en，顶部持久提示。放在导出图片区域（planEl）之外，不进导出图 -->
      <div class="itin__notice"><ContentLocaleNotice /></div>

      <div class="itin__body" ref="planEl">
        <!-- 可信度头 + 语言切换 -->
        <!-- 出行天气（信息层）：请求失败静默隐藏 -->
        <section v-if="weather" class="itin__weather card" aria-labelledby="itin-weather-title">
          <div class="itin__whead">
            <Icon name="sun" :size="14" />
            <b id="itin-weather-title">{{ $t('itinerary.weatherTitle') }}</b>
          </div>
          <div v-for="w in weather.days" :key="w.date" class="itin__wrow">
            <span class="num itin__wdate">{{ w.date.slice(5).replace('-', '.') }}</span>
            <span class="num">{{ w.tMin }}–{{ w.tMax }}°C</span>
            <span v-if="w.precipProb != null" class="num itin__wrain">{{ $t('itinerary.rainProb', { n: w.precipProb }) }}</span>
          </div>
          <small class="itin__wsrc">{{ $t('itinerary.weatherSource', { time: weatherTime }) }}</small>
        </section>

        <!-- 今天视图：「现在 · 接下来」迷你条，时刻按方案估算 -->
        <section v-if="todayPlan" class="itin__today card" aria-labelledby="itin-today-title">
          <div class="itin__todayhead">
            <b id="itin-today-title">{{ $t('itinerary.todayTitle') }}</b>
            <span class="num itin__nowclock">{{ nowClock }}</span>
          </div>
          <button v-if="todayStop" type="button" class="itin__now" @click="scrollToStop(todayStop.poi_id)">
            <span class="tag" :class="todayStopIsCurrent ? 'tag--jade' : 'tag--info'">
              {{ todayStopIsCurrent ? $t('itinerary.nowStop') : $t('itinerary.nextStop') }}
            </span>
            <span class="itin__nowname">{{ todayStopName }}</span>
            <span class="num itin__nowtime">{{ todayStop.arrive }}–{{ todayStop.leave }}</span>
          </button>
          <p v-else class="itin__todayempty">{{ $t('itinerary.todayNone') }}</p>
          <small class="itin__todaynote">{{ $t('itinerary.todayEstimateNote') }}</small>
        </section>

        <section class="itin__trust card">
          <div class="itin__trustrow">
            <TrustBadge :status="it.status" />
            <LangSwitch compact />
          </div>
          <div v-if="daysShortfall" class="itin__trustitem">
            <span class="tag tag--warn">{{ $t('itinerary.daysShortfall', { n: daysShortfall.req, m: daysShortfall.filled }) }}</span>
          </div>
          <div v-if="emptyDayNote" class="itin__trustitem">
            <span class="tag tag--warn">{{ $t('itinerary.emptyDaysNote', { n: emptyDayNote }) }}</span>
          </div>
          <button class="itin__trustdetail" @click="showTrustDetail = !showTrustDetail">
            <Icon name="eye" :size="13" />
            {{ $t('itinerary.trustHead') }}
            <Icon name="chevron" :size="12" :style="{ transform: showTrustDetail ? 'rotate(90deg)' : 'none' }" />
          </button>
          <div v-if="showTrustDetail" class="itin__trustlist">
            <!-- 裁决降级提示（后端 validator/verdict.py）。degraded = 仍有硬失败，
                 必须把具体条目列出来，不得只显示结论（设计文档 §4.1 不变量 6）。 -->
            <div v-if="it.validator_report.verdict?.status === 'degraded'" class="itin__trustitem">
              <span class="tag tag--danger">{{ $t('itinerary.verdictDegraded') }}</span>
              <p class="itin__verdicthint">{{ $t('itinerary.verdictDegradedHint') }}</p>
            </div>
            <div v-if="it.validator_report.verdict?.status === 'repaired'" class="itin__trustitem">
              <span class="tag tag--ok">{{ $t('itinerary.verdictRepaired') }}</span>
            </div>
            <div v-if="it.validator_report.verdict?.issues?.length" class="itin__verdictissues">
              <b>{{ $t('itinerary.verdictIssues') }}</b>
              <p v-for="(iss, i) in it.validator_report.verdict.issues" :key="i" class="itin__verdictissue">
                <span class="tag" :class="iss.level === 'hard' ? 'tag--danger' : 'tag--warn'">
                  {{ iss.ruleId }}
                </span>
                <span>{{ iss.message }}</span>
                <em v-if="iss.target">（{{ iss.target }}）</em>
              </p>
            </div>
            <div v-if="it.validator_report.verdict?.repairs?.length" class="itin__verdictrepairs">
              <b>{{ $t('itinerary.verdictRepairs') }}</b>
              <p v-for="(rp, i) in it.validator_report.verdict.repairs" :key="i" class="itin__verdictrepair">
                <span class="tag tag--info">{{ rp.action }}</span>
                <span>{{ rp.ruleId }}</span>
                <em v-if="rp.target">（{{ rp.target }}）</em>
              </p>
            </div>
            <div v-if="it.validator_report.reference_based_stops.length" class="itin__trustitem">
              <span class="tag tag--info">{{ $t('itinerary.referenceStops', { n: it.validator_report.reference_based_stops.length }) }}</span>
            </div>
            <div v-if="it.validator_report.unverified_segments.length" class="itin__trustitem">
              <span class="tag tag--warn">{{ $t('itinerary.unverifiedLegs', { n: it.validator_report.unverified_segments.length }) }}</span>
            </div>
            <div v-if="!it.validator_report.reference_based_stops.length && !it.validator_report.unverified_segments.length" class="itin__trustitem">
              <span class="tag tag--ok">{{ $t('itinerary.allHard') }}</span>
            </div>
            <div v-for="w in it.validator_report.warnings" :key="w.code + w.refs.join()" class="itin__trustitem">
              <span class="tag" :class="w.code === 'FACT_EXPIRED' ? 'tag--danger' : 'tag--warn'">
                {{ w.code === 'FACT_EXPIRED' ? $t('itinerary.factExpired') : w.code === 'MEAL_UNCOVERED' ? $t('itinerary.mealUncovered') : w.code === 'MULTI_SOURCE' ? $t('itinerary.multiSource') : w.code }}
              </span>
            </div>
            <div v-if="it.solver_stats.dropped.length" class="itin__dropped">
              <b>{{ $t('itinerary.dropped') }}</b>
              <p v-for="d in it.solver_stats.dropped" :key="d">{{ d }}</p>
            </div>
            <div v-if="it.solver_stats.relaxations.length" class="itin__relax">
              <span v-for="r in it.solver_stats.relaxations" :key="r" class="tag tag--warn">{{ $t('itinerary.relaxations') }}：{{ r }}</span>
            </div>
          </div>
        </section>

        <section v-if="canCheckIn || checkinDone" class="itin__checkin card">
          <div>
            <b>{{ checkinDone ? $t('itinerary.checkinDone') : $t('itinerary.checkinTitle') }}</b>
            <p v-if="!checkinDone">{{ $t('itinerary.checkinDesc') }}</p>
          </div>
          <button v-if="!checkinDone" type="button" class="btn btn--primary btn--sm" @click="checkin">{{ $t('itinerary.checkinCta') }}</button>
        </section>

        <!-- 匿名认领 -->
        <div v-if="isAnon" class="itin__claim">
          <Icon name="user" :size="15" />
          <span>{{ $t('itinerary.claimBanner') }}</span>
          <button class="btn btn--seal btn--sm" @click="claim">{{ $t('itinerary.claim') }}</button>
        </div>

        <!-- 重排影响 -->
        <div v-if="plan.diff" class="itin__diff card anim-fade-up">
          <div class="itin__diffhead"><Icon name="refresh" :size="14" /> {{ $t('itinerary.diffNote') }}</div>
          <p>{{ diffNote }}</p>
          <div class="itin__diffstats">
            <span class="tag tag--info">{{ $t('itinerary.changedRatio') }} {{ Math.round(plan.diff.changed_ratio * 100) }}%</span>
            <span class="tag tag--ok">{{ $t('itinerary.stability') }} {{ Math.round(plan.diff.unaffected_field_stability * 100) }}%</span>
          </div>
        </div>

        <!-- 未设置出发地：行程照常展示，只在顶部提示一句，可点击补充 -->
        <button
          v-if="!isEmptyTrip && missingOriginDay"
          type="button" class="itin__ohint"
          @click="editOrigin(missingOriginDay)"
        >
          <Icon name="flag" :size="14" />
          <span>{{ $t('itinerary.originHint') }}</span>
          <Icon name="chevron" :size="12" />
        </button>

        <!-- 整个行程为空：引导添加出发地与第一个景点 -->
        <section v-if="isEmptyTrip" class="itin__blank card">
          <div class="itin__blankhead">
            <Icon name="spark" :size="15" />
            <b>{{ $t('itinerary.emptyTitle') }}</b>
          </div>
          <p>{{ $t('itinerary.emptyDesc') }}</p>
          <div class="itin__blankacts">
            <button type="button" class="btn btn--primary btn--sm" @click="editOrigin(1)">
              <Icon name="flag" :size="13" /> {{ $t('itinerary.addOrigin') }}
            </button>
            <button type="button" class="btn btn--ghost btn--sm" @click="pickerDay = 1">
              <Icon name="plus" :size="13" /> {{ $t('itinerary.addSpot') }}
            </button>
          </div>
        </section>

        <!-- 视图切换：按天列表 / 动线概览（C1） -->
        <div v-if="!isEmptyTrip" class="itin__viewswitch" role="tablist" :aria-label="$t('itinerary.viewSwitch')">
          <button
            type="button" role="tab"
            :aria-selected="viewMode === 'list'"
            :class="{ 'itin__viewbtn--on': viewMode === 'list' }"
            @click="viewMode = 'list'"
          >{{ $t('itinerary.viewList') }}</button>
          <button
            type="button" role="tab"
            :aria-selected="viewMode === 'overview'"
            :class="{ 'itin__viewbtn--on': viewMode === 'overview' }"
            @click="viewMode = 'overview'"
          >{{ $t('itinerary.viewOverview') }}</button>
        </div>

        <!-- 一天一块：日期列 + 一个景点一张卡（与其它入口共用同一套结构） -->
        <ItineraryDays
          v-if="viewMode === 'list'"
          :days="days" editable
          @add="pickerDay = $event"
          @edit-origin="editOrigin($event)"
          @menu="(dayIndex, poiId) => openMenu(dayIndex, poiId)"
          @reorder="reorderStop"
          @remove-stop="removeStopAt"
        />
        <RouteOverview
          v-else-if="viewMode === 'overview'"
          :days="days"
          @jump="jumpFromOverview"
        />

        <p v-if="unplannedCount" class="itin__unplanned">{{ $t('itinerary.unplanned', { n: unplannedCount }) }}</p>

        <p class="demo-note">{{ $t(USE_HTTP ? 'app.liveNote' : 'app.demoNote') }}</p>
      </div>

      <!-- 操作栏 -->
      <div class="itin__actions float-capsule">
        <button class="itin__act itin__act--gold" @click="showExport = true">
          <Icon name="download" :size="22" /><span>{{ $t('itinerary.export') }}</span>
        </button>
        <button class="itin__act" @click="share">
          <Icon name="share" :size="22" /><span>{{ $t('itinerary.share') }}</span>
        </button>
        <button class="itin__act" @click="plan.saveOffline()">
          <Icon name="offline" :size="22" /><span>{{ $t('itinerary.offlineSave') }}</span>
        </button>
        <button v-if="it.conversation_id" class="itin__act" @click="backToChat">
          <Icon name="chat" :size="22" /><span>{{ $t('itinerary.backToChat') }}</span>
        </button>
        <button class="itin__act itin__act--danger" @click="deleteTrip">
          <Icon name="trash" :size="22" /><span>{{ $t('itinerary.deleteTrip') }}</span>
        </button>
      </div>

      <!-- 导出抽屉：1080 竖版图片 / 文本 / 中文对照卡 -->
      <van-popup v-model:show="showExport" position="bottom" round>
        <div class="itin__export">
          <div class="itin__exporttitle">{{ $t('itinerary.export') }}</div>
          <button class="itin__exportopt" :disabled="exporting" @click="exportImage">
            <Icon name="image" :size="19" />
            <div><b>{{ $t('itinerary.exportImage') }}</b><span>1080 × {{ $t('itinerary.exportImageDesc') }}</span></div>
            <Icon name="chevron" :size="14" />
          </button>
          <button class="itin__exportopt" @click="exportText">
            <Icon name="doc" :size="19" />
            <div><b>{{ $t('itinerary.exportText') }}</b><span>.txt</span></div>
            <Icon name="chevron" :size="14" />
          </button>
          <button class="itin__exportopt" @click="openLocalCard">
            <Icon name="flag" :size="19" />
            <div><b>{{ $t('itinerary.localCard') }}</b><span>{{ $t('itinerary.localCardDesc') }}</span></div>
            <Icon name="chevron" :size="14" />
          </button>
        </div>
      </van-popup>

      <!-- 分享管理抽屉：链接取自分享状态接口；换发后旧链接立即失效 -->
      <van-popup v-model:show="showShare" position="bottom" round>
        <div class="itin__export">
          <div class="itin__exporttitle">{{ $t('itinerary.share') }}</div>
          <p v-if="sharing" class="itin__sharenote">{{ $t('common.loading') }}</p>
          <template v-else-if="shareUrl">
            <div class="itin__sharelink num">{{ shareUrl }}</div>
            <button class="itin__exportopt" @click="copyShareUrl">
              <Icon name="share" :size="19" />
              <div><b>{{ $t('itinerary.shareCopy') }}</b></div>
              <Icon name="chevron" :size="14" />
            </button>
            <button class="itin__exportopt" @click="rotateShare">
              <Icon name="refresh" :size="19" />
              <div><b>{{ $t('itinerary.shareRotate') }}</b><span>{{ $t('itinerary.shareRotateDesc') }}</span></div>
              <Icon name="chevron" :size="14" />
            </button>
            <button class="itin__exportopt" @click="revokeShare">
              <Icon name="close" :size="19" />
              <div><b>{{ $t('itinerary.shareRevoke') }}</b><span>{{ $t('itinerary.shareRevokeDesc') }}</span></div>
              <Icon name="chevron" :size="14" />
            </button>
          </template>
          <template v-else>
            <p class="itin__sharenote">{{ $t('itinerary.shareNone') }}</p>
            <button class="btn btn--primary btn--block" @click="share">{{ $t('itinerary.shareCreate') }}</button>
          </template>
        </div>
      </van-popup>

      <!-- 中文对照卡抽屉（也可直达 /itinerary/:id/local-card） -->
      <van-popup v-model:show="showLocalCard" position="bottom" round :style="{ height: '88vh' }">
        <div class="itin__lcwrap">
          <div class="itin__lchead">
            <b>{{ $t('itinerary.localCard') }}</b>
            <button class="btn btn--ghost btn--sm" @click="showLocalCard = false; router.push(`/itinerary/${it.id}/local-card`)">
              <Icon name="arrow" :size="13" /> {{ $t('itinerary.localCardFull') }}
            </button>
            <button class="itin__lcclose" @click="showLocalCard = false"><Icon name="close" :size="15" /></button>
          </div>
          <LocalCardView :itinerary="it" embedded />
        </div>
      </van-popup>

      <PoiPicker :show="pickerDay != null" :exclude-ids="excludeIds" @update:show="v => { if (!v) pickerDay = null }" @pick="addPoi" />

      <StopMenu
        :show="menu != null"
        :stop-name="menuStopName"
        :day-index="menu?.dayIndex ?? 1"
        :day-indexes="days.map(d => d.day_index)"
        :can-up="canUp"
        :can-down="canDown"
        @update:show="v => { if (!v) menu = null }"
        @up="moveUp"
        @down="moveDown"
        @out="moveOut"
        @move="moveTo"
        @remove="deleteStop"
      />

      <PlaceEditor
        :show="editorDay != null"
        :day-index="editorDay"
        :origin="editorOrigin"
        @update:show="v => { if (!v) editorDay = null }"
        @save="saveOrigin"
        @remove="removeOrigin"
      />
    </div>
  </div>
</template>

<style scoped>
.itinpage { min-height: 100vh; background: var(--paper); }
.itin { min-height: 100vh; display: flex; flex-direction: column; background: var(--paper); }
.itin__top { position: sticky; top: 0; z-index: 50; }
.itin__body { flex: 1; max-width: var(--app-max); margin: 0 auto; width: 100%; padding: 14px 14px calc(var(--tabbar-h) + env(safe-area-inset-bottom)); }
.itin__notice { max-width: var(--app-max); margin: 0 auto; width: 100%; padding: 12px 14px 0; }
.itin__trust { padding: 14px; margin-bottom: 12px; }
.itin__weather { padding: 12px 14px; margin-bottom: 12px; }
.itin__whead { display: flex; align-items: center; gap: 6px; }
.itin__whead b { font-family: var(--font-display); font-size: 13.5px; color: var(--ink-900); }
.itin__wrow { display: flex; align-items: center; gap: 12px; margin-top: 6px; font-size: 12.5px; color: var(--text-2); }
.itin__wdate { flex: none; width: 44px; color: var(--text-3); }
.itin__wrain { color: var(--river-blue-deep); }
.itin__wsrc { display: block; margin-top: 7px; font-size: 10.5px; color: var(--text-3); }
.itin__today { padding: 12px 14px; margin-bottom: 12px; border-color: var(--jade-200); background: var(--jade-050); }
.itin__todayhead { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.itin__todayhead b { font-family: var(--font-display); font-size: 13.5px; color: var(--ink-900); }
.itin__nowclock { font-size: 12px; color: var(--text-3); }
.itin__now {
  display: flex; align-items: center; gap: 9px;
  width: 100%; min-height: 44px; margin-top: 8px; padding: 6px 8px;
  border: 1px solid var(--jade-200); border-radius: 12px;
  background: var(--surface); cursor: pointer; text-align: left;
}
.itin__nowname { flex: 1; min-width: 0; font-size: 13px; font-weight: 700; color: var(--ink-900); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.itin__nowtime { flex: none; font-size: 12px; color: var(--text-2); }
.itin__todayempty { margin-top: 8px; font-size: 12px; color: var(--text-2); }
.itin__todaynote { display: block; margin-top: 6px; font-size: 10.5px; color: var(--text-3); }
.itin__trustrow { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
.itin__trustdetail { display: inline-flex; align-items: center; gap: 6px; margin-top: 4px; border: none; background: none; padding: 8px 0; min-height: 44px; font-size: 12.5px; font-weight: 700; color: var(--river-blue-deep); cursor: pointer; }
.itin__trustlist { margin-top: 10px; display: flex; flex-direction: column; gap: 7px; }
.itin__trustitem { display: flex; }
.itin__verdicthint { margin: 4px 0 0; font-size: 12px; color: var(--c-muted); line-height: 1.5; }
.itin__verdictissues, .itin__verdictrepairs { display: flex; flex-direction: column; gap: 4px; margin-top: 4px; }
.itin__verdictissues > b, .itin__verdictrepairs > b { font-size: 12px; color: var(--c-text); }
.itin__verdictissue, .itin__verdictrepair {
  display: flex; align-items: flex-start; gap: 6px; flex-wrap: wrap;
  font-size: 12px; color: var(--c-muted); line-height: 1.5; margin: 0;
}
.itin__verdictissue em, .itin__verdictrepair em { font-style: normal; opacity: .75; }
.itin__dropped { font-size: 12px; color: var(--text-2); background: var(--paper); border-radius: 8px; padding: 8px 10px; }
.itin__dropped b { font-size: 12px; color: var(--text-3); display: block; margin-bottom: 3px; }
.itin__dropped p { margin: 2px 0; }
.itin__relax { display: flex; flex-wrap: wrap; gap: 5px; }
.itin__claim {
  display: flex; align-items: center; gap: 9px;
  background: var(--paper);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  padding: 10px 12px; margin-bottom: 12px;
  font-size: 12.5px; color: var(--text-2); font-weight: 600;
}
.itin__claim span { flex: 1; }
.itin__checkin { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 12px; padding: 12px 14px; border-color: var(--jade-200); background: var(--jade-050); }
.itin__checkin b { color: var(--ink-900); font-size: 13.5px; }
.itin__checkin p { margin-top: 3px; color: var(--text-2); font-size: 12px; line-height: 1.55; }
.itin__checkin .btn { flex: none; }
.itin__diff { padding: 11px 14px; margin-bottom: 12px; border-color: var(--river-blue); background: var(--blue-soft); }
.itin__diffhead { display: flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 800; color: var(--river-blue-deep); margin-bottom: 4px; }
.itin__diff p { font-size: 13.5px; color: var(--text); line-height: 1.6; }
.itin__diffstats { display: flex; gap: 6px; margin-top: 8px; flex-wrap: wrap; }

/* 未设置出发地：一句可点击的提示 */
.itin__ohint {
  display: flex; align-items: center; gap: 8px;
  width: 100%; margin-bottom: 12px; padding: 9px 12px;
  border: 1px dashed var(--jade-300); border-radius: 12px;
  background: var(--jade-050);
  color: var(--jade-700);
  font-size: 12.5px; font-weight: 600;
  text-align: left; cursor: pointer;
}
.itin__ohint span { flex: 1; min-width: 0; }

/* 空行程引导 */
.itin__blank { padding: 15px 16px; }
.itin__blankhead { display: flex; align-items: center; gap: 7px; color: var(--jade-700); }
.itin__blankhead b { font-family: var(--font-display); font-size: 14.5px; color: var(--ink-900); }
.itin__blank p { margin-top: 5px; font-size: 12.5px; color: var(--text-2); line-height: 1.6; }
.itin__blankacts { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.itin__blankacts .btn { min-height: 40px; }

.itin__unplanned { margin-top: 12px; text-align: center; font-size: 11.5px; color: var(--text-3); }

/* 视图切换（列表 / 动线） */
.itin__viewswitch { display: inline-flex; gap: 4px; margin-bottom: 12px; padding: 3px; border: 1px solid var(--line); border-radius: 999px; background: var(--surface); }
.itin__viewswitch button { border: 0; border-radius: 999px; padding: 6px 14px; min-height: 36px; background: transparent; color: var(--text-2); font-size: 12px; font-weight: 700; cursor: pointer; }
.itin__viewbtn--on { background: var(--ink-800); color: var(--text-inverse); }

/* 底部操作栏：形状与材质来自全局 .float-capsule（悬浮胶囊 + 毛玻璃 + 降级链） */
.itin__actions { gap: 4px; }
.itin__act {
  flex: 1; min-width: 48px; min-height: 48px;
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px;
  border: none; background: none; cursor: pointer;
  color: var(--text-2); font-size: 11px; font-weight: 700; line-height: 1.2;
  padding: 2px 4px; border-radius: 32px;
  white-space: nowrap;
  transition: all var(--dur-fast);
}
.itin__act span { max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
.itin__act:hover { background: var(--jade-050); color: var(--jade-700); }
.itin__act--gold { color: var(--jade-700); }
.itin__act--gold:hover { background: var(--jade-050); color: var(--jade-700); }
.itin__act--danger { color: var(--danger); }
.itin__act--danger:hover { background: var(--cinnabar-soft); color: var(--danger); }
.itin__act:disabled { opacity: 0.6; }
.itin__state { display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 80px 20px; color: var(--text-3); }
.itin__stateacts { display: flex; gap: 8px; }

/* 导出抽屉 */
.itin__export { padding: 18px 16px calc(22px + env(safe-area-inset-bottom)); }
.itin__exporttitle { font-size: 16px; font-weight: 800; color: var(--ink-900); margin-bottom: 12px; }
.itin__exportopt {
  display: flex; align-items: center; gap: 13px; width: 100%;
  border: 1px solid var(--line-soft); background: var(--paper);
  border-radius: 14px; padding: 13px 15px; margin-bottom: 9px;
  cursor: pointer; text-align: left; color: var(--jade-700);
  transition: all var(--dur-fast);
}
.itin__exportopt:hover { border-color: var(--jade-400); background: var(--jade-050); }
.itin__exportopt:disabled { opacity: 0.6; }
.itin__exportopt div { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.itin__exportopt b { font-size: 14px; color: var(--ink-900); }
.itin__exportopt span { font-size: 12px; color: var(--text-3); }
.itin__exportopt > svg:last-child { color: var(--text-3); }

/* 分享管理抽屉 */
.itin__sharelink { margin-bottom: 12px; padding: 11px 13px; border: 1px solid var(--line-soft); border-radius: 12px; background: var(--paper); font-size: 12.5px; color: var(--ink-800); word-break: break-all; user-select: all; }
.itin__sharenote { margin-bottom: 14px; font-size: 13px; line-height: 1.6; color: var(--text-2); }

/* 对照卡抽屉 */
.itin__lcwrap { height: 88vh; display: flex; flex-direction: column; }
.itin__lchead { flex: none; display: flex; align-items: center; gap: 10px; padding: 12px 14px; border-bottom: 1px solid var(--line-soft); }
.itin__lchead b { flex: 1; font-size: 15px; color: var(--ink-900); }
.itin__lcclose { width: 44px; height: 44px; border-radius: 10px; border: 1px solid var(--line-strong); background: var(--surface); display: grid; place-items: center; cursor: pointer; color: var(--text-2); flex: none; }
.itin__lcwrap :deep(.lcpage) { min-height: 0; flex: 1; }
.itin__lcwrap :deep(.lc) { min-height: 0; height: 100%; }
</style>
