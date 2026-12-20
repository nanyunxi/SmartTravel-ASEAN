/**
 * 基础类型：语种、用户、出发地、槽位、引用。
 *
 * 2026-12-20 从 `api/types.ts` 按领域拆分；对外仍通过 `@/api/types` 导入。
 */

import type { WireSolverStats } from './chat'
import type { ReplanDiff } from './itinerary'
import type { ConstraintGrade, Plan } from './plan'

export type Locale = 'zh-CN' | 'en' | 'vi-VN' | 'th-TH'

export const LOCALES: Locale[] = ['zh-CN', 'en', 'vi-VN', 'th-TH']

export const LOCALE_LABELS: Record<Locale, string> = {
  'zh-CN': '中文',
  en: 'English',
  'vi-VN': 'Tiếng Việt',
  'th-TH': 'ภาษาไทย'
}

export type Role = 'admin' | 'user'

export interface User {
  id: number
  email: string
  role: Role
  display_name: string
  locale: Locale
  memory_enabled: boolean
}

export interface OriginPoint {
  name: string
  name_zh: string
  lat: number
  lng: number
  poi_id?: number
}

export interface Slots {
  days: number
  origin: OriginPoint | null
  party: { adults: number; elders: number; children: number }
  budget_cny: number | null
  diet: string[]
  interests: string[]
  rhythm: 'relaxed' | 'intensive'
  must_visit: number[]
  locale: Locale
  start_date: string
  start_time: string
  opt_in: string[]
  /* 偏好注入：体力档（weak 提升步行上限系数）与预算档换算锚点（每人每天金额） */
  strength?: 'normal' | 'weak'
  budget_per_day_cny?: number | null
  /* 多城支持（后端 SlotsIn 已加，全部可选、有默认值）：
     destination 为中文城市名列表，空 = 由 origin 所在城市决定。
     lodging_area / meal_pref 是区域级与偏好级建议，不参与排程可行性。 */
  destination?: string[]
  max_cities?: number
  lodging_area?: string | null
  meal_pref?: string[]
  /* 槽位完整性状态（后端 slot_policy 维护，随会话快照持久化）：
     _confirmed=用户已明确提供的字段；_assumed=用户同意先用默认值的字段。
     下划线前缀避免与业务槽位名冲突。 */
  _confirmed?: string[]
  _assumed?: string[]
  /* 当前正在追问的槽位（跨轮持久化）：用户只回一个裸数字（「3」）时，
     按它归属到对应槽位，避免规则抽取失败后原地重复追问。 */
  _awaiting_ask?: string
  _last_task?: { confirmed: string[]; assumed: string[] }
}

export interface Citation {
  fact_id: number
  fact_key: string
  original_text: string
  original_lang: 'zh-CN'
  translated_text: string
  /* missing：该语种暂无译文，只能看中文原文（OpenAPI `Citation.translation_status`） */
  translation_status: 'machine' | 'reviewed' | 'pending' | 'missing'
  show_original_default: boolean
  fetched_at: string
  published_at: string | null
  url: string
  source_title: string
  publisher: string
  locator: string
  answer_text: string
  constraint_grade: ConstraintGrade
}

/* rest：用餐/休息占位，没有真实路段（minutes 为与上一站之间的空档） */
export type TravelMode = 'walking' | 'transit' | 'driving' | 'rest'

export interface WireValidatorReport {
  passed?: boolean
  verified?: boolean
  errors?: { code?: string; message?: string; ref?: string }[]
  warnings?: { code?: string; message?: string; refs?: string[] }[]
  unverified_segments?: { from?: string; to?: string; reason?: string }[]
  reference_based_stops?: number[]
}

export interface WireConflictOption {
  key?: string
  title_key?: string
  desc_key?: string
  stats?: { dropped?: string[]; extra_cost?: number | null; taxi_legs?: number | null; relaxations?: string[] }
  plan?: Plan
  itinerary_id?: number | null
}

export interface WireItineraryDetail {
  itinerary_id?: number | null
  version?: number
  status?: string
  locale?: string
  solver_stats?: WireSolverStats | null
  validator_report?: WireValidatorReport | null
  plan?: Plan
  conflict_options?: WireConflictOption[]
  warnings?: { code: string; message?: string; refs?: string[] }[]
}

export interface WireReplanResult {
  itinerary_id: number
  version: number
  diff?: Omit<ReplanDiff, 'note'>
  plan?: Plan
  solver_stats?: WireSolverStats | null
  validator_report?: WireValidatorReport | null
  note_key?: string | null
}

export interface WireShareStatus {
  itinerary_id: number
  shared: boolean
  share_token: string | null
  share_path: string | null
}

export interface WirePoi {
  id: number
  amap_id?: string | null
  name_zh: string
  name_vi?: string | null
  name_en?: string | null
  category?: string
  lat: number
  lng: number
  address_zh?: string | null
  stay_minutes?: number | null
  walk_intensity?: number | null
  lang_service?: boolean | null
  status?: string | null
}

export interface WireFact {
  id: number
  fact_key: string
  category?: string
  poi_id?: number | null
  question?: string | null
  answer_value?: Record<string, unknown> | null
  answer_text?: string | null
  source_quote?: string | null
  locator?: string | null
  source?: { title?: string; publisher?: string | null; url?: string | null; source_type?: string } | null
  translations?: Record<string, { quote?: string; answer?: string; status?: string }> | null
  fetched_at?: string | null
  valid_until?: string | null
  review_due_at?: string | null
  status?: string | null
  conflict_group?: string | null
  verified_level?: string
  constraint_grade?: string
}

export interface WireFeedback {
  id: number
  fact_id?: number | null
  itinerary_id?: number | null
  user_id?: number | null
  kind?: string
  /* OpenAPI 定义为 object；前端以 {value: 文本} 包裹发送，读取时还原成字符串 */
  user_value?: unknown
  note?: string | null
  status?: string
  reviewed_by?: number | null
  reviewed_at?: string | null
  created_at?: string
}

export interface WireImportBatch {
  id?: number
  batch_id?: number
  filename?: string
  kind?: string
  row_count?: number
  ok_count?: number
  error_count?: number
  ok?: boolean
  errors?: { row?: number; field?: string; message?: string }[]
  created_at?: string
}

export interface WireEvalRun {
  id: number
  tier?: string
  dataset_version?: string
  status?: string
  started_at?: string | null
  finished_at?: string | null
  metrics?: Record<string, unknown> | null
}

export interface WireLocalCard {
  itinerary_id: number
  cards: {
    seq?: number
    name_zh?: string
    address_zh?: string | null
    arrive?: string
    ticket_cny?: number
    from_zh?: string | null
    to_zh?: string | null
    travel_mode?: string
    travel_minutes?: number
  }[]
}

export interface WireOfflineSnapshot {
  itinerary_id: number
  version: number
  locale: string
  generated_at: string
  plan: Plan
  messages_i18n: Record<string, string>
}

/* 错误体固定信封（设计文档 §7.2）：{error:{code,message,request_id,details}} */
export interface ApiError {
  error: {
    code: string
    message: string
    request_id: string
    details?: Record<string, unknown>
  }
}
