<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Popup as VanPopup } from 'vant'
import { api } from '@/api/client'
import type { Itinerary, PlacementSlot } from '@/api/types'
import { usePlanStore } from '@/stores/plan'
import { useWaypointStore, type PendingWaypoint } from '@/stores/waypoints'

/* 途经点放置询问抽屉（全局挂载在 App.vue）。
   触发：waypoints.pending 非空（beginAdd 设置）。
   用户可能有两个以上行程：顶部先选「加到哪个行程」（默认最近查看的），
   再选「哪一天 + 上午/中午/晚上」——AI 推荐按所选行程给出，
   用户可逐项修改；「按 AI 推荐来」一键还原推荐值。 */

type Row = {
  wp: PendingWaypoint
  day: number
  slot: PlacementSlot | null
  reason: string
  suggestedDay: number
  suggestedSlot: PlacementSlot
}

const { t } = useI18n()
const waypoints = useWaypointStore()
const plan = usePlanStore()

const rows = ref<Row[]>([])
const loadingSuggest = ref(false)
/* 可选的目标行程列表（登录用户；游客/单行程时不显示选择器） */
const targets = ref<Itinerary[]>([])
const targetId = ref<number | null>(null)

const visible = computed(() => !!waypoints.pending && waypoints.pending.length > 0)
/* 天数跟随所选目标行程（未加载的行程读列表缓存里的 plan_json） */
const dayCount = computed(() => {
  if (targetId.value != null && targetId.value !== plan.current?.id) {
    return targets.value.find(x => x.id === targetId.value)?.plan_json.days.length
      ?? plan.current?.plan_json.days.length ?? 1
  }
  return plan.current?.plan_json.days.length ?? 1
})
const showTargets = computed(() => targets.value.length > 1)

const SLOT_KEYS: Array<{ key: PlacementSlot; label: string }> = [
  { key: 'morning', label: 'waypoints.slotMorning' },
  { key: 'noon', label: 'waypoints.slotNoon' },
  { key: 'evening', label: 'waypoints.slotEvening' }
]

function clampDay(n: number) {
  return Math.min(Math.max(1, Math.round(n)), dayCount.value)
}

function targetTitle(it: Itinerary): string {
  const days = it.plan_json.days.length
  const dest = (it.request_json?.destination as string[] | undefined) ?? []
  return `${it.title} · ${dest.join('、')} ${days}天`
}

async function loadSuggestions() {
  const pending = waypoints.pending
  if (!pending || !pending.length) return
  rows.value = pending.map(wp => ({ wp, day: 1, slot: null, reason: '', suggestedDay: 1, suggestedSlot: 'morning' as PlacementSlot }))
  const tid = targetId.value
  if (tid == null) return
  loadingSuggest.value = true
  try {
    const r = await api.suggestPlacement(tid, pending.map(x => x.poiId))
    const byPoi = new Map(r.placements.map(s => [s.poi_id, s]))
    rows.value = rows.value.map(row => {
      const s = byPoi.get(row.wp.poiId)
      if (!s) return row
      return { ...row, day: clampDay(s.day_index), slot: s.slot, reason: s.reason, suggestedDay: clampDay(s.day_index), suggestedSlot: s.slot }
    })
  } catch {
    /* 拿不到 AI 建议：保持「第 1 天 + 上午」默认，不阻断添加流程 */
  } finally {
    loadingSuggest.value = false
  }
}

watch(() => waypoints.pending, async (pending) => {
  if (!pending || !pending.length) return
  // 目标行程列表：登录用户的全部行程；默认选中当前正在看的那个
  targets.value = api.listMyItineraries()
  targetId.value = waypoints.targetId ?? plan.current?.id ?? targets.value[0]?.id ?? null
  await loadSuggestions()
})

async function onTargetChange(id: number) {
  targetId.value = id
  await waypoints.selectTarget(id)
  await loadSuggestions()
}

function shiftDay(row: Row, delta: number) {
  row.day = clampDay(row.day + delta)
}

function applyRecommendation() {
  rows.value = rows.value.map(r => ({ ...r, day: r.suggestedDay, slot: r.suggestedSlot }))
}

async function confirm() {
  const choices = rows.value.map(r => ({
    poiId: r.wp.poiId,
    item: r.wp.item,
    day_index: r.day,
    slot: r.slot ?? undefined
  }))
  await waypoints.confirmPlacement(choices)
}

function close() {
  waypoints.cancelPlacement()
}
</script>

