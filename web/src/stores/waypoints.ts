import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { api } from '@/api/client'
import type { PlacementSlot, Stop } from '@/api/types'
import { getScenicDistrictSlug, getScenicId, type ScenicRecord } from '@/data/scenic'
import { i18n } from '@/i18n'
import { usePlanStore } from './plan'
import { useUiStore } from './ui'

export type Waypoint = {
  scenicId: string
  cityKey: string
  districtSlug: string
  district: string
  name: string
}

/* 待放置的途经点：poiId 是匹配到的后端 POI（replan 必须用它， scenicId 是前端本地库 id） */
export type PendingWaypoint = { item: Waypoint; poiId: number }
export type PlacementChoice = { poiId: number; item: Waypoint; day_index: number; slot?: PlacementSlot }

type ToggleResult = 'selected' | 'removed' | 'limit' | 'in-itinerary'
const STORAGE_KEY = 'zhiyou.v1.waypoints'
const MAX_SELECTED = 8

function normalizeName(value: string) {
  return value.normalize('NFKC').replace(/[\s·•—–_-]+/g, '').replace(/(风景区|景区|旅游区|度假区)+$/, '')
}

function loadSaved() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return { selected: [] as Waypoint[], added: [] as Waypoint[] }
    const parsed = JSON.parse(raw) as { selected?: Waypoint[]; added?: Waypoint[] }
    return { selected: Array.isArray(parsed.selected) ? parsed.selected : [], added: Array.isArray(parsed.added) ? parsed.added : [] }
  } catch {
    return { selected: [] as Waypoint[], added: [] as Waypoint[] }
  }
}

function waypointFromRecord(record: ScenicRecord, cityKey: string): Waypoint {
  return {
    scenicId: getScenicId(record),
    cityKey,
    districtSlug: getScenicDistrictSlug(record),
    district: record.district,
    name: record.name
  }
}

function sameName(a: string, b: string) {
  const left = normalizeName(a)
  const right = normalizeName(b)
  return left === right || left.includes(right) || right.includes(left)
}

