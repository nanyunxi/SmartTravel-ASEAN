<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import html2canvas from 'html2canvas'
import { api } from '@/api/client'
import { usePlanStore } from '@/stores/plan'
import { useAuthStore } from '@/stores/auth'
import { useLocaleStore } from '@/stores/locale'
import { useUiStore } from '@/stores/ui'
import Icon from '@/components/Icon.vue'
import TrustBadge from '@/components/TrustBadge.vue'
import DayPanel from '@/components/DayPanel.vue'
import LangSwitch from '@/components/LangSwitch.vue'
import PoiPicker from '@/components/PoiPicker.vue'
import FeedbackSheet from '@/components/FeedbackSheet.vue'

const route = useRoute()
const router = useRouter()
const plan = usePlanStore()
const auth = useAuthStore()
const localeStore = useLocaleStore()
const ui = useUiStore()

const planEl = ref<HTMLElement | null>(null)
const pickerDay = ref<number | null>(null)
const feedbackPoi = ref<number | null>(null)
const exporting = ref(false)
const showTrustDetail = ref(false)

const it = computed(() => plan.current)
const isAnon = computed(() => !!it.value?.guest_id && !it.value?.user_id)
const excludeIds = computed(() => it.value?.plan_json.days.flatMap(d => d.stops.map(s => s.poi_id)) ?? [])
const diffNote = computed(() => plan.diff ? plan.diff.note[localeStore.locale] ?? plan.diff.note.en : '')
const feedbackFactId = computed(() => {
  if (!it.value || feedbackPoi.value == null) return null
  const stop = it.value.plan_json.days.flatMap(d => d.stops).find(s => s.poi_id === feedbackPoi.value)
  return stop?.citations[0]?.fact_id ?? null
})
const feedbackOriginal = computed(() => {
  if (!it.value || feedbackPoi.value == null) return ''
  const stop = it.value.plan_json.days.flatMap(d => d.stops).find(s => s.poi_id === feedbackPoi.value)
  return stop ? `${stop.name_zh} · ${stop.arrive}–${stop.leave}` : ''
})

onMounted(() => {
  try {
    plan.load(Number(route.params.id))
  } catch (e) {
    ui.errToast(e)
  }
})

function toggleLock(poiId: number, dayIndex: number) {
  const stop = it.value?.plan_json.days[dayIndex - 1]?.stops.find(s => s.poi_id === poiId)
  if (!stop) return
  const r = plan.replan({ type: stop.locked ? 'unlock' : 'lock', poi_id: poiId, day_index: dayIndex })
  if (r) ui.toast(diffNote.value || 'OK', 'success')
}
async function removeStop(poiId: number, dayIndex: number) {
  const stop = it.value?.plan_json.days[dayIndex - 1]?.stops.find(s => s.poi_id === poiId)
  const ok = await ui.confirm('', tConfirm(stop?.name_zh ?? ''))
  if (!ok) return
  const r = plan.replan({ type: 'remove_poi', poi_id: poiId, day_index: dayIndex })
  if (r) ui.toast(diffNote.value || 'OK', 'success')
}
function tConfirm(name: string) {
  return localeStore.locale === 'zh-CN' ? `去掉「${name}」？只重算当天，其余天不动。`
    : localeStore.locale === 'vi-VN' ? `Bỏ "${name}"? Chỉ tính lại ngày đó.`
      : localeStore.locale === 'th-TH' ? `เอา "${name}" ออก? คำนวณใหม่เฉพาะวันนั้น`
        : `Remove "${name}"? Only that day is recomputed.`
}
function addPoi(poiId: number) {
  if (pickerDay.value == null) return
  const r = plan.replan({ type: 'add_poi', poi_id: poiId, day_index: pickerDay.value })
  pickerDay.value = null
  if (r) ui.toast(diffNote.value || 'OK', 'success')
}
async function claim() {
  if (!auth.isLoggedIn) {
    router.push(`/login?next=/itinerary/${it.value?.id}`)
    return
  }
  try {
    await plan.claim()
    ui.toastKey('itinerary.claimOk', 'success')
  } catch (e) { ui.errToast(e) }
}
async function share() {
  if (!it.value) return
  const url = `${location.origin}/share/${it.value.share_token}`
  try {
    await navigator.clipboard.writeText(url)
    ui.toastKey('itinerary.shareCopied', 'success')
  } catch {
    window.prompt('Copy link', url)
  }
}
async function exportImage() {
  if (!planEl.value || exporting.value) return
  exporting.value = true
  try {
    const canvas = await html2canvas(planEl.value, { backgroundColor: '#f6f2e9', scale: 2, useCORS: true, logging: false })
    const a = document.createElement('a')
    a.download = `zhiyou-itinerary-v${it.value?.version ?? 1}.png`
    a.href = canvas.toDataURL('image/png')
    a.click()
    ui.toastKey('itinerary.exportImage', 'success')
  } catch {
    ui.toastKey('errors.generic', 'fail')
  } finally { exporting.value = false }
}
function exportText() {
  if (!it.value) return
  const text = api.exportText(it.value, localeStore.locale)
  const blob = new Blob([text], { type: 'text/plain;charset=utf-8' })
  const a = document.createElement('a')
  a.download = `zhiyou-itinerary-v${it.value.version}.txt`
  a.href = URL.createObjectURL(blob)
  a.click()
  URL.revokeObjectURL(a.href)
}
</script>

