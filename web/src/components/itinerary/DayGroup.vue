<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { DayPlan } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { fxFromCny } from '@/utils/currency'
import Icon from '@/components/Icon.vue'
import OriginCard from './OriginCard.vue'
import StopTile from './StopTile.vue'
import LodgingHint from './LodgingHint.vue'

/* 一天一块：左侧固定窄列（日期块 + 蓝色时间轴 + 每行抵达时间），右侧一个景点一张卡。
   每一行都是 grid 的一行：左侧 railcell 与右侧卡片等高，所以节点/时间天然对齐卡片中线。
   长按景点卡可拖拽换序（本地数据），拖拽浮条上可直接删除。 */
const props = withDefaults(defineProps<{ day: DayPlan; isFirst?: boolean; editable?: boolean }>(), {
  isFirst: false, editable: false
})
const emit = defineEmits<{
  add: []
  editOrigin: []
  menu: [poiId: number]
  reorder: [fromIndex: number, toIndex: number]
  removeStop: [poiId: number]
}>()

const { t } = useI18n()
const auth = useAuthStore()

const seq = computed(() => String(props.day.day_index).padStart(2, '0'))
const today = new Date()
const todayISO = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`
/* 首日且日期不晚于今天 → 「今天」，其余显示 12.03 这样的月.日 */
const sub = computed(() => {
  if (props.isFirst && props.day.date <= todayISO) return t('itinerary.today')
  return props.day.date.slice(5).replace('-', '.')
})

/* 当日花费口径行：解析数据里的中文 cost_note（门票 + 交通 [+ 餐饮估算]）。
   老行程没有餐饮段 → 显示旧公式（餐饮未计入）；非中文界面就地换算本币估算。 */
const costNote = computed(() => {
  const note = props.day.cost_note ?? ''
  const m = note.match(/门票 ¥(\d+) \+ 交通估算 ¥(\d+)/)
  if (!m) return null
  const meal = note.match(/餐饮估算 ¥(\d+)-(\d+)/)
  return meal
    ? { ticket: m[1], transit: m[2], mealMin: meal[1], mealMax: meal[2], hasMeal: true }
    : { ticket: m[1], transit: m[2], mealMin: '0', mealMax: '0', hasMeal: false }
})
const costFx = computed(() => (costNote.value ? fxFromCny(props.day.cost_cny, auth.locale) : null))

/* 当天所在城市 → 住宿区域建议（信息层）：阳朔县/桂林市区可给建议，其它城市不显示 */
const lodgingCity = computed<'guilin' | 'yangshuo' | null>(() => {
  const addr = `${props.day.origin?.address ?? ''} ${props.day.stops[0]?.address_zh ?? ''}`
  if (addr.includes('阳朔')) return 'yangshuo'
  if (addr.includes('桂林')) return 'guilin'
  return null
})

const rows = computed(() => {
  const list: { key: string; kind: 'origin' | 'stop' | 'empty' | 'add'; time: string; poiId?: number; stopIndex?: number }[] = []
  if (props.day.origin || props.editable) list.push({ key: 'origin', kind: 'origin', time: '' })
  props.day.stops.forEach((s, i) => list.push({ key: String(s.poi_id), kind: 'stop', time: s.arrive, poiId: s.poi_id, stopIndex: i }))
  if (!props.day.stops.length) list.push({ key: 'empty', kind: 'empty', time: '' })
  else if (props.editable) list.push({ key: 'add', kind: 'add', time: '' })
  return list
})

/* ---- 长按拖拽换序 ---- */
const rootEl = ref<HTMLElement | null>(null)
const drag = ref<{ poiId: number; from: number; to: number; dy: number; step: number } | null>(null)
/* 按下时快照各卡基准中心：预览位移（transform）不参与落点判定，避免反馈循环 */
let baseCenters: number[] = []

/* 卡片 transform：拖拽卡跟随手指，其它卡按让位预览平移 */
function transformFor(stopIndex: number): string {
  const d = drag.value
  if (!d) return 'translateY(0px)'
  if (stopIndex === d.from) return `translateY(${d.dy}px)`
  return `translateY(${offsetFor(stopIndex)}px)`
}

/* 其它卡片的让位预览（标准 sortable 行为）：拖拽卡中心越过谁，谁就往空出的方向补一格。
   位移只看基准中心快照，避免 transform 参与判定形成反馈循环。 */
function offsetFor(stopIndex: number): number {
  const d = drag.value
  if (!d || stopIndex === d.from) return 0
  const dragCenter = baseCenters[d.from] + d.dy
  /* 向下拖：越过的卡上移补位；向上拖：未越过的卡下移让位 */
  if (stopIndex > d.from && passed(stopIndex, dragCenter, d.step)) return -d.step
  if (stopIndex < d.from && !passed(stopIndex, dragCenter, d.step)) return d.step
  return 0
}

/* 拖拽中心是否已越过第 i 张卡（带半格容差：进入对方卡位一半即换位，避免两卡完全重叠） */
function passed(i: number, dragCenter: number, step: number): boolean {
  return dragCenter > baseCenters[i] - step / 2
}

function updatePreview() {
  const d = drag.value
  if (!d) return
  const dragCenter = baseCenters[d.from] + d.dy
  let to = 0
  baseCenters.forEach((c, i) => {
    if (i !== d.from && passed(i, dragCenter, d.step)) to++
  })
  d.to = to
}

function beginPress(e: PointerEvent, stopIndex: number, poiId: number) {
  if (!props.editable || drag.value) return
  /* 用餐占位（poi_id < 0）是求解器插入的固定时段，不参与拖拽换序/删除 */
  if (poiId < 0) return
  if ((e.target as HTMLElement).closest('.tile__more, a, input')) return
  const el = e.currentTarget as HTMLElement
  const sx = e.clientX
  const sy = e.clientY
  let dragging = false
  const move = (ev: PointerEvent) => {
    if (!dragging) {
      if (Math.hypot(ev.clientX - sx, ev.clientY - sy) > 10) finish()
      return
    }
    ev.preventDefault()
    if (drag.value) {
      drag.value.dy = ev.clientY - sy
      updatePreview()
    }
  }
  const touchMove = (ev: TouchEvent) => { if (dragging) ev.preventDefault() }
  const timer = window.setTimeout(() => {
    const cells = Array.from(rootEl.value?.querySelectorAll<HTMLElement>('[data-stop-cell]') ?? [])
    baseCenters = cells.map(c => { const r = c.getBoundingClientRect(); return r.top + r.height / 2 })
    dragging = true
    drag.value = { poiId, from: stopIndex, to: stopIndex, dy: 0, step: el.getBoundingClientRect().height + 20 }
    navigator.vibrate?.(15)
    updatePreview()
  }, 350)
  function finish() {
    clearTimeout(timer)
    window.removeEventListener('pointermove', move)
    window.removeEventListener('pointerup', finish)
    window.removeEventListener('pointercancel', finish)
    window.removeEventListener('touchmove', touchMove)
    if (dragging) {
      const d = drag.value
      drag.value = null
      if (d && d.to !== d.from) emit('reorder', d.from, d.to)
    }
  }
  window.addEventListener('pointermove', move)
  window.addEventListener('pointerup', finish)
  window.addEventListener('pointercancel', finish)
  window.addEventListener('touchmove', touchMove, { passive: false })
}

function deleteDragging() {
  const d = drag.value
  drag.value = null
  if (d) emit('removeStop', d.poiId)
}
</script>

<template>
  <section ref="rootEl" class="dgrp">
    <template v-for="(row, i) in rows" :key="row.key">
      <!-- 左列：日期块只在第一行；每个景点把抵达时间写在蓝色时间线上 -->
      <div class="dgrp__railcell">
        <div v-if="i === 0" class="dgrp__date">
          <span class="dgrp__num num">{{ seq }}</span>
          <span class="dgrp__sub num">{{ sub }}</span>
        </div>
        <span v-if="row.time" class="dgrp__time num" :title="$t('itinerary.arrive') + ' ' + row.time">{{ row.time }}</span>
        <span class="dgrp__dot" />
      </div>

      <!-- 右列：一张卡一个容器；景点卡支持长按拖拽 -->
      <div
        class="dgrp__cardcell"
        :class="{ 'is-dragging': drag?.poiId === row.poiId }"
        :data-stop-cell="row.stopIndex"
        :style="row.kind === 'stop' ? { transform: transformFor(row.stopIndex ?? -1) } : undefined"
        @pointerdown="row.kind === 'stop' && row.poiId != null && beginPress($event, row.stopIndex ?? 0, row.poiId)"
      >
        <div v-if="row.kind === 'origin'" class="dgrp__originwrap">
          <OriginCard
            :origin="day.origin" :editable="editable"
            @edit="emit('editOrigin')"
          />
          <LodgingHint :city-key="lodgingCity" />
        </div>
        <StopTile
          v-else-if="row.kind === 'stop' && row.poiId != null"
          :stop="day.stops.find(s => s.poi_id === row.poiId)!" :editable="editable"
          @menu="emit('menu', row.poiId!)"
        />
        <div v-else-if="row.kind === 'empty'" class="dgrp__empty">
          <span>{{ $t('itinerary.dayEmpty') }}</span>
          <button v-if="editable" type="button" class="btn btn--ghost btn--sm" @click="emit('add')">
            <Icon name="plus" :size="13" /> {{ $t('itinerary.addSpot') }}
          </button>
        </div>
        <button v-else-if="row.kind === 'add'" type="button" class="dgrp__add" @click="emit('add')">
          <Icon name="plus" :size="13" /> {{ $t('itinerary.addPoi') }}
        </button>
      </div>
    </template>

    <!-- 当日花费口径（门票 + 交通 [+ 餐饮估算]）与非中文界面下的本币估算 -->
    <div v-if="costNote" class="dgrp__costnote">
      <span>{{ $t('itinerary.costNote') }}：{{ $t(costNote.hasMeal ? 'itinerary.costFormula' : 'itinerary.costFormulaNoMeal', costNote) }}</span>
      <span v-if="costFx" class="dgrp__costfx num">{{ costFx.text }} · {{ $t('currency.reference', { date: costFx.capturedAt }) }}</span>
    </div>

    <!-- 拖拽中的浮条：提示 + 可选删除 -->
    <div v-if="drag" class="dragbar">
      <span>{{ $t('itinerary.dragHint') }}</span>
      <button type="button" class="dragbar__del" @pointerdown.stop @click="deleteDragging">
        {{ $t('common.delete') }}
      </button>
    </div>
  </section>
</template>

<style scoped>
.dgrp {
  display: grid;
  grid-template-columns: 62px minmax(0, 1fr);
  column-gap: 12px;
  row-gap: 20px;
  position: relative;
}
/* 蓝色时间轴：贴在左列最左侧，从日期块到当天最后一张卡贯穿 */
.dgrp::before {
  content: '';
  position: absolute;
  left: 8px; top: 0; bottom: 0;
  width: 1px;
  background: var(--jade-200);
  border-radius: 1px;
}
/* 左列单元格与右侧卡片等高：时间/节点用绝对定位落在中线，自动对齐卡片中线 */
.dgrp__railcell { position: relative; min-width: 0; }
.dgrp__date {
  /* 顶部对齐 + 紧凑尺寸：保证与「抵达时间」（卡片中线）永不重叠，
     即使该天没有出发地、第一行直接是景点卡 */
  position: absolute;
  top: 0; left: 16px;
  width: 46px;
  display: flex; flex-direction: column; align-items: center;
  padding: 2px 0 3px;
  border-radius: 11px;
  background: var(--surface);
  box-shadow: inset 0 0 0 1px var(--line);
}
.dgrp__num { font-family: var(--font-display); font-size: 15px; font-weight: 800; line-height: 1.1; color: var(--ink-900); }
.dgrp__sub { font-size: 10px; line-height: 1.2; color: var(--text-3); }
.dgrp__time {
  position: absolute;
  top: 50%; left: 17px;
  transform: translateY(-50%);
  font-size: 11px; font-weight: 700;
  color: var(--jade-700);
  white-space: nowrap;
}
.dgrp__dot {
  position: absolute;
  top: 50%; left: 8px;
  width: 7px; height: 7px;
  margin: -3.5px 0 0 -3.5px;
  border-radius: 50%;
  background: var(--jade-600);
}
.dgrp__cardcell {
  min-width: 0;
  transition: transform 160ms var(--ease-out);
}
.dgrp__originwrap { display: flex; flex-direction: column; align-items: flex-start; gap: 8px; min-width: 0; }
.dgrp__originwrap :deep(.oc) { width: 100%; }
.dgrp__cardcell.is-dragging {
  position: relative;
  z-index: 5;
  transition: none;
  border-radius: 16px;
  box-shadow: var(--shadow-3);
}
.dgrp__empty {
  display: flex; flex-direction: column; align-items: flex-start; gap: 8px;
  padding: 14px;
  border-radius: 16px;
  border: 1px dashed var(--line-strong);
  background: transparent;
  font-size: 12.5px; color: var(--text-3);
}
.dgrp__costnote {
  grid-column: 1 / -1;
  display: flex; flex-direction: column; gap: 2px;
  /* 对齐右侧卡片列（左列 62px + 列间距 12px），不再挤进时间轴窄列 */
  margin-top: 10px;
  padding-left: 74px;
  font-size: 12px; color: var(--text-3);
}
@media (max-width: 359px) {
  .dgrp__costnote { padding-left: 66px; }
}
.dgrp__costfx { color: var(--jade-700); }
.dgrp__add {
  display: flex; align-items: center; justify-content: center; gap: 5px;
  width: 100%; min-height: 40px;
  border: 1px dashed var(--jade-300);
  border-radius: 14px;
  background: transparent;
  color: var(--jade-700);
  font-size: 12.5px; font-weight: 700;
  cursor: pointer;
  transition: background var(--dur-fast), border-color var(--dur-fast);
}
.dgrp__add:hover { background: var(--jade-050); border-color: var(--jade-500); }

/* 拖拽浮条 */
.dragbar {
  position: fixed;
  left: 50%; bottom: calc(env(safe-area-inset-bottom, 0px) + 84px);
  transform: translateX(-50%);
  z-index: 90;
  display: flex; align-items: center; gap: 12px;
  padding: 8px 8px 8px 14px;
  border-radius: 999px;
  background: var(--ink-900);
  color: var(--text-inverse);
  font-size: 12px; font-weight: 600;
  box-shadow: var(--shadow-2);
  white-space: nowrap;
}
.dragbar__del {
  border: none; border-radius: 999px;
  background: var(--cinnabar); color: #ffffff;
  font-size: 12px; font-weight: 700;
  padding: 6px 12px; cursor: pointer;
}
</style>