export const useWaypointStore = defineStore('waypoints', () => {
  const saved = loadSaved()
  const selected = ref<Waypoint[]>(saved.selected)
  const added = ref<Waypoint[]>(saved.added)
  const removedFromPlan = ref(new Set<string>())
  const plan = usePlanStore()
  const ui = useUiStore()

  const currentStops = computed<Stop[]>(() => plan.current?.plan_json.days.flatMap(day => day.stops) ?? [])
  const selectedCount = computed(() => selected.value.length)

  watch([selected, added], () => {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify({ selected: selected.value, added: added.value })) } catch { /* 内存态仍可用 */ }
  }, { deep: true })
  watch(() => plan.current?.id, () => removedFromPlan.value.clear())

  function currentStop(item: Waypoint) {
    if (removedFromPlan.value.has(item.scenicId)) return undefined
    return currentStops.value.find(stop => sameName(stop.name_zh, item.name))
  }

  function matchingPoi(item: Waypoint) {
    return api.listPois('scenic').find(poi => sameName(poi.name_zh, item.name))
  }

  function isInItinerary(item: Waypoint) {
    return added.value.some(savedItem => savedItem.scenicId === item.scenicId) || !!currentStop(item)
  }

  function isSelected(item: Waypoint) {
    return selected.value.some(savedItem => savedItem.scenicId === item.scenicId)
  }

  function isDisabled(item: Waypoint) {
    return isInItinerary(item) || (selected.value.length >= MAX_SELECTED && !isSelected(item))
  }

  function toggle(item: Waypoint): ToggleResult {
    if (isInItinerary(item)) return 'in-itinerary'
    const index = selected.value.findIndex(savedItem => savedItem.scenicId === item.scenicId)
    if (index >= 0) {
      selected.value.splice(index, 1)
      return 'removed'
    }
    if (selected.value.length >= MAX_SELECTED) {
      ui.toast(i18n.global.t('waypoints.limit', { n: MAX_SELECTED }))
      return 'limit'
    }
    selected.value.push(item)
    if (selected.value.length === MAX_SELECTED) {
      ui.toast(i18n.global.t('waypoints.limit', { n: MAX_SELECTED }))
    }
    return 'selected'
  }

  function clear() {
    selected.value = []
  }

  /* ---------- 添加途经点：放置询问流程 ---------- */
  /* 旧行为的问题：addOne/addSelected 静默「收藏 + 尝试重排」，不问用户加到哪天，
     服务端默认塞进第 1 天；POI 匹配失败时连重排都不发生，用户毫无感知。
     新流程：有当前行程时先弹出放置询问（默认 AI 推荐的天/时段，可改可跳过），
     确认后带 day_index + slot 重排；匹配不到后端点位时明确提示只收藏不排程。 */

  /** 待放置列表（非 null 时由 WaypointPlacementSheet 弹出询问） */
  const pending = ref<PendingWaypoint[] | null>(null)
  /** 放置中的重排（sheet 显示 loading，防重复提交） */
  const placing = ref(false)

  function saveOnly(items: Waypoint[]) {
    for (const it of items) {
      removedFromPlan.value.delete(it.scenicId)
      if (!added.value.some(a => a.scenicId === it.scenicId)) added.value.push(it)
    }
  }

  /* 城市守卫（实测反馈）：途径点应限定在行程游玩的城市——
     在桂林的行程里把南宁的景区塞进某一天，求解器必然失败（跨城接驳数小时），
     用户只看到一句报错。这里在前端就拦下并明确告知。
     行程未指定城市、或后端数据缺城市字段时不拦（向后兼容）。 */
  function cityMatches(poiCity: string | undefined | null, dest: string[]): boolean {
    if (!poiCity) return true
    const names = (dest || []).filter(Boolean)
    if (!names.length) return true
    return names.some(n => poiCity.startsWith(n.slice(0, 2)) || n.startsWith(poiCity.slice(0, 2)))
  }

  function beginAdd(items: Waypoint[]) {
    const list = items.filter(i => !isInItinerary(i))
    if (!list.length) return
    if (!plan.current) {
      // 没有当前行程（游客 / 尚未生成行程）：保持旧行为——只收藏不排程
      saveOnly(list)
      ui.toast(i18n.global.t('waypoints.added', { n: list.length }), 'success')
      return
    }
    // 目标行程默认 = 最近查看的；对话框里可改选（多行程场景）
    targetId.value = plan.current.id
    const pendingList: PendingWaypoint[] = []
    let unmatched = 0
    for (const item of list) {
      const poi = matchingPoi(item)
      if (poi) pendingList.push({ item, poiId: poi.id })
      else {
        unmatched += 1
        saveOnly([item])
      }
    }
    if (unmatched) {
      ui.toast(i18n.global.t('waypoints.notCataloged', { n: unmatched }))
    }
    // 跨城检查不在 beginAdd 做：目标行程可在放置对话框里改选（不同行程目的地不同），
    // 硬拦会把「选另一个行程后其实合法」的点挡掉——守卫在 confirmPlacement 按最终目标判断。
    if (pendingList.length) pending.value = pendingList
  }

  /** 待放置的目标行程（用户可能有多个行程：默认最近查看的，对话框里可改选） */
  const targetId = ref<number | null>(null)

  function cancelPlacement() {
    pending.value = null
    targetId.value = null
  }

  /** 切换目标行程并加载（对话框里改选时调用；已经是目标则不动） */
  async function selectTarget(id: number) {
    targetId.value = id
    if (plan.current?.id !== id) await plan.load(id)
  }

  /* 重排成功后，从更新后的行程里取新点位的实际落位（哪天、几点到几点）。
     放置对话框里用户选的天/时段只是意图——时段放不下、放宽上限都会让
     求解器给出不同的最终位置，必须回显实际结果，用户才知道加到了哪（实测反馈）。 */
  function placedStop(poiId: number): { day: number; arrive: string; leave: string } | null {
    for (const day of plan.current?.plan_json.days ?? []) {
      const s = day.stops.find(x => x.poi_id === poiId)
      if (s) return { day: day.day_index, arrive: s.arrive, leave: s.leave }
    }
    return null
  }

  async function confirmPlacement(choices: PlacementChoice[]) {
    pending.value = null
    placing.value = true
    try {
      // 目标行程：对话框里选的（可能不是最近查看的那个）——重排前必须加载到位
      if (targetId.value && plan.current?.id !== targetId.value) {
        await plan.load(targetId.value)
      }
      // 城市守卫按**目标行程**的目的地判断（选了别的行程，目的地随之改变）
      const dest: string[] = (plan.current?.request_json?.destination as string[] | undefined) ?? []
      let skipped = 0
      for (const c of choices) {
        const poi = matchingPoi(c.item)
        if (poi && !cityMatches(poi.city, dest)) {
          // 跨城景点：不排程、明确告知（而不是塞进去之后求解器报一个看不懂的错）
          skipped += 1
          continue
        }
        saveOnly([c.item])
        let result = await plan.replan({ type: 'add_poi', poi_id: c.poiId, day_index: c.day_index, slot: c.slot })
        let note = ''
        if (!result && c.slot) {
          // 用户选的时段放不下（SLOT_NO_FIT）：退回「当天不限时段」再试一次，而不是直接失败
          result = await plan.replan({ type: 'add_poi', poi_id: c.poiId, day_index: c.day_index })
          if (result) note = i18n.global.t('waypoints.slotFallback') as string
        }
        if (!result && plan.lastErrorCode === 'NO_FIT') {
          // 当天已达单日景点上限（NO_FIT）：按用户要求放宽上限（intensive 口径）再试，
          // 时间窗约束仍然生效——放得下才排，不是无脑塞。
          result = await plan.replan({ type: 'add_poi', poi_id: c.poiId, day_index: c.day_index, relax_poi_cap: true })
          if (result) note = i18n.global.t('waypoints.capRelaxed') as string
        }
        if (result) {
          // 关键回显：实际排进了哪一天、几点到几点（而不是一句笼统的「添加成功」）
          const placed = placedStop(c.poiId)
          if (placed) {
            ui.toast(
              i18n.global.t('waypoints.addedTo', { day: placed.day, arrive: placed.arrive, leave: placed.leave })
                + (note ? `（${note}）` : ''),
              'success', 4000,
            )
          } else {
            ui.toast(i18n.global.t('waypoints.added', { n: 1 }), 'success')
          }
        }
      }
      if (skipped) {
        ui.toast(i18n.global.t('waypoints.cityMismatch', { n: skipped }))
      }
    } finally {
      placing.value = false
    }
  }

  async function addSelected() {
    const items = [...selected.value]
    selected.value = []
    beginAdd(items)
  }

  function addOne(item: Waypoint) {
    beginAdd([item])
  }

  async function remove(item: Waypoint) {
    const stop = currentStop(item)
    if (stop && plan.current) {
      const dayIndex = plan.current.plan_json.days.findIndex(day => day.stops.some(candidate => candidate.poi_id === stop.poi_id)) + 1
      const result = await plan.replan({ type: 'remove_poi', poi_id: stop.poi_id, day_index: dayIndex })
      if (result) removedFromPlan.value.add(item.scenicId)
    }
    added.value = added.value.filter(savedItem => savedItem.scenicId !== item.scenicId)
    selected.value = selected.value.filter(savedItem => savedItem.scenicId !== item.scenicId)
    ui.toast(i18n.global.t('waypoints.removed'), 'success')
  }

  function fromRecord(record: ScenicRecord, cityKey: string) {
    return waypointFromRecord(record, cityKey)
  }

  return { selected, added, selectedCount, currentStops, pending, placing, targetId, isInItinerary, isSelected, isDisabled, toggle, clear, beginAdd, cancelPlacement, selectTarget, confirmPlacement, addSelected, addOne, remove, fromRecord }
})
