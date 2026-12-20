/**
 * 行程实体与变更：状态、重排变更、放置建议、冲突方案。
 *
 * 2026-12-20 从 `api/types.ts` 按领域拆分；对外仍通过 `@/api/types` 导入。
 */

import type { Locale, Slots } from './core'
import type { Plan, SolverStats, ValidatorReport } from './plan'

export type ReplanChangeType = 'add_poi' | 'remove_poi' | 'lock' | 'unlock' | 'lock_day' | 'unlock_day' | 'swap_poi'

export type PlacementSlot = 'morning' | 'noon' | 'evening'

export interface ReplanChange {
  type: ReplanChangeType
  poi_id?: number
  day_index?: number
  replacement_poi_id?: number
  slot?: PlacementSlot
  /* add_poi 专用：当天已达单日景点上限时放宽（cap+2）再排。前端在 NO_FIT 后重试带此标记。 */
  relax_poi_cap?: boolean
}

/* AI 放置建议（POST /itineraries/{id}/suggest-placement）：
   为待添加途经点推荐「哪一天 + 哪个时段」，作为放置对话框的默认选项。 */

export interface PlacementSuggestion {
  poi_id: number
  day_index: number
  slot: PlacementSlot
  reason: string
}

export interface PlacementSuggestionResult {
  placements: PlacementSuggestion[]
  source: 'llm' | 'heuristic'
}

export interface WirePlacementSuggestionResult {
  placements?: { poi_id: number; day_index: number; slot: string; reason?: string }[]
  source?: string
}

/* 住宿推荐项：只有名称/区域/评分/地址，**没有价格与预订链接**（项目不做交易） */
export interface LodgingItem {
  name: string
  area: string
  rating: number
  address: string
}

/* 住宿推荐结果：只推荐、不下单，基于公开评分（≥4.5，每城前 5） */
export interface LodgingAdvice {
  city: string
  area?: string | null
  items: LodgingItem[]
  min_rating?: number
  note?: string
  unavailable_reason?: string
}

export type ItineraryStatus = 'draft' | 'validated' | 'unverified' | 'reference_based' | 'failed' | 'offline_saved'

export interface Itinerary {
  id: number
  user_id: number | null
  guest_id: string | null
  conversation_id: number | null
  locale: Locale
  title: string
  request_json: Slots
  plan_json: Plan
  status: ItineraryStatus
  solver_stats: SolverStats
  validator_report: ValidatorReport
  facts_snapshot: number[]
  /* 分享令牌：null = 未分享 / 未知（真实后端 ItineraryDetail 不返回该字段，
     须经 GET/POST/DELETE /itineraries/{id}/share 查询与管理；mock 始终有值） */
  share_token: string | null
  version: number
  created_at: string
  /* 示例行程一次性迁移标记：老设备里已存在的示例补一次「住宿出发地」，用户删掉后不再补回 */
  sample_origin_seeded?: boolean
}

export interface ConflictOption {
  key: 'less' | 'more'
  title_key: string
  desc_key: string
  stats: { dropped?: string[]; extra_cost?: number; taxi_legs?: number; relaxations: string[] }
  plan: Plan
  itinerary_id?: number
}

export interface ReplanDiff {
  changed_stops: number
  unchanged_stops: number
  total_stops: number
  changed_ratio: number
  unaffected_field_stability: number
  note: Record<Locale, string>
}

/* 推荐卡承载的数据（ask 事件 slot='recommend' 时由后端发出，前端拆成独立的 kind='recommend' 消息）。
   事实必须来自 fact_records：open_hours / ticket 为 null 表示「暂无公开数据」，
   前端必须如实显示，不允许用占位文案冒充事实。 */

export interface ReplanDiff {
  has_changes?: boolean
  affected_days?: number[]
  budget_delta?: number | null
  stops_added?: { day: number; poi_id: number; name: string }[]
  stops_removed?: { day: number; poi_id: number; name: string }[]
  days?: { day_index: number; added: number[]; removed: number[]; end_time?: { before?: string; after?: string } }[]
}
