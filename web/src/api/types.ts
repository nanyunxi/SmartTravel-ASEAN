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
}

export interface Citation {
  fact_id: number
  fact_key: string
  original_text: string
  original_lang: 'zh-CN'
  translated_text: string
  translation_status: 'machine' | 'reviewed' | 'pending'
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

export type TravelMode = 'walking' | 'transit' | 'driving'
export interface TravelLeg {
  mode: TravelMode
  minutes: number
  from: string
  from_zh: string
  to_zh: string
  estimated: boolean
  distance_m?: number
  note?: string
}

export type ConstraintGrade = 'hard' | 'reference' | 'blocked'
export type FactCategory = 'ticket' | 'hours' | 'taboo' | 'transfer' | 'market'
export type FactStatus = 'active' | 'review' | 'expired' | 'conflict' | 'offline'

export interface Stop {
  seq: number
  poi_id: number
  name_zh: string
  name_vi: string
  name_en: string
  address_zh: string
  category: PoiCategory
  arrive: string
  leave: string
  stay_minutes: number
  walk_minutes: number
  travel: TravelLeg | null
  ticket_cny: number
  ticket_note: string | null
  ticket_known: boolean
  citations: Citation[]
  warnings: string[]
  locked: boolean
}

export interface DayPlan {
  day_index: number
  date: string
  start_time: string
  end_time: string
  walk_minutes: number
  cost_cny: number
  cost_note: string | null
  stops: Stop[]
}

export interface Plan {
  days: DayPlan[]
}

export interface SolverStats {
  feasible: boolean
  optimal: boolean
  solve_ms: number
  dropped: string[]
  relaxations: string[]
}

export interface ValidatorReport {
  passed: boolean
  verified: boolean
  errors: { code: string; message: string }[]
  warnings: { code: string; refs: string[] }[]
  unverified_segments: { from: string; to: string; reason: string }[]
  reference_based_stops: number[]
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
  share_token: string
  version: number
  created_at: string
}

export type PoiCategory = 'scenic' | 'food' | 'market' | 'transport' | 'hotel'
export interface Poi {
  id: number
  amap_id: string | null
  name_zh: string
  name_vi: string
  name_en: string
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
  translations: Partial<Record<Locale, { quote: string; answer: string; status: 'machine' | 'reviewed' }>>
}

export interface Feedback {
  id: number
  fact_id: number | null
  itinerary_id: number | null
  user_id: number | null
  kind: 'wrong' | 'expired' | 'missing' | 'onsite_answer'
  user_value: string
  note: string
  status: 'pending' | 'accepted' | 'rejected' | 'duplicate'
  created_at: string
  reviewed_by?: number | null
}

export interface ImportBatch {
  id: number
  filename: string
  kind: 'csv' | 'md'
  row_count: number
  ok_count: number
  error_count: number
  errors: { row: number; field: string; message: string }[]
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

/* SSE 事件（§7.4） */
export type SseEvent =
  | { event: 'state'; data: { state: string } }
  | { event: 'slots'; data: { slots: Slots; missing: string[] } }
  | { event: 'ask'; data: { slot: string; question_key: string; options: { label_key: string; value: unknown }[] } }
  | { event: 'locale'; data: { detected: string; declared: string; action: string } }
  | { event: 'tool'; data: { name: string; status: string; ms: number } }
  | { event: 'plan'; data: { itinerary_id: number; plan: Plan } }
  | { event: 'conflict'; data: { options: ConflictOption[]; reason_key: string } }
  | { event: 'explain_delta'; data: { text: string } }
  | { event: 'warning'; data: { code: string; message: string; refs: string[] } }
  | { event: 'done'; data: { message_id: number; latency_ms: number; awaiting_user: boolean; await?: string } }
  | { event: 'error'; data: { code: string; message: string } }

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

export interface ChatMessage {
  id: number
  conversation_id: number
  role: 'user' | 'assistant' | 'system'
  kind: 'text' | 'slots' | 'ask' | 'origin' | 'conflict' | 'plan' | 'explain' | 'error' | 'choice'
  text?: string
  slots?: Slots
  missing?: string[]
  ask?: { slot: string; question_key: string; options: { label_key: string; value: unknown }[] }
  conflict?: { options: ConflictOption[]; reason_key: string }
  itinerary_id?: number
  plan?: Plan
  warnings?: { code: string; message: string; refs: string[] }[]
  streaming?: boolean
  created_at: string
  segment_id: number | null
}

export interface Segment {
  id: number
  conversation_id: number
  marker: string
  start_message_id: number
  end_message_id: number
  collapsed: boolean
}

export interface TimelineNode {
  id: number
  conversation_id: number
  type: 'plan_created' | 'replan' | 'lock' | 'segment_marker'
  message_id: number
  label: string
  created_at: string
}

export interface Conversation {
  id: number
  user_id: number | null
  guest_id: string | null
  title: string
  status: 'active' | 'archived'
  last_active_at: string
  slots: Slots
  ask_round: number
}

export interface ApiError {
  code: string
  message: string
  details?: Record<string, unknown>
}