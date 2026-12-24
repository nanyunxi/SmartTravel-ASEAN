/**
 * 对话与 SSE：事件、消息、会话、时间轴、流式状态。
 *
 * 2026-12-20 从 `api/types.ts` 按领域拆分；对外仍通过 `@/api/types` 导入。
 */

/* SSE 事件（设计文档 §7.4 固定 11 种；id 为传输层序号，用于 Last-Event-ID 去重） */
import type { Citation, Slots } from './core'
import type { ConflictOption, LodgingAdvice, ReplanDiff } from './itinerary'
import type { Plan } from './plan'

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
  /* purpose：问答轨（qa）/闲聊（chat）/行程解释（explain）。
     只有行程解释显示「行程说明」标题，问答/闲聊回答不显示——修复标题错位。
     replace：true 表示用该 text 整体替换本条说明已有内容（流式纠正/守卫重发），而不是追加。 */
  | { event: 'explain_delta'; data: { text: string; purpose?: 'qa' | 'chat' | 'explain'; replace?: boolean } }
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
/* 写操作确认卡的 diff 摘要（后端 confirm_gate.build_diff 产出）。
   只在 slot='confirm_replan' 时出现；用户确认后才真正写库。 */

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
  /* 确认卡的预览文本与 diff（slot='confirm_replan' 时后端下发） */
  preview?: string
  diff?: ReplanDiff
  token?: string
  /* 偏好建议（slot='confirm_memory' 时后端下发） */
  suggestion?: { kind: string; scope: string; value: string; reason_key: string; evidence_count: number }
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
  /* 该 explain 消息的用途：'explain'=行程解释（显示标题），'qa'/'chat'=问答/闲聊（不显示）。
     历史消息无该字段时默认不显示标题（禁止把「行程说明」默认套到所有 explain）。 */
  explainPurpose?: 'qa' | 'chat' | 'explain'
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
