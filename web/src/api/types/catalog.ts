/**
 * 台账数据：POI、事实记录、反馈、导入与评测。
 *
 * 2026-12-20 从 `api/types.ts` 按领域拆分；对外仍通过 `@/api/types` 导入。
 */

import type { Locale } from './core'
import type { ConstraintGrade } from './plan'

export type FactCategory = 'ticket' | 'hours' | 'taboo' | 'transfer' | 'market'

export type FactStatus = 'active' | 'review' | 'expired' | 'conflict' | 'offline'

/* meal：求解器显式插入的用餐占位（午餐/晚餐），不是 POI，poi_id 为负数 */
export type PoiCategory = 'scenic' | 'food' | 'market' | 'transport' | 'hotel' | 'meal'

export interface Poi {
  id: number
  amap_id: string | null
  name_zh: string
  name_vi: string
  name_en: string
  name_th: string
  category: PoiCategory
  lat: number
  lng: number
  address_zh: string
  stay_minutes: number
  walk_intensity: 1 | 2 | 3
  lang_service: boolean
  status: 'active' | 'review' | 'offline'
  grade: ConstraintGrade
  note: string | null
  /* 多城维度（后端 pois.city / district 已加，mock 种子尚无）：空表示旧数据，
     过滤时按「不限定城市」处理，不能被静默丢弃。 */
  city?: string | null
  district?: string | null
  /* 台账主题与 A 级等级：只用于推荐卡展示，不参与排程 */
  theme?: string | null
  level?: string | null
}

export interface FactSource {
  id: number
  title: string
  publisher: string
  url: string
  source_type: 'official' | 'standard' | 'media' | 'user' | 'ota' | 'ugc'
  fetched_at: string
  published_at: string | null
}

export interface FactRecord {
  id: number
  fact_key: string
  category: FactCategory
  poi_id: number | null
  question: string
  answer_value: Record<string, unknown>
  answer_text: string
  source_id: number | null
  source_quote: string
  locator: string
  fetched_at: string
  valid_until: string | null
  review_due_at: string | null
  status: FactStatus
  conflict_group: string | null
  verified_level: 'A' | 'B' | 'C'
  constraint_grade: ConstraintGrade
  grade_exception?: string
  /* 译文状态含 missing：无译文只能看原文（OpenAPI `Fact.translations`）；
     source 为真实后端随事实内嵌的来源（`GET /facts` / `GET /admin/facts`），mock 无此字段 */
  translations: Partial<Record<Locale, { quote: string; answer: string; status: 'machine' | 'reviewed' | 'missing' }>>
  source?: { title: string; publisher?: string | null; url?: string | null; source_type?: string } | null
}

export interface Feedback {
  id: number
  fact_id: number | null
  itinerary_id: number | null
  user_id: number | null
  kind: 'wrong' | 'expired' | 'missing' | 'onsite_answer'
  user_value: string
  note: string
  status: 'pending' | 'accepted' | 'rejected' | 'duplicate' | 'held'
  created_at: string
  reviewed_by?: number | null
  reviewed_at?: string | null
  /* 景区详情页「报告问题」上下文：指向 scenic 台账的 scenicId（如 guilin-xiufeng-a1b2c3d），无 fact 归属 */
  scenic_id?: string | null
  scenic_name?: string | null
}

export interface ImportRowResult {
  row: number
  ok: boolean
  skipped?: boolean
  field?: string
  message?: string
}

export interface ImportBatch {
  id: number
  filename: string
  kind: 'csv' | 'md'
  row_count: number
  ok_count: number
  error_count: number
  errors: { row: number; field: string; message: string }[]
  results: ImportRowResult[]
  created_at: string
}

export interface EvalCase {
  case_no: number
  category: FactCategory | 'no_evidence'
  kind: 'fact' | 'no_evidence' | 'out_of_scope' | 'blocked_value'
  prompt_zh: string
  required_facts: number[]
  expected: string
}

export interface EvalRun {
  id: number
  tier: 'bare' | 'rag' | 'validated'
  dataset_version: string
  started_at: string
  finished_at: string | null
  progress: number
  metrics: { fabrication_rate: number; citation_accuracy: number; constraint_violation: number; p95_ms: number } | null
  items: { case_no: number; verdict: 'correct' | 'wrong' | 'unsupported' | 'unjudged'; output: string }[]
}
