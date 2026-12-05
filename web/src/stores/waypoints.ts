import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { api } from '@/api/client'
import type { Stop } from '@/api/types'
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

  async function addSelected() {
    const items = [...selected.value]
    let replanned = 0
    let changed = 0
    for (const item of items) {
      if (isInItinerary(item)) continue
      removedFromPlan.value.delete(item.scenicId)
      if (!added.value.some(savedItem => savedItem.scenicId === item.scenicId)) {
        added.value.push(item)
        changed += 1
      }
      const poi = matchingPoi(item)
      if (poi && plan.current) {
        const result = await plan.replan({ type: 'add_poi', poi_id: poi.id })
        if (result) replanned += 1
      }
    }
    selected.value = []
    ui.toast(i18n.global.t('waypoints.added', { n: changed }), 'success')
    return { saved: changed, replanned }
  }

  async function addOne(item: Waypoint) {
    if (isInItinerary(item)) return false
    removedFromPlan.value.delete(item.scenicId)
    if (!added.value.some(savedItem => savedItem.scenicId === item.scenicId)) added.value.push(item)
    const poi = matchingPoi(item)
    if (poi && plan.current) await plan.replan({ type: 'add_poi', poi_id: poi.id })
    ui.toast(i18n.global.t('waypoints.added', { n: 1 }), 'success')
    return true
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

  return { selected, added, selectedCount, currentStops, isInItinerary, isSelected, isDisabled, toggle, clear, addSelected, addOne, remove, fromRecord }
})
