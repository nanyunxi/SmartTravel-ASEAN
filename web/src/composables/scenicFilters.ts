import { computed, ref, watch, type Ref } from 'vue'
import { loadFootprints, type SpotVisit } from '@/api/mock/footprints'
import type { ScenicCategory, ScenicLevel, ScenicRecord } from '@/data/scenic'

export type VisitFilter = 'all' | 'visited' | 'unvisited'
/** 列表排序：等级从高到低（默认，分组渲染）或按名称（平铺渲染）；按距离因 688 条景区无坐标数据暂缺 */
export type ScenicSort = 'level' | 'name'

export type ScenicFilterState = {
  /** 选中的等级，空 = 全部 */
  levels: ScenicLevel[]
  /** 选中的类型，空 = 全部 */
  categories: ScenicCategory[]
  /** 足迹筛选 */
  visit: VisitFilter
  /** 景区名关键字（区域内过滤） */
  query: string
  /** 排序方式（不属于筛选条件，不计入已选数量） */
  sort: ScenicSort
}

export const DEFAULT_FILTER_STATE: ScenicFilterState = { levels: [], categories: [], visit: 'all', query: '', sort: 'level' }

const PREFIX = 'zhiyou.v1.scenicFilters.'

function load(scope: string): ScenicFilterState {
  try {
    const raw = sessionStorage.getItem(PREFIX + scope)
    if (!raw) return { ...DEFAULT_FILTER_STATE }
    const parsed = JSON.parse(raw) as Partial<ScenicFilterState>
    return {
      levels: Array.isArray(parsed.levels) ? parsed.levels : [],
      categories: Array.isArray(parsed.categories) ? parsed.categories : [],
      visit: parsed.visit === 'visited' || parsed.visit === 'unvisited' ? parsed.visit : 'all',
      query: typeof parsed.query === 'string' ? parsed.query : '',
      sort: parsed.sort === 'name' ? 'name' : 'level'
    }
  } catch {
    return { ...DEFAULT_FILTER_STATE }
  }
}

/**
 * 会话内持久化的景区筛选状态。
 * scope 决定隔离粒度：目的地总览用固定 key，城市列表页按 cityKey —— 各市筛选互不串味。
 */
export function useScenicFilters(scope: Ref<string>) {
  const state = ref<ScenicFilterState>(load(scope.value))

  watch(scope, value => {
    state.value = load(value)
  })

  watch(state, value => {
    try { sessionStorage.setItem(PREFIX + scope.value, JSON.stringify(value)) } catch { /* 忽略 */ }
  }, { deep: true })

  function reset() {
    state.value = { ...DEFAULT_FILTER_STATE, query: '' }
  }

  return { state, reset }
}

/** 与 waypoints 类似的名称归一化：去空白与间隔号，足迹 seed 与台账名称一致 */
function normalizeName(value: string) {
  return value.normalize('NFKC').replace(/[\s·・]/g, '')
}

/**
 * 足迹「去过」集合：spotVisits 的 name 即台账景区名。
 * 游客态 loadFootprints 返回空 → visited 集为空，「去过」筛选结果为 0，符合数据事实。
 */
export function useVisitedSpots(cityKey: Ref<string>) {
  const visitedKeys = ref(new Set<string>())
  const loaded = ref(false)

  function reload() {
    const data = loadFootprints()
    visitedKeys.value = new Set(
      (data.spotVisits as SpotVisit[])
        .filter(visit => visit.cityId === cityKey.value)
        .map(visit => normalizeName(visit.name))
    )
    loaded.value = true
  }

  watch(cityKey, reload, { immediate: true })

  function isVisited(record: ScenicRecord) {
    return visitedKeys.value.has(normalizeName(record.name))
  }

  return { isVisited, reload, loaded }
}

/** 组合过滤：scope 记录已由调用方圈定，这里只做多选维度 + 足迹 + 名称搜索 */
export function applyScenicFilters(
  records: ScenicRecord[],
  state: ScenicFilterState,
  isVisited: (record: ScenicRecord) => boolean
) {
  const keyword = state.query.trim().toLowerCase()
  const levelSet = new Set<string>(state.levels)
  const categorySet = new Set<string>(state.categories)
  return records.filter(record => {
    if (levelSet.size && !levelSet.has(record.level)) return false
    if (categorySet.size && !categorySet.has(record.category)) return false
    if (state.visit === 'visited' && !isVisited(record)) return false
    if (state.visit === 'unvisited' && isVisited(record)) return false
    if (keyword && !record.name.toLowerCase().includes(keyword)) return false
    return true
  })
}

/** 是否有任何已生效的筛选条件（用于显示「清除筛选」与空态文案） */
export function hasActiveFilters(state: ScenicFilterState) {
  return state.levels.length > 0 || state.categories.length > 0 || state.visit !== 'all' || state.query.trim() !== ''
}

export function useComputedFilters(source: Ref<ScenicRecord[]>, state: Ref<ScenicFilterState>, isVisited: (record: ScenicRecord) => boolean) {
  return computed(() => applyScenicFilters(source.value, state.value, isVisited))
}