<template>
  <div class="itin" v-if="it">
    <header class="topbar itin__top">
      <button class="topbar__back" @click="router.back()"><Icon name="back" :size="16" /></button>
      <div class="topbar__title">{{ it.title }}</div>
      <span class="tag tag--ghost num">v{{ it.version }}</span>
    </header>

    <div class="itin__body" ref="planEl">
      <!-- 可信度头 -->
      <section class="itin__trust card">
        <div class="itin__trustrow">
          <TrustBadge :status="it.status" />
          <LangSwitch compact />
        </div>
        <button class="itin__trustdetail" @click="showTrustDetail = !showTrustDetail">
          <Icon name="eye" :size="13" />
          {{ $t('itinerary.trustHead') }}
          <Icon name="chevron" :size="12" :style="{ transform: showTrustDetail ? 'rotate(90deg)' : 'none' }" />
        </button>
        <div v-if="showTrustDetail" class="itin__trustlist">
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

      <!-- 逐日 -->
      <div class="itin__days anim-stagger">
        <DayPanel
          v-for="d in it.plan_json.days" :key="d.day_index"
          :day="d" :editable="true"
          @lock="pid => toggleLock(pid, d.day_index)"
          @remove="pid => removeStop(pid, d.day_index)"
          @feedback="pid => feedbackPoi = pid"
          @add="pickerDay = d.day_index"
        />
      </div>

      <p class="demo-note">{{ $t('app.demoNote') }}</p>
    </div>

    <!-- 操作栏 -->
    <div class="itin__actions">
      <button class="itin__act itin__act--seal" @click="router.push(`/itinerary/${it.id}/local-card`)">
        <Icon name="doc" :size="17" /><span>{{ $t('itinerary.localCard') }}</span>
      </button>
      <button class="itin__act" @click="share">
        <Icon name="share" :size="17" /><span>{{ $t('itinerary.share') }}</span>
      </button>
      <button class="itin__act" :disabled="exporting" @click="exportImage">
        <Icon name="image" :size="17" /><span>{{ exporting ? '…' : $t('itinerary.exportImage') }}</span>
      </button>
      <button class="itin__act" @click="exportText">
        <Icon name="download" :size="17" /><span>{{ $t('itinerary.exportText') }}</span>
      </button>
      <button class="itin__act" @click="plan.saveOffline()">
        <Icon name="offline" :size="17" /><span>{{ $t('itinerary.offlineSave') }}</span>
      </button>
    </div>

    <PoiPicker :show="pickerDay != null" :exclude-ids="excludeIds" @update:show="v => { if (!v) pickerDay = null }" @pick="addPoi" />
    <FeedbackSheet :show="feedbackPoi != null" :fact-id="feedbackFactId" :original="feedbackOriginal" :itinerary-id="it.id" @update:show="v => { if (!v) feedbackPoi = null }" />
  </div>
  <div v-else class="itin__missing">
    <p>{{ $t('itinerary.noItinerary') }}</p>
    <button class="btn btn--ghost" @click="router.push('/')">{{ $t('common.back') }}</button>
  </div>
</template>

<style scoped>
.itin { min-height: 100vh; display: flex; flex-direction: column; background: var(--paper); }
.itin__top { position: sticky; top: 0; z-index: 50; }
.itin__body { flex: 1; max-width: var(--app-max); margin: 0 auto; width: 100%; padding: 14px 14px 110px; }
.itin__trust { padding: 12px 14px; margin-bottom: 12px; }
.itin__trustrow { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
.itin__trustdetail { display: inline-flex; align-items: center; gap: 6px; margin-top: 9px; border: none; background: none; padding: 0; font-size: 12px; font-weight: 700; color: var(--river-blue-deep); cursor: pointer; }
.itin__trustlist { margin-top: 10px; display: flex; flex-direction: column; gap: 7px; }
.itin__trustitem { display: flex; }
.itin__dropped { font-size: 12px; color: var(--text-2); background: var(--paper); border-radius: 8px; padding: 8px 10px; }
.itin__dropped b { font-size: 11.5px; color: var(--text-3); display: block; margin-bottom: 3px; }
.itin__dropped p { margin: 2px 0; }
.itin__relax { display: flex; flex-wrap: wrap; gap: 5px; }
.itin__claim {
  display: flex; align-items: center; gap: 9px;
  background: linear-gradient(150deg, var(--amber-soft), #fdf6e6);
  border: 1px solid #ecd9ae;
  border-radius: var(--r-md);
  padding: 10px 12px; margin-bottom: 12px;
  font-size: 12.5px; color: var(--amber-deep); font-weight: 600;
}
.itin__claim span { flex: 1; }
.itin__diff { padding: 11px 14px; margin-bottom: 12px; border-left: 3px solid var(--river-blue); }
.itin__diffhead { display: flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 800; color: var(--river-blue-deep); margin-bottom: 4px; }
.itin__diff p { font-size: 13.5px; color: var(--text); line-height: 1.6; }
.itin__diffstats { display: flex; gap: 6px; margin-top: 8px; flex-wrap: wrap; }
.itin__days { display: flex; flex-direction: column; gap: 14px; }
.itin__actions {
  position: fixed; bottom: 0; left: 50%; transform: translateX(-50%);
  width: 100%; max-width: var(--app-max);
  display: flex; gap: 4px;
  background: color-mix(in srgb, var(--surface) 94%, transparent);
  backdrop-filter: blur(14px);
  border-top: 1px solid var(--line-soft);
  padding: 8px 8px calc(8px + env(safe-area-inset-bottom));
  z-index: 60;
}
.itin__act {
  flex: 1; display: flex; flex-direction: column; align-items: center; gap: 3px;
  border: none; background: none; cursor: pointer;
  color: var(--text-2); font-size: 10px; font-weight: 700;
  padding: 5px 2px; border-radius: 10px;
  transition: all var(--dur-fast);
}
.itin__act:hover { background: var(--jade-050); color: var(--jade-700); }
.itin__act--seal { color: var(--cinnabar); }
.itin__act--seal:hover { background: var(--cinnabar-soft); color: var(--cinnabar-deep); }
.itin__act:disabled { opacity: 0.5; }
.itin__missing { display: flex; flex-direction: column; align-items: center; gap: 14px; padding: 80px 20px; color: var(--text-3); }
</style>