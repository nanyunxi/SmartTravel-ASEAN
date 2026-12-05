/* 真实后端模式（VITE_USE_MOCK=false）专用的本机状态。mock 模式不读不写这里。
   分两类：
   - 响应式镜像：给「同步读取」的调用点（computed / 模板里直接 api.listXxx()）用，
     数据来自真实后端，加载完成后依赖它的 computed 自动重算；
   - 会话内缓存：消息本地序号、行程 plan 缓存、流式恢复记录等，不跨标签页、不落 mock db。 */
import { reactive } from 'vue'
import type { ChatMessage, Conversation, EvalRun, FactRecord, Feedback, ImportBatch, Itinerary, Locale, Poi, Segment, Slots, StreamInput, TimelineNode } from './types'

export const httpMirror = reactive({
  /* 后端可达性：网络层失败 / 网关错误 / 非信封响应时置 false，下一次成功响应恢复 */
  backendAvailable: true,
  pois: [] as Poi[],
  facts: [] as FactRecord[],
  /* facts 是按哪个内容语种取的译文（th-TH 回退 en；zh-CN 不取译文） */
  factsLocale: null as Locale | null,
  conversations: [] as Conversation[],
  /* 登录用户在服务端的行程 + 本会话内由 SSE plan 事件产生的行程 */
  itineraries: [] as Itinerary[],
  feedback: [] as Feedback[],
  imports: [] as ImportBatch[],
  evalRuns: [] as EvalRun[],
  /* 后端没有创建分段 / 时间轴节点的接口（只有 GET / PATCH），本会话内产生的先放这里 */
  segmentsByConv: {} as Record<number, Segment[]>,
  timelineByConv: {} as Record<number, TimelineNode[]>
})

/* ---- 会话内缓存（非响应式） ---- */

/* 消息本地序号：服务端一条 assistant 消息在 done 时合并了整轮内容，
   适配层会拆成多条（slots / ask / plan / explain），这里统一发本地递增 id，
   保证同一会话内 id 唯一且与展示顺序一致（optionsVisible / 分段折叠依赖 id 大小）。 */
let messageSeq = 0
export function nextLocalMessageId(): number {
  messageSeq += 1
  return messageSeq
}

/* 服务端消息 id → 本地 id 列表（按拆分顺序），时间轴 / 分段引用消息 id 时经此映射 */
export const messageIdMap = new Map<number, number[]>()

/* 最近一次拿到的会话（含服务端标题 / 槽位）；saveConversation 只改这里 */
export const conversationCache = new Map<number, { conv: Conversation; title?: string; status?: string }>()

/* 每个会话最近一次 slots 事件：plan 缓存里的行程用它补 request_json */
export const lastSlotsByConv = new Map<number, Slots>()

const PLAN_CACHE_KEY = 'zhiyou.v1.http.plans'

/* 行程缓存：SSE plan 事件的真实数据（游客读不了 GET /itineraries/{id}，只读渲染靠它），
   以及 replan / claim 之后的最新版本。sessionStorage：刷新仍在，关标签页即清。 */
export const planCache = new Map<number, Itinerary>()
try {
  const raw = sessionStorage.getItem(PLAN_CACHE_KEY)
  if (raw) for (const it of JSON.parse(raw) as Itinerary[]) if (it?.id != null) planCache.set(it.id, it)
} catch { /* 不可用或损坏则忽略 */ }

export function putPlan(it: Itinerary | null | undefined) {
  if (!it || it.id == null) return
  planCache.set(it.id, it)
  const owned = httpMirror.itineraries
  const i = owned.findIndex(x => x.id === it.id)
  if (i >= 0) owned[i] = it
  else owned.unshift(it)
  try { sessionStorage.setItem(PLAN_CACHE_KEY, JSON.stringify([...planCache.values()])) } catch { /* 存储满则只在内存 */ }
}

export function dropPlan(id: number) {
  planCache.delete(id)
  const owned = httpMirror.itineraries
  const i = owned.findIndex(x => x.id === id)
  if (i >= 0) owned.splice(i, 1)
  try { sessionStorage.setItem(PLAN_CACHE_KEY, JSON.stringify([...planCache.values()])) } catch { /* ignore */ }
}

export function cachedPlan(id: number): Itinerary | null {
  const it = planCache.get(id)
  return it ? (JSON.parse(JSON.stringify(it)) as Itinerary) : null
}

export function clearPlans() {
  planCache.clear()
  httpMirror.itineraries = []
  try { sessionStorage.removeItem(PLAN_CACHE_KEY) } catch { /* ignore */ }
}

/* 本会话内创建的分段 / 时间轴节点用负数 / 前缀 id，与服务端的正整数 id 区分 */
let localSeq = 0
export function localSegmentId(): number {
  localSeq -= 1
  return localSeq
}
export function localTimelineId(): string {
  localSeq -= 1
  return `local_${-localSeq}`
}

/* ---- 流式恢复记录（Last-Event-ID 重连） ---- */
export interface StreamRecord {
  convId: number
  input: StreamInput
  lastAck: number
  startedAt: number
}

/* 服务端只补发 30 秒窗口内的事件；超过窗口不再自动续流，改为提示用户重试 */
export const STREAM_RESUME_WINDOW_MS = 30_000
const STREAM_KEY = 'zhiyou.v1.http.stream'

export function readStreamRecord(): StreamRecord | null {
  try {
    const raw = sessionStorage.getItem(STREAM_KEY)
    return raw ? (JSON.parse(raw) as StreamRecord) : null
  } catch { return null }
}

export function writeStreamRecord(rec: StreamRecord | null) {
  try {
    if (rec) sessionStorage.setItem(STREAM_KEY, JSON.stringify(rec))
    else sessionStorage.removeItem(STREAM_KEY)
  } catch { /* ignore */ }
}

export function findItinerary(id: number): Itinerary | null {
  return httpMirror.itineraries.find(x => x.id === id) ?? planCache.get(id) ?? null
}

/* 存放 GET /conversations/{id} 一并返回的消息，紧随其后的 listMessages 直接复用，省一次请求 */
export const detailMessages = new Map<number, ChatMessage[]>()

/* 每个会话的本地消息缓存：lastMessageId / addTimelineNode 需要按会话取最近一条消息 */
export const localMessages = new Map<number, ChatMessage[]>()
