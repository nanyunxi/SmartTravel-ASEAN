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
  name_th: string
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

/* 每日出发地 / 住宿点（新增字段，非求解产物）：只存在于本地行程数据里，
   服务「今天从哪儿出门」的展示与出行顺序；同一天内唯一，多日行程可每天一个。
   kind='stay' 表示这一天从住宿点（家 / 酒店）出发，卡片上只标「住宿」，不含价格、房型与任何预订入口。 */
export type DayOriginKind = 'origin' | 'stay'
export interface DayOrigin {
  name: string
  address: string
  kind: DayOriginKind
  located: boolean
  lat?: number
  lng?: number
  poi_id?: number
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
  /* 新增可选字段：当天出发地；缺省即「未设置出发地」 */
  origin?: DayOrigin | null
  /* C2：天级锁定。锁定天在重排（对话改点 / 局部重排）时整体不动，
     对它的 add/remove/swap 请求返回业务错误 LOCKED_DAY_CONFLICT。 */
  locked_day?: boolean
}

/* 重排变更（C2 契约增补）：
   - add_poi / remove_poi / lock / unlock：poi_id 必填，day_index 可选（默认第 1 天）；
     add_poi 还可带 slot（morning/noon/evening）：用户指定的「上午/中午/晚上」时段偏好，
     服务端据此把新增点位的到达窗口收紧到该时段；时段放不下返回业务错误 SLOT_NO_FIT。
   - lock_day / unlock_day：仅 day_index；
   - swap_poi：poi_id（被换下的点）+ replacement_poi_id（换上的点）+ day_index。
   全部走 POST /itineraries/{id}/replan，仍强制 Idempotency-Key。 */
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