<template>
  <van-popup :show="visible" position="bottom" round @update:show="$event ? null : close()">
    <div class="plc">
      <div class="plc__title">{{ $t('waypoints.placementTitle') }}</div>
      <div class="plc__sub">{{ $t('waypoints.placementSub') }}</div>

      <!-- 目标行程选择：多行程时显示 -->
      <div v-if="showTargets" class="plc__targets">
        <div class="plc__tlabel">{{ $t('waypoints.targetTitle') }}</div>
        <button
          v-for="it in targets" :key="it.id" type="button"
          class="plc__target" :class="{ 'plc__target--on': it.id === targetId }"
          @click="onTargetChange(it.id)"
        >
          <span class="plc__tname">{{ targetTitle(it) }}</span>
          <span v-if="it.id === targetId" class="plc__tcheck">✓</span>
        </button>
      </div>

      <div v-if="loadingSuggest" class="plc__loading">{{ $t('waypoints.placementLoading') }}</div>

      <div v-for="(row, i) in rows" :key="row.wp.poiId" class="plc__row">
        <div class="plc__name">
          <span class="plc__idx">{{ i + 1 }}</span>
          {{ row.wp.item.name }}
        </div>
        <div class="plc__day">
          <button type="button" class="plc__daybtn" :disabled="row.day <= 1" :aria-label="$t('waypoints.dayPrev')" @click="shiftDay(row, -1)">−</button>
          <span class="plc__dayval">{{ $t('itinerary.dayN', { n: row.day }) }}</span>
          <button type="button" class="plc__daybtn" :disabled="row.day >= dayCount" :aria-label="$t('waypoints.dayNext')" @click="shiftDay(row, 1)">+</button>
        </div>
        <div class="plc__slots">
          <button
            v-for="s in SLOT_KEYS" :key="s.key" type="button"
            class="plc__slot" :class="{ 'plc__slot--on': row.slot === s.key }"
            @click="row.slot = row.slot === s.key ? null : s.key"
          >{{ $t(s.label) }}</button>
          <span v-if="!row.slot" class="plc__any">{{ $t('waypoints.slotAny') }}</span>
        </div>
        <div v-if="row.reason" class="plc__reason">{{ row.reason }}</div>
      </div>

      <div class="plc__foot">
        <button type="button" class="plc__btn plc__btn--ghost" :disabled="loadingSuggest" @click="applyRecommendation">
          {{ $t('waypoints.useRecommendation') }}
        </button>
        <button type="button" class="plc__btn plc__btn--primary" :disabled="waypoints.placing" @click="confirm">
          {{ waypoints.placing ? $t('waypoints.placing') : $t('waypoints.placementConfirm') }}
        </button>
      </div>
    </div>
  </van-popup>
</template>

<style scoped>
.plc { padding: 20px 18px calc(20px + env(safe-area-inset-bottom, 0px)); max-height: 72vh; overflow-y: auto; }
.plc__title { font-family: var(--font-display); font-weight: 900; font-size: 17px; color: var(--ink-900); }
.plc__sub { font-size: 12.5px; color: var(--text-2); margin-top: 4px; }
.plc__loading { font-size: 12px; color: var(--text-3); margin-top: 8px; }
.plc__targets { margin-top: 12px; display: flex; flex-direction: column; gap: 6px; }
.plc__tlabel { font-size: 12px; font-weight: 700; color: var(--text-2); margin-bottom: 2px; }
.plc__target { display: flex; align-items: center; justify-content: space-between; gap: 8px; text-align: left;
  border: 1.5px solid var(--line-strong); background: var(--surface); border-radius: 10px; padding: 9px 12px; min-height: 44px; cursor: pointer; }
.plc__target--on { border-color: var(--jade-600, var(--jade-500)); background: var(--jade-soft, var(--paper)); }
.plc__tname { font-size: 13px; font-weight: 600; color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.plc__tcheck { flex: none; color: var(--jade-deep, var(--jade-500)); font-weight: 900; }
.plc__row { border: 1.5px solid var(--line-soft); border-radius: 12px; background: var(--surface); padding: 10px 12px; margin-top: 10px; }
.plc__name { font-size: 14px; font-weight: 700; color: var(--ink-900); display: flex; align-items: center; gap: 8px; }
.plc__idx { flex: none; width: 20px; height: 20px; border-radius: 10px; background: var(--paper); color: var(--text-2); font-size: 12px; font-weight: 700; display: inline-flex; align-items: center; justify-content: center; }
.plc__day { display: flex; align-items: center; gap: 10px; margin-top: 8px; }
.plc__daybtn { width: 34px; height: 34px; border: 1.5px solid var(--line-strong); border-radius: 10px; background: var(--surface); font-size: 16px; font-weight: 700; color: var(--text-2); cursor: pointer; }
.plc__daybtn:disabled { opacity: 0.4; cursor: default; }
.plc__dayval { min-width: 72px; text-align: center; font-size: 13px; font-weight: 700; color: var(--text); }
.plc__slots { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 8px; }
.plc__slot { border: 1.5px solid var(--line-strong); background: var(--surface); border-radius: 999px; padding: 6px 14px; min-height: 34px; font-size: 12.5px; font-weight: 600; color: var(--text-2); cursor: pointer; }
.plc__slot--on { border-color: var(--jade-600, var(--jade-500)); color: var(--jade-deep, var(--jade-500)); background: var(--jade-soft, var(--paper)); }
.plc__any { font-size: 12px; color: var(--text-3); }
.plc__reason { font-size: 12px; color: var(--text-3); margin-top: 8px; line-height: 1.5; }
.plc__foot { display: flex; gap: 10px; margin-top: 14px; }
.plc__btn { flex: 1; min-height: 46px; border-radius: 14px; font-size: 14px; font-weight: 700; cursor: pointer; }
.plc__btn--ghost { border: 1.5px solid var(--line-strong); background: var(--surface); color: var(--text-2); }
.plc__btn--primary { border: 0; background: var(--mini-primary-deep, #1467e6); color: #fff; }
.plc__btn:disabled { opacity: 0.55; cursor: default; }
</style>