export interface Plan {
  days: DayPlan[]
  /* 新增可选字段：「移出当天」的点位暂存于此，不进入任何一天的日程 */
  unplanned?: Stop[]
  /* C1 降级标记：候选景点不足以排满用户请求的天数时，
     后端只输出排得满的天（days_filled），并记录用户原请求（days_requested）。
     前端据此给出「景点不足」的解释，而不是让用户对着空天疑惑。 */
  days_requested?: number
  days_filled?: number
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
  /* 站点总数（后端校验器新增）。0 = 空行程：没有任何"时段"可校验，必须判 failed。
     缺省（老数据）时按原口径处理，不猜。 */
  stop_count?: number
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

/* SSE 事件（设计文档 §7.4 固定 11 种；id 为传输层序号，用于 Last-Event-ID 去重） */
export type SseEvent =
  | { event: 'state'; data: { state: string } }
  /* assumed：本次结果用到了默认值的槽位名，界面据此标注「按默认假设生成」 */
  | { event: 'slots'; data: { slots: Slots; missing: string[]; assumed?: string[] } }
  /* ask 事件承载推荐卡：slot='recommend' 时附带 items（不新增 SSE 事件名） */
  /* summary：追问时随附的「已了解」摘要。**必须在这里声明**——
     缺了它，`applyEvent` 里 `ask: ev.data` 在类型上就没有 summary，
     虽然运行时字段在，但任何基于类型的字段访问/裁剪都会丢掉它
     （实测：流式期间不显示「已了解」，刷新后才出现，因为刷新走 normalizeAsk）。 */
  | { event: 'ask'; data: { slot: string; question_key: string; options: { label_key: string; value: unknown }[]; scope?: string; city?: string; items?: RecommendItem[]; unavailable_reason?: string; summary?: AskSummary } }
  | { event: 'locale'; data: { detected: string; declared: string; action: string } }
  /* count：工具产出的条目数（search_facts / recommend）。后端一直会带，此前类型漏声明。 */
  | { event: 'tool'; data: { name: string; status: string; ms: number; count?: number; code?: string } }
  /* lodging：住宿推荐（只推荐、不下单）。后端在 plan 事件里作为附加字段下发，
     不含价格与预订入口；unavailable_reason 非空时前端如实提示"暂无推荐"。 */
  | { event: 'plan'; data: { itinerary_id: number; plan: Plan; lodging?: LodgingAdvice | null } }
  | { event: 'conflict'; data: { options: ConflictOption[]; reason_key: string } }
  | { event: 'explain_delta'; data: { text: string } }
  | { event: 'warning'; data: { code: string; message: string; refs: string[] } }
  /* settled：后端意图路由「拒绝词结算」时带的扩展字段（无任何内容消息，直接结束本轮） */
  /* clarification：对象不明确时的固定澄清（零 LLM、零工具）。
     clarification_key 指向文案 key（如 clarify.trip.ambiguous），前端直接渲染。 */
  | { event: 'done'; data: { message_id: number; latency_ms: number; awaiting_user: boolean; await?: string; settled?: string; clarification?: boolean; clarification_key?: string; clarification_params?: Record<string, string> } }
  | { event: 'error'; data: { code: string; message: string } }

export type SseEventWithId = SseEvent & { id: number }

export interface StreamInput {
  text?: string
  choice?: { slot: string; value: unknown }
  conflictChoice?: { key: 'less' | 'more'; options: ConflictOption[]; reason_key: string }
  /* 首页五入口的结构化参数：后端据此直接走推荐分支，不解析自然语言 */
  action?: { intent?: string; scope?: string; city?: string }
}

export interface StreamState {
  status: 'streaming' | 'done'
  input: StreamInput
  produced: number
  lastAck: number
  startedAt: number
  seq: number
  turnKey: string
  slotsSnapshot: Slots
  askRound: number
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
export interface RecommendItem {
  poi_id: number
  name: string
  name_en?: string | null
  name_vi?: string | null
  level?: string | null
  theme?: string | null
  /* 餐饮用公开评分代替 A 级等级（高德 biz_ext.rating） */
  rating?: number | null
  category?: string | null
  address?: string | null
  city?: string | null
  open_hours?: string | null
  open_at?: string | null
  close_at?: string | null
  ticket?: string | null
  citations: Citation[]
}

/* 「已了解」摘要：后端 _slot_summary 的镜像。全部可选——只回显非空项。 */
export interface AskSummary {
  days?: number
  party?: { adults: number; elders: number; children: number }
  origin?: string
  budget_cny?: number
  start_date?: string
  start_time?: string
  destination?: string[]
  lodging_area?: string
  meal_pref?: string[]
  /* 按默认值填的字段名，前端加「（默认）」后缀 */
  assumed?: string[]
}

export interface ChatMessage {
  id: number
  conversation_id: number
  role: 'user' | 'assistant' | 'system'
  kind: 'text' | 'slots' | 'ask' | 'origin' | 'conflict' | 'plan' | 'explain' | 'error' | 'choice' | 'recommend'
  text?: string
  slots?: Slots
  missing?: string[]
  /* 本次结果用到的默认值字段，用于在需求卡上标注「按默认假设生成」 */
  assumed?: string[]
  ask?: {
    slot: string
    question_key: string
    options: { label_key: string; value: unknown }[]
    /* 已了解摘要：多轮追问时回显用户已答的内容，避免每轮像从零开始。
       只含非空项；assumed 里的字段是「按默认值」的，前端加「（默认）」标注。 */
    summary?: AskSummary
  }
  conflict?: { options: ConflictOption[]; reason_key: string }
  /* 推荐卡：scope 与前端 entryActions[].scope 一致（sights / culture / lodging / food / route）。
     items 为空时 unavailable_reason 说明原因（NO_POI / NO_DB），前端据此显示「暂无公开数据」。 */
  recommend?: { scope: string; city?: string | null; items: RecommendItem[]; unavailable_reason?: string }
  itinerary_id?: number
  plan?: Plan
  /* 住宿推荐（只推荐、不下单）：随 plan 事件下发，与行程一起展示 */
  lodging?: LodgingAdvice | null
  /* 固定澄清文案 key：对象不明确时后端直接给 key，前端渲染成提示气泡 */
  clarificationKey?: string
  /* 澄清/回显文案的插值参数（语义归一层回显：原话、归一结果等） */
  clarificationParams?: Record<string, string>
  warnings?: { code: string; message: string; refs: string[] }[]
  streaming?: boolean
  /* 乐观上屏标记：本地先插入、服务端尚未落库（或落库有延迟）。
     会话重新加载（chat.open）时这类消息必须保留，否则用户刚发的气泡会被
     服务端快照覆盖掉，表现为「发了消息没反应，刷新后才出现」（实测问题 1）。 */
  optimistic?: boolean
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
  /* OpenAPI `TimelineNode.id` 为字符串（后端形如 plan_<消息id>）；mock 用本地自增数字 */
  id: number | string
  conversation_id: number
  type: 'plan_created' | 'replan' | 'lock' | 'segment_marker'
  message_id: number
  itinerary_id?: number | null
  label: string
  /* OpenAPI 字段名为 at；适配层统一映射到 created_at */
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
  created_at?: string
}

/* 同步（mock）或异步（真实后端）：client.ts 的分流方法在两种模式下的返回类型 */
export type MaybePromise<T> = T | Promise<T>

/* ============ 真实后端响应形状（Wire） ============
   以 docs/design/openapi_智游东盟_v1.0.yaml 与 server/app/schemas/ 为准，字段保持后端原样，
   由 api/adapters.ts 映射成上面的前端内存形状。与 OpenAPI 有出入的地方在注释里标明：
   - 列表接口 OpenAPI 为 {items, next_cursor}，后端 /conversations、/itineraries、/pois、/facts 实际直接返回数组；
   - ItineraryDetail 不含 title / request_json / share_token / user_id / guest_id / conversation_id；
   - Message 的业务字段在 content_json 里合并（done 时一次写入），没有顶层 kind；
   - ReplanResult.diff 没有 note，后端改在顶层给 note_key。 */
export interface WireConversation {
  id: number
  user_id?: number | null
  guest_id?: string | null
  title?: string | null
  status?: string
  last_active_at?: string
  created_at?: string
  slots?: Partial<Slots> | null
  ask_round?: number
  locale?: string | null
}

export interface WireMessage {
  id: number
  conversation_id: number
  role: 'user' | 'assistant' | 'system'
  content_json?: Record<string, unknown> | null
  locale?: string | null
  detected_locale?: string | null
  segment_id?: number | null
  created_at?: string
}

export interface WireConversationDetail {
  conversation: WireConversation
  messages?: WireMessage[]
}

export interface WireTimelineNode {
  id?: string
  type?: string
  message_id?: number | null
  itinerary_id?: number | null
  label?: string
  at?: string
}

export interface WireSegment {
  id: number
  conversation_id: number
  marker?: string | null
  start_message_id?: number | null
  end_message_id?: number | null
  collapsed?: boolean | null
}

export interface WireSolverStats {
  feasible?: boolean
  optimal?: boolean
  solve_ms?: number
  dropped?: unknown[]
  relaxations?: unknown[]
}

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