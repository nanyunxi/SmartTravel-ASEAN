/* 真实 HTTP 客户端：唯一的请求核（鉴权头 / 错误信封 / 401 刷新重试一次）+ 全部后端端点 + SSE 流式。
   VITE_USE_MOCK=false 时由 client.ts 按模块分流到这里；响应形状经 adapters.ts 映射为前端内存形状。
   错误抛出 ApiHttpError，其 .error 字段与 mock 的 err() 信封同形，
   ui.ts 的 errCode() 错误码中枢无需改动（§7.2）。 */
import type {
  ApiError, ChatMessage, Citation, Conversation, EvalRun, FactRecord, Feedback, ImportBatch, Itinerary, Locale, Poi,
  PlacementSuggestionResult, RecommendItem, ReplanChange, ReplanDiff, Segment, SseEvent, SseEventWithId, Slots, StreamInput, StreamState, TimelineNode, User,
  WireConversation, WireConversationDetail, WireEvalRun, WireFact, WireFeedback, WireImportBatch, WireItineraryDetail,
  WireMessage, WireOfflineSnapshot, WirePlacementSuggestionResult, WirePoi, WireReplanResult, WireSegment, WireShareStatus, WireTimelineNode
} from './types'
import * as A from './adapters'
import {
  STREAM_RESUME_WINDOW_MS, cachedPlan, clearPlans, conversationCache, detailMessages, dropPlan, findItinerary, httpMirror,
  lastSlotsByConv, localMessages, localSegmentId, localTimelineId, messageIdMap, putPlan, readStreamRecord, writeStreamRecord
} from './httpMirror'
import { createSseParser, sseEventOf } from './sse'
import { defaultSlots } from './mock/engine'

const BASE: string = import.meta.env.VITE_API_BASE ?? '/api/v1'
const SESSION_KEY = 'zhiyou.v1.session'
/* 游客令牌存储键：与 client.ts 共用（mock 模式下这里存的是 mock 令牌） */
export const GUEST_KEY = 'zhiyou.v1.guest'
/* 与游客令牌配套的 device_id（后端签发后返回，复用时一并带出） */
export const GUEST_DEVICE_KEY = 'zhiyou.v1.guest.device'

/** 判断 JWT 是否已过期（只读 exp，不验签；解析失败按"已过期"处理）。 */
function isJwtExpired(token: string, skewSec = 30): boolean {
  try {
    const part = token.split('.')[1]
    if (!part) return true
    const b64 = part.replace(/-/g, '+').replace(/_/g, '/')
    const padded = b64 + '='.repeat((4 - (b64.length % 4)) % 4)
    const payload = JSON.parse(decodeURIComponent(
      escape(atob(padded)),
    )) as { exp?: number }
    if (typeof payload.exp !== 'number') return false
    return payload.exp * 1000 <= Date.now() + skewSec * 1000
  } catch {
    return true
  }
}

export interface HttpSession {
  access_token: string
  refresh_token?: string
  expires_in?: number
  user: User
}

export class ApiHttpError extends Error {
  constructor(public envelope: ApiError) {
    super(envelope.error.message)
    this.name = 'ApiHttpError'
  }
  /* 错误码中枢 errCode（client.ts）按 e.error.code 取 code：mock 直接 throw err() 对象
     （{error:{code,...}}），本类多包了一层 envelope。getter 暴露内层 {code,...}，
     两种来源在 handleApiError/errToast 里统一按 code 处理。
     缺这个 getter 时实测 401 只弹通用文案「出了点问题」，AUTH_INVALID 也不跳登录页。 */
  get error(): ApiError["error"] {
    return this.envelope.error
  }
}

/* 阶段 1 · 记住我（决策 D5-A）：
   - 勾选「记住我」→ 会话存 localStorage，关浏览器仍登录（30 天 refresh）；
   - 不勾选       → 会话存 sessionStorage，关标签页即失效（7 天 refresh）。

   为什么用两处存储而不是一个「过期时间字段」：sessionStorage 的生命周期由浏览器
   在关标签页时管理，这正是「不勾选」想要的效果，比自己在 localStorage 里判过期更可靠
   （用户直接关掉浏览器时，我们没有任何 JS 能执行）。 */

/** 会话当前存在哪一处：'local' = 记住我；'session' = 仅本标签页；null = 未登录。 */
export function sessionStorageKind(): 'local' | 'session' | null {
  try {
    if (localStorage.getItem(SESSION_KEY)) return 'local'
    if (sessionStorage.getItem(SESSION_KEY)) return 'session'
    return null
  } catch { return null }
}

export function loadSession(): HttpSession | null {
  try {
    /* localStorage 优先：两处都有时以长期会话为准，并清掉另一处避免双份漂移。 */
    const local = localStorage.getItem(SESSION_KEY)
    if (local) {
      try { sessionStorage.removeItem(SESSION_KEY) } catch { /* 忽略 */ }
      return JSON.parse(local) as HttpSession
    }
    const sess = sessionStorage.getItem(SESSION_KEY)
    return sess ? (JSON.parse(sess) as HttpSession) : null
  } catch { return null }
}

/**
 * 写入会话。
 * `remember` 省略时**沿用当前会话已有的存储位置**（refresh 轮换、patch_me 等场景
 * 不应把 sessionStorage 的会话意外提升成 localStorage）。未登录过则默认不记住（D7 安全默认）。
 */
export function saveSession(s: HttpSession | null, remember?: boolean) {
  const kind: 'local' | 'session' =
    remember === true ? 'local' : remember === false ? 'session' : (sessionStorageKind() ?? 'session')
  try {
    if (!s) {
      localStorage.removeItem(SESSION_KEY)
      sessionStorage.removeItem(SESSION_KEY)
      return
    }
    const raw = JSON.stringify(s)
    if (kind === 'local') {
      localStorage.setItem(SESSION_KEY, raw)
      sessionStorage.removeItem(SESSION_KEY)
    } else {
      sessionStorage.setItem(SESSION_KEY, raw)
      localStorage.removeItem(SESSION_KEY)
    }
  } catch { /* 隐私模式存储不可用：忽略，退化为本次会话内有效 */ }
}

export function guestToken(): string | null {
  try { return localStorage.getItem(GUEST_KEY) } catch { return null }
}

/* 当前访问者：登录用户用 access token，否则用游客令牌（后端 get_owner 两种都收） */
function viewer(): { userId: number | null; guestId: string | null } {
  const s = loadSession()
  if (s?.user) return { userId: s.user.id, guestId: null }
  return { userId: null, guestId: guestToken() ? 'guest' : null }
}

function isAbort(e: unknown): boolean {
  return e instanceof DOMException && e.name === 'AbortError'
}
function isObj(v: unknown): v is Record<string, unknown> {
  return !!v && typeof v === 'object' && !Array.isArray(v)
}

/* 网络层失败 / 网关错误 / 非信封响应：不是业务错误，而是「后端不可用」。
   置 httpMirror.backendAvailable = false，App.vue 顶部出持久提示；下一次成功响应恢复。 */
function transportError(code: 'NETWORK_UNAVAILABLE' | 'BACKEND_UNAVAILABLE' | 'STREAM_INTERRUPTED', detail = ''): ApiHttpError {
  if (code !== 'STREAM_INTERRUPTED') httpMirror.backendAvailable = false
  return new ApiHttpError({ error: { code, message: detail || code, request_id: '', details: { transport: true } } })
}

/* 后端没有对应接口的前端演示功能：明确报错，不静默成功、不回退 mock */
export function unsupportedByServer(what: string): ApiHttpError {
  return new ApiHttpError({ error: { code: 'UNSUPPORTED_BY_SERVER', message: `后端暂无对应接口：${what}`, request_id: '' } })
}

function codeFor(status: number): string {
  if (status === 401) return 'AUTH_INVALID'
  if (status === 403) return 'AUTH_FORBIDDEN'
  if (status === 404) return 'NOT_FOUND'
  if (status === 422) return 'VALIDATION_ERROR'
  if (status === 429) return 'RATE_LIMITED'
  return 'INTERNAL'
}

/* 把错误响应归一成固定信封。后端给了信封就原样用；FastAPI 默认的校验 / 解析错误（{detail: ...}，
   实测 400 / 422）按 VALIDATION_ERROR，404 为 NOT_FOUND —— 这些说明后端在线，只是请求不合法；
   其余非信封响应（网关错误页 / 反代把请求回落到 index.html）才视为后端不可达。 */
async function errorOf(res: Response): Promise<ApiError> {
  const text = await res.text().catch(() => '')
  let body: unknown = null
  try { body = JSON.parse(text) } catch { /* 非 JSON */ }
  if (isObj(body) && isObj(body.error) && typeof body.error.code === 'string') {
    httpMirror.backendAvailable = true
    return body as unknown as ApiError
  }
  if (isObj(body) && 'detail' in body) {
    httpMirror.backendAvailable = true
    const code = res.status === 404 ? 'NOT_FOUND' : res.status === 400 || res.status === 422 ? 'VALIDATION_ERROR' : codeFor(res.status)
    return { error: { code, message: `HTTP ${res.status}`, request_id: '', details: body } }
  }
  httpMirror.backendAvailable = false
  return { error: { code: codeFor(res.status), message: `HTTP ${res.status}`, request_id: '', details: { transport: true, http_status: res.status } } }
}

interface SendOptions {
  method?: string
  body?: BodyInit | null
  headers?: Record<string, string>
  signal?: AbortSignal | null
  /** 额外带 X-Guest-Token：认领接口需要同时证明游客归属 */
  withGuestHeader?: boolean
}

/* 发一次请求：带鉴权头；access token 过期（401）且持有 refresh token 时刷新后重试一次。
   所有端点与 SSE 都经过这里，所以 401 刷新对新增模块同样生效。 */
async function send(path: string, opts: SendOptions = {}, refreshed = false): Promise<Response> {
  const session = loadSession()
  const headers: Record<string, string> = { ...(opts.headers ?? {}) }
  if (!(opts.body instanceof FormData)) headers['Content-Type'] ??= 'application/json'
  const token = session?.access_token || guestToken()
  if (token) headers.Authorization = `Bearer ${token}`
  if (opts.withGuestHeader) {
    const g = guestToken()
    if (g) headers['X-Guest-Token'] = g
  }

  let res: Response
  try {
    res = await fetch(BASE + path, { method: opts.method ?? 'GET', body: opts.body ?? null, headers, signal: opts.signal ?? undefined })
  } catch (e) {
    if (isAbort(e)) throw e
    throw transportError('NETWORK_UNAVAILABLE')
  }

  if (res.status === 401 && !refreshed && session?.refresh_token) {
    if (await tryRefresh(session.refresh_token)) return send(path, opts, true)
  }
  return res
}

async function request<T>(path: string, opts: SendOptions = {}): Promise<T> {
  const res = await send(path, opts)
  if (!res.ok) throw new ApiHttpError(await errorOf(res))
  const text = res.status === 204 ? '' : await res.text()
  if (!text) {
    httpMirror.backendAvailable = true
    return undefined as T
  }
  try {
    httpMirror.backendAvailable = true
    return JSON.parse(text) as T
  } catch {
    throw transportError('BACKEND_UNAVAILABLE', 'non-json response')
  }
}

async function requestText(path: string): Promise<string> {
  const res = await send(path)
  if (!res.ok) throw new ApiHttpError(await errorOf(res))
  httpMirror.backendAvailable = true
  return res.text()
}

let refreshing: Promise<boolean> | null = null

/* /auth/refresh 采用轮换语义（FIX-07）：响应会带回新的 refresh_token，旧值随即失效。
   因此这里必须把新 refresh_token 一并写回会话，否则下一次刷新会拿旧 token 被拒（401）。 */
async function tryRefresh(refreshToken: string): Promise<boolean> {
  refreshing ??= (async () => {
    try {
      const res = await fetch(BASE + '/auth/refresh', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ refresh_token: refreshToken }) })
      if (!res.ok) return false
      const data = await res.json() as { access_token: string; expires_in?: number; refresh_token?: string }
      const current = loadSession()
      if (current) {
        saveSession({
          ...current,
          access_token: data.access_token,
          expires_in: data.expires_in,
          ...(data.refresh_token ? { refresh_token: data.refresh_token } : {})
        })
      }
      return true
    } catch {
      httpMirror.backendAvailable = false
      return false
    } finally { setTimeout(() => { refreshing = null }, 0) }
  })()
  return refreshing
}

/* ---------------- 镜像加载 ---------------- */

const inflight = new Map<string, Promise<void>>()
const loaded = new Set<string>()

/* 同一 key 的并发请求合并；加载过即不再重复（revalidate 强制刷新） */
function load(key: string, run: () => Promise<unknown>, options: { revalidate?: boolean } = {}): Promise<void> {
  if (!options.revalidate && loaded.has(key)) return Promise.resolve()
  const hit = inflight.get(key)
  if (hit) return hit
  const p: Promise<void> = run().then(() => { loaded.add(key) }).finally(() => { if (inflight.get(key) === p) inflight.delete(key) })
  inflight.set(key, p)
  return p
}

/* 供同步读取的调用点在数据未就绪时触发后台加载：失败不产生未处理的拒绝（网络层失败已置「后端不可达」） */
function ensure(key: string, run: () => Promise<unknown>) {
  void load(key, run).catch(e => console.warn(`[http] 加载 ${key} 失败：${(e as ApiHttpError)?.envelope?.error?.code ?? String(e)}`))
}

const asArray = <T,>(v: T[] | { items?: T[] } | null | undefined): T[] => (Array.isArray(v) ? v : (v?.items ?? []))

function upsert<T extends { id: number }>(list: T[], item: T) {
  const i = list.findIndex(x => x.id === item.id)
  if (i >= 0) list[i] = item
  else list.unshift(item)
}

/* ItineraryDetail 不带归属 / 标题 / 槽位 / 所属会话：用本机已知的那份补齐，没有才取默认 */
function detailToItinerary(d: WireItineraryDetail, extra: A.DetailContext = {}): Itinerary {
  const me = viewer()
  const base = findItinerary(Number(d?.itinerary_id ?? 0))
  return A.itineraryFromDetail(d, {
    userId: me.userId, guestId: me.userId == null ? me.guestId : null,
    conversationId: base?.conversation_id ?? null,
    request: base?.request_json ?? null,
    title: base?.title ?? null,
    ...extra
  })
}

/* 登录身份变化时清掉上一个身份的服务端数据，避免串号。
   登录保留 plan 缓存（游客的匿名行程登录后可认领），登出全部清掉 */
function resetMirrors(keepPlans: boolean) {
  loaded.clear()
  httpMirror.conversations = []
  httpMirror.itineraries = []
  httpMirror.feedback = []
  httpMirror.imports = []
  httpMirror.evalRuns = []
  httpMirror.pois = []
  httpMirror.facts = []
  httpMirror.factsLocale = null
  httpMirror.segmentsByConv = {}
  httpMirror.timelineByConv = {}
  conversationCache.clear()
  messageIdMap.clear()
  detailMessages.clear()
  localMessages.clear()
  lastSlotsByConv.clear()
  if (!keepPlans) {
    clearPlans()
    writeStreamRecord(null)
  }
}

/* 各列表的显式刷新：视图挂载 / 提交后调用，会真正重新请求；
   同步读取方的 ensure() 则只在未加载过时触发一次 */
export const refresh = {
  /* GET /pois 仅登录用户可读（游客 401）：游客不请求，镜像保持为空 */
  pois(): Promise<void> {
    if (!loadSession()) return Promise.resolve()
    return load('pois', async () => {
      httpMirror.pois = asArray(await request<WirePoi[]>('/pois')).map(A.poiFromWire)
    }, { revalidate: true })
  },
  /* 译文按内容语种取（th-TH 回退 en；zh-CN 只看原文）：换语言后按新 key 重新拉 */
  facts(locale: Locale): Promise<void> {
    if (!loadSession()) return Promise.resolve()
    const target = A.contentLocaleOf(locale)
    return load(`facts:${target}`, async () => {
      const rows = await request<WireFact[]>(target === 'zh-CN' ? '/facts' : `/facts?target_locale=${encodeURIComponent(target)}`)
      httpMirror.facts = asArray(rows).map(A.factFromWire)
      httpMirror.factsLocale = target
    }, { revalidate: true })
  },
  itineraries(): Promise<void> {
    if (!loadSession()) return Promise.resolve()
    return load('itineraries', async () => {
      // 服务端按 id 倒序；putPlan 逐条插到队首，所以先反转为升序，结果仍是最新在前
      const rows = asArray(await request<WireItineraryDetail[]>('/itineraries')).reverse()
      for (const d of rows) putPlan(detailToItinerary(d))
    }, { revalidate: true })
  },
  conversations(): Promise<void> {
    if (!loadSession() && !guestToken()) return Promise.resolve()
    return load('conversations', async () => {
      const me = viewer()
      httpMirror.conversations = asArray(await request<WireConversation[]>('/conversations')).map(c => A.conversationFromWire(c, me))
    }, { revalidate: true })
  },
  /* /admin/feedback 仅 admin：普通用户没有「查看自己的反馈」接口，只展示本会话提交过的 */
  feedback(): Promise<void> {
    if (loadSession()?.user.role !== 'admin') return Promise.resolve()
    return load('feedback', async () => {
      httpMirror.feedback = asArray(await request<WireFeedback[] | { items: WireFeedback[] }>('/admin/feedback?limit=100')).map(A.feedbackFromWire)
    }, { revalidate: true })
  },
  imports(): Promise<void> {
    if (loadSession()?.user.role !== 'admin') return Promise.resolve()
    return load('imports', async () => {
      httpMirror.imports = asArray(await request<WireImportBatch[]>('/admin/imports')).map(b => A.importBatchFromWire(b)).sort((a, b) => b.id - a.id)
    }, { revalidate: true })
  }
}

/* ---------------- SSE 流式 ---------------- */

/* 没收到终止事件就断流时的最大重连次数 */
export const STREAM_MAX_RECONNECTS = 2

/* 单次读取的空闲上限（毫秒）。
   后端最慢的静默段是 LLM 槽位抽取（实测 10–20 秒），取 90 秒足够宽容；
   超过即判定连接已死，转入重连/中断，避免流孤儿化把「发送」永久卡住。 */
export const STREAM_IDLE_MS = 90_000

export interface StreamMessageBody {
  content?: string
  text?: string
  choice?: { slot: string; value: unknown }
  conflict_choice?: { key: string; options: unknown[]; reason_key?: string }
  /* 结构化入口：首页五入口把 {intent, scope, city} 直接传给编排层 */
  action?: { intent?: string; scope?: string; city?: string }
  input_type?: 'text' | 'voice'
  locale?: Locale
}

function eventOf(convId: number, event: string, data: Record<string, unknown>): SseEvent | null {
  const conv = conversationCache.get(convId)?.conv
  switch (event) {
    case 'slots': {
      const raw = isObj(data.slots) ? data.slots : {}
      const slots = A.normalizeSlots(raw, A.asLocale(raw.locale, conv?.slots.locale))
      lastSlotsByConv.set(convId, slots)
      if (conv) conv.slots = slots
      return { event, data: { slots, missing: Array.isArray(data.missing) ? data.missing.map(String) : [] } }
    }
    case 'ask': {
      const ask = A.normalizeAsk(data)
      /* 推荐卡复用 ask 事件：其余字段（items / scope / city / unavailable_reason）
         原样透传，供前端拆成独立的 kind='recommend' 消息。 */
      if (data.slot !== 'recommend') return { event, data: ask }
      return { event, data: {
        ...ask,
        scope: String(data.scope ?? 'sights'),
        city: data.city == null || data.city === '' ? undefined : String(data.city),
        items: (Array.isArray(data.items) ? data.items : []) as RecommendItem[],
        ...(data.unavailable_reason ? { unavailable_reason: String(data.unavailable_reason) } : {})
      } }
    }
    case 'conflict':
      return { event, data: A.normalizeConflict(data) }
    case 'plan': {
      // plan 事件只有 itinerary_id 与计划：归属、所属会话与槽位用本轮信息补齐，写入行程缓存
      const it = detailToItinerary({ itinerary_id: Number(data.itinerary_id ?? 0), plan: data.plan as Itinerary['plan_json'], locale: conv?.slots.locale }, {
        conversationId: convId, request: lastSlotsByConv.get(convId) ?? conv?.slots ?? null
      })
      putPlan(it)
      return { event, data: { itinerary_id: it.id, plan: it.plan_json } }
    }
    case 'done':
      return { event, data: {
        message_id: Number(data.message_id ?? 0), latency_ms: Number(data.latency_ms ?? 0),
        awaiting_user: data.awaiting_user === true,
        ...(data.await ? { await: String(data.await) } : {}),
        ...(data.settled ? { settled: String(data.settled) } : {}),
        /* 固定澄清 / 问答兜底：后端用 done 携带 clarification_key，前端据此渲染气泡。
           此前这里漏透传，导致「你好」「你是什么模型」等只有 done 的轮次不显示任何回复。 */
        ...(data.clarification ? { clarification: true } : {}),
        ...(data.clarification_key ? { clarification_key: String(data.clarification_key) } : {}),
        ...(isObj(data.clarification_params) ? { clarification_params: data.clarification_params as Record<string, string> } : {}),
      } }
    case 'warning':
      return { event, data: { code: String(data.code ?? ''), message: String(data.message ?? ''), refs: Array.isArray(data.refs) ? data.refs.map(String) : [] } }
    case 'error':
      return { event, data: { code: String(data.code ?? 'INTERNAL'), message: String(data.message ?? '') } }
    case 'explain_delta': {
      const purpose = data.purpose
      return {
        event,
        data: {
          text: String(data.text ?? ''),
          ...(purpose === 'explain' || purpose === 'qa' || purpose === 'chat' ? { purpose } : {}),
          ...(data.replace === true ? { replace: true } : {}),
        },
      }
    }
    case 'state':
      return { event, data: { state: String(data.state ?? '') } }
    case 'locale':
      return { event, data: { detected: String(data.detected ?? ''), declared: String(data.declared ?? ''), action: String(data.action ?? '') } }
    case 'tool':
      return { event, data: { name: String(data.name ?? ''), status: String(data.status ?? ''), ms: Number(data.ms ?? 0) } }
  }
  return null
}

function bodyOf(convId: number, input: StreamInput): StreamMessageBody {
  const locale = conversationCache.get(convId)?.conv.slots.locale ?? loadSession()?.user.locale ?? 'vi-VN'
  if (input.conflictChoice) return { conflict_choice: { key: input.conflictChoice.key, options: input.conflictChoice.options, reason_key: input.conflictChoice.reason_key }, input_type: 'text', locale }
  if (input.choice) return { choice: { slot: input.choice.slot, value: input.choice.value }, input_type: 'text', locale }
  return {
    content: input.text ?? '',
    ...(input.action ? { action: input.action } : {}),
    input_type: 'text', locale
  }
}

/* POST /conversations/{id}/messages 的 SSE 流（设计文档 §7.4）：
   - 按 event 字段分发（固定 11 种），不解析文本判断阶段；
   - 收到 done / error 即返回并主动关流（ask / conflict 后紧跟 done{awaiting_user:true}，服务端也会立即关流）；
   - 没收到终止事件就断流：带 Last-Event-ID 重连，最多 STREAM_MAX_RECONNECTS 次，仍失败抛 STREAM_INTERRUPTED；
   - 带正整数 id 的事件推进 Last-Event-ID；服务端补发的事件不带 id，用负数占位，保证不去重、不推进游标。 */
export async function* streamMessages(convId: number, input: StreamInput, signal?: AbortSignal): AsyncGenerator<SseEventWithId> {
  const rec = readStreamRecord()
  let lastAck = rec && rec.convId === convId ? rec.lastAck : 0
  let anonSeq = 0
  let attempt = 0
  let terminal = false
  const body = bodyOf(convId, input)
  // 首条消息的标题由服务端写入；这里先乐观更新本地会话，表现与 mock 一致
  const cached = conversationCache.get(convId)?.conv
  if (input.text && cached && cached.title === '新对话') cached.title = input.text.slice(0, 30)
  writeStreamRecord({ convId, input, lastAck, startedAt: Date.now() })

  try {
    while (true) {
      const res = await send(`/conversations/${convId}/messages`, {
        method: 'POST',
        body: JSON.stringify(body),
        headers: { Accept: 'text/event-stream', ...(lastAck > 0 ? { 'Last-Event-ID': String(lastAck) } : {}) },
        signal
      })
      if (!res.ok) {
        writeStreamRecord(null)
        throw new ApiHttpError(await errorOf(res))
      }
      if (!(res.headers.get('content-type') ?? '').includes('text/event-stream') || !res.body) {
        writeStreamRecord(null)
        throw transportError('BACKEND_UNAVAILABLE', 'response is not an event stream')
      }
      httpMirror.backendAvailable = true

      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      const parser = createSseParser()
      let idleTimer: ReturnType<typeof setTimeout> | undefined
      try {
        for (;;) {
          /* 空闲看门狗：后端进程被杀（无 TCP RST）或网络半开时，reader.read() 会永远挂着，
             既不返回也不报错——整条流因此"孤儿化"，finally 不执行，store 的 streaming
             卡在 true，之后每次点发送都卡在 waitIdle 里，表现为「连消息都发不出去」。
             用单次读的空闲超时把它变成异常，落到下面的重连/中断分支，让状态机复位。 */
          const idle = new Promise<never>((_, reject) => {
            idleTimer = setTimeout(
              () => reject(transportError('STREAM_INTERRUPTED', 'stream idle timeout')),
              STREAM_IDLE_MS,
            )
          })
          const { value, done } = await Promise.race([reader.read(), idle])
          if (idleTimer !== undefined) { clearTimeout(idleTimer); idleTimer = undefined }
          for (const frame of done ? parser.flush() : parser.push(decoder.decode(value, { stream: true }))) {
            const parsed = sseEventOf(frame)
            if (!parsed) continue
            const data = eventOf(convId, parsed.event, parsed.data)
            if (!data) continue
            const seq = frame.id != null && /^\d+$/.test(frame.id) ? Number(frame.id) : -(++anonSeq)
            if (seq > lastAck) {
              lastAck = seq
              const cur = readStreamRecord()
              if (cur && cur.convId === convId) writeStreamRecord({ ...cur, lastAck: seq, startedAt: Date.now() })
            }
            terminal = data.event === 'done' || data.event === 'error'
            yield { ...data, id: seq } as SseEventWithId
            if (terminal) return
          }
          if (done) break
        }
      } catch (e) {
        if (isAbort(e)) throw e
        // 读流途中网络断开 / 空闲超时：落到下面的重连
      } finally {
        if (idleTimer !== undefined) clearTimeout(idleTimer)
        void reader.cancel().catch(() => {})
      }

      if (attempt >= STREAM_MAX_RECONNECTS) throw transportError('STREAM_INTERRUPTED')
      attempt += 1
      await new Promise(resolve => setTimeout(resolve, 300 * 2 ** (attempt - 1)))
    }
  } finally {
    if (terminal) writeStreamRecord(null)
  }
}

/* 流式恢复记录：仍在窗口内才算「未完成」（服务端只补发 30 秒窗口） */
export function streamStateOf(convId: number): StreamState | null {
  const rec = readStreamRecord()
  if (!rec || rec.convId !== convId || Date.now() - rec.startedAt > STREAM_RESUME_WINDOW_MS) return null
  const slots = lastSlotsByConv.get(convId) ?? conversationCache.get(convId)?.conv.slots ?? defaultSlots('vi-VN')
  return { status: 'streaming', input: rec.input, produced: 0, lastAck: rec.lastAck, startedAt: rec.startedAt, seq: rec.lastAck, turnKey: '', slotsSnapshot: slots, askRound: 0 }
}

/* Last-Event-ID 续流：同一输入重发并带上已确认的事件 id */
export async function* resumeStream(convId: number, lastAck: number): AsyncGenerator<SseEventWithId> {
  const rec = readStreamRecord()
  if (!rec || rec.convId !== convId) return
  writeStreamRecord({ ...rec, lastAck: Math.max(rec.lastAck, lastAck) })
  yield* streamMessages(convId, rec.input)
}

/* ---------------- 端点 ---------------- */

async function fetchItinerary(id: number): Promise<Itinerary> {
  // 游客读不了 GET /itineraries/{id}（后端仅所有者可读）：用本轮 SSE plan 事件缓存的真实数据只读展示
  if (!loadSession()) {
    const cached = cachedPlan(id)
    if (cached) return cached
  }
  const it = detailToItinerary(await request<WireItineraryDetail>(`/itineraries/${id}`))
  putPlan(it)
  return JSON.parse(JSON.stringify(it)) as Itinerary
}

export const http = {
  /* ---- auth / meta（M1 已有，语义不变） ---- */
  async register(email: string, password: string, locale: Locale, displayName: string, remember = false): Promise<HttpSession> {
    const data = await request<HttpSession>('/auth/register', { method: 'POST', body: JSON.stringify({ email, password, locale, display_name: displayName, remember_me: remember }) })
    resetMirrors(true)
    saveSession(data, remember)
    return data
  },
  async login(email: string, password: string, remember = false): Promise<HttpSession> {
    const data = await request<HttpSession>('/auth/login', { method: 'POST', body: JSON.stringify({ email, password, remember_me: remember }) })
    resetMirrors(true)
    saveSession(data, remember)
    return data
  },
  logout(): void {
    const s = loadSession()
    if (s?.access_token) void fetch(BASE + '/auth/logout', { method: 'POST', headers: { Authorization: `Bearer ${s.access_token}` } }).catch(() => {})
    saveSession(null)
    resetMirrors(false)
  },
  async patchMe(patch: Partial<Pick<User, 'locale' | 'display_name' | 'memory_enabled'>>): Promise<User> {
    return request<User>('/auth/me', { method: 'PATCH', body: JSON.stringify(patch) })
  },
  async guestSession(): Promise<{ guest_token: string; device_id: string }> {
    // 已有未过期令牌则直接复用：后端 /guest/session 按 IP 限流（防刷），
    // 而三个视图每次进入都会调本方法，无脑重取会把正常浏览打到 429。
    const existing = localStorage.getItem(GUEST_KEY)
    if (existing && !isJwtExpired(existing)) {
      const dev = localStorage.getItem(GUEST_DEVICE_KEY) || ''
      return { guest_token: existing, device_id: dev }
    }
    const r = await request<{ guest_token: string; device_id: string }>('/guest/session', { method: 'POST' })
    localStorage.setItem(GUEST_KEY, r.guest_token)
    if (r.device_id) localStorage.setItem(GUEST_DEVICE_KEY, r.device_id)
    return r
  },
  config(): Promise<{ locales: Locale[]; rhythm: Record<string, { poi_cap: number; walk_cap: number }>; anon: { device_daily: number; ip_daily: number }; demo: boolean }> {
    return request('/meta/config', { method: 'GET' })
  },

  /* ---- conversations ---- */
  /* GET /conversations 找不到 / 无权访问时返回 null，由调用方按「开新会话」处理 */
  async getConversation(convId: number): Promise<Conversation | null> {
    let detail: WireConversationDetail
    try {
      detail = await request<WireConversationDetail>(`/conversations/${convId}`)
    } catch (e) {
      const code = (e as ApiHttpError)?.envelope?.error?.code
      if (code === 'NOT_FOUND' || code === 'AUTH_FORBIDDEN') return null
      throw e
    }
    if (!detail?.conversation) return null
    const conv = A.conversationFromWire(detail.conversation, viewer())
    // 后端按 id 倒序返回最近 50 条：反转为升序后再分配本地 id，并留给紧随其后的 listMessages 复用
    detailMessages.set(convId, A.messagesFromWire([...asArray(detail.messages)].reverse(), convId))
    conversationCache.set(convId, { conv, title: conv.title, status: conv.status })
    upsert(httpMirror.conversations, conv)
    return conv
  },
  /* 会话的本机最新状态（不发请求）：标题 / 槽位随流式事件更新 */
  cachedConversation(convId: number): Conversation | null {
    return conversationCache.get(convId)?.conv ?? null
  },
  /* 只改标题 / 状态会同步服务端；槽位等后端没有更新接口，只更新本地缓存 */
  async saveConversation(conv: Conversation): Promise<void> {
    upsert(httpMirror.conversations, conv)
    const hit = conversationCache.get(conv.id)
    if (hit) hit.conv = conv
    // 标题 / 状态有变化才同步服务端；槽位等后端没有更新接口，只更新本地缓存
    if (!hit || (hit.title === conv.title && hit.status === conv.status)) return
    try {
      await request(`/conversations/${conv.id}`, { method: 'PATCH', body: JSON.stringify({ title: conv.title, status: conv.status }) })
      conversationCache.set(conv.id, { conv, title: conv.title, status: conv.status })
    } catch (e) {
      console.warn(`[http] 保存会话失败：${(e as ApiHttpError)?.envelope?.error?.code ?? String(e)}`)
    }
  },
  async createConversation(locale: Locale): Promise<Conversation> {
    const conv = A.conversationFromWire(await request<WireConversation>('/conversations', { method: 'POST', body: JSON.stringify({ locale }) }), viewer())
    conversationCache.set(conv.id, { conv, title: conv.title, status: conv.status })
    upsert(httpMirror.conversations, conv)
    return conv
  },
  async listMessages(convId: number): Promise<ChatMessage[]> {
    const hit = detailMessages.get(convId)
    let msgs = hit
    if (!msgs) {
      try {
        const raw = await request<WireMessage[]>(`/conversations/${convId}/messages?limit=50`)
        msgs = A.messagesFromWire([...asArray(raw)].reverse(), convId)
      } catch (e) {
        /* 会话不属于当前用户（换账号 / 游客会话残留）时后端返回 403。
           这里**必须容错成空列表**而不是往上抛：抛出去会经错误码中枢
           显示成「无权访问」，用户看到的是一个红字报错，而不是"这个会话没了"。
           `getConversation` 早已对 403 返回 null（进而新建会话），
           但 listMessages 之前没跟上，导致同一个 403 在两条路径上表现不一致。
           顺带覆盖 404：会话被删也按空处理。 */
        const code = (e as ApiHttpError)?.envelope?.error?.code
        if (code === 'AUTH_FORBIDDEN' || code === 'NOT_FOUND') {
          msgs = []
        } else {
          throw e
        }
      }
    }
    detailMessages.delete(convId)
    localMessages.set(convId, msgs)
    return msgs
  },
  /* 同步读取用：触发一次后台拉取，数据到达后镜像自动更新 */
  listConversations(): Conversation[] {
    ensure('conversations', () => refresh.conversations())
    return [...httpMirror.conversations]
  },
  lastMessageId(convId: number): number {
    const msgs = localMessages.get(convId)
    return msgs?.length ? msgs[msgs.length - 1].id : 0
  },
  /* 保存单条消息：服务端在 done 时自己落库整轮内容，这里只记本机会话，用于 lastMessageId */
  saveMessage(msg: ChatMessage) {
    const msgs = localMessages.get(msg.conversation_id) ?? (localMessages.set(msg.conversation_id, []), localMessages.get(msg.conversation_id)!)
    const i = msgs.findIndex(m => m.id === msg.id)
    if (i >= 0) msgs[i] = msg
    else msgs.push(msg)
  },
  removeMessage(id: number) {
    for (const msgs of localMessages.values()) {
      const i = msgs.findIndex(m => m.id === id)
      if (i >= 0) msgs.splice(i, 1)
    }
  },
  /* 分段：服务端列表 + 本会话内本地创建的（负数 id；后端没有创建分段的接口） */
  async listSegments(convId: number): Promise<Segment[]> {
    const remote = asArray(await request<WireSegment[]>(`/conversations/${convId}/segments`)).map(A.segmentFromWire)
    const local = (httpMirror.segmentsByConv[convId] ?? []).filter(s => s.id < 0 && !remote.some(r => r.start_message_id === s.start_message_id && r.end_message_id === s.end_message_id))
    httpMirror.segmentsByConv[convId] = [...remote, ...local]
    return [...httpMirror.segmentsByConv[convId]]
  },
  createSegment(convId: number, startId: number, endId: number): Segment | null {
    const list = httpMirror.segmentsByConv[convId] ?? (httpMirror.segmentsByConv[convId] = [])
    if (list.some(s => s.start_message_id === startId && s.end_message_id === endId)) return null
    const seg: Segment = { id: localSegmentId(), conversation_id: convId, marker: `规划 #${list.length + 1}`, start_message_id: startId, end_message_id: endId, collapsed: false }
    list.push(seg)
    return seg
  },
  async updateSegment(segId: number, patch: { marker?: string; collapsed?: boolean }): Promise<void> {
    for (const list of Object.values(httpMirror.segmentsByConv)) {
      const local = list.find(s => s.id === segId)
      if (local) Object.assign(local, patch)
    }
    // 本地分段（负数 id）没有服务端记录，不下发
    if (segId > 0) await request(`/segments/${segId}`, { method: 'PATCH', body: JSON.stringify(patch) })
  },
  /* 时间轴：服务端节点由消息派生（已按消息 id 升序）+ 本会话内本地新增的 */
  async listTimeline(convId: number): Promise<TimelineNode[]> {
    const remote = A.timelineFromWire(await request<WireTimelineNode[]>(`/conversations/${convId}/timeline`), convId)
    const keyOf = (n: TimelineNode) => `${n.type}|${n.message_id}|${n.label}`
    const remoteKeys = new Set(remote.map(keyOf))
    const local = (httpMirror.timelineByConv[convId] ?? []).filter(n => !remoteKeys.has(keyOf(n)))
    return [...remote, ...local].sort((a, b) => a.message_id - b.message_id)
  },
  /* 后端没有写入时间轴节点的接口：只记在本会话 */
  addTimelineNode(convId: number, type: TimelineNode['type'], messageId: number, label: string): TimelineNode {
    const list = httpMirror.timelineByConv[convId] ?? (httpMirror.timelineByConv[convId] = [])
    const node: TimelineNode = { id: localTimelineId(), conversation_id: convId, type, message_id: messageId, label, created_at: new Date().toISOString() }
    list.push(node)
    return node
  },

  /* ---- itineraries ---- */
  async getItinerary(id: number): Promise<Itinerary> {
    try {
      return await fetchItinerary(id)
    } catch (e) {
      // 登录后看登录前生成的匿名行程：服务端 403，但本机有它的真实数据，仍可只读展示并认领
      const code = (e as ApiHttpError)?.envelope?.error?.code
      if ((code === 'AUTH_FORBIDDEN' || code === 'NOT_FOUND') && cachedPlan(id)) return cachedPlan(id)!
      throw e
    }
  },
  /* 删除行程（仅所有者：登录按 user_id、游客按本设备 guest_id）。
     成功后即时从镜像与计划缓存移除，列表/详情不再显示；分享链接随之失效。 */
  async deleteItinerary(id: number): Promise<void> {
    await request<{ deleted: boolean; itinerary_id: number }>(`/itineraries/${id}`, { method: 'DELETE' })
    dropPlan(id)
  },
  /* 分享页：公开只读，返回该行程当前的计划（实时联动，不是快照）。不是自己的行程，不写入缓存 */
  async getByShareToken(token: string): Promise<Itinerary> {
    return A.itineraryFromDetail(await request<WireItineraryDetail>(`/share/${encodeURIComponent(token)}`), {})
  },
  /* 同步读取：登录用户的服务端行程 + 本会话内产生的（plan 缓存）；游客只有后者。
     后端没有按设备列出行程的接口，所以游客只能看到本会话生成的匿名行程 */
  listItineraries(): Itinerary[] {
    const me = viewer()
    if (me.userId) ensure('itineraries', () => refresh.itineraries())
    const seen = new Set<number>()
    const out: Itinerary[] = []
    for (const it of httpMirror.itineraries) {
      const mine = me.userId != null ? it.user_id === me.userId : it.user_id == null
      if (!mine || seen.has(it.id)) continue
      seen.add(it.id)
      out.push(it)
    }
    return out.sort((a, b) => b.created_at.localeCompare(a.created_at))
  },
  /* 由确认后的槽位生成行程（§7.3）。当前 UI 没有调用点：对话里的行程由 SSE plan 事件产出 */
  async createItinerary(slots: Slots, locale: Locale, conversationId: number | null = null): Promise<Itinerary> {
    const it = detailToItinerary(await request<WireItineraryDetail>('/itineraries', { method: 'POST', body: JSON.stringify({ request: slots, locale, conversation_id: conversationId }) }), { conversationId, request: slots })
    if (it.id > 0) putPlan(it)
    return it
  },
  /* 免登录生成「两天一晚」（游客令牌；days 由服务端强制为 2）。当前 UI 没有调用点 */
  async createAnonymousItinerary(slots: Slots, locale: Locale, conversationId: number | null = null): Promise<Itinerary> {
    const it = detailToItinerary(await request<WireItineraryDetail>('/itineraries/anonymous', { method: 'POST', body: JSON.stringify({ request: slots, locale, conversation_id: conversationId }) }), { userId: null, conversationId, request: slots })
    if (it.id > 0) putPlan(it)
    return it
  },
  /* 重排必带 Idempotency-Key（同 key 10 分钟内返回同一结果）；锁定 / 解锁 / 锁天也走这里的状态变更类型 */
  async replan(id: number, change: ReplanChange, idempotencyKey: string): Promise<{ itinerary: Itinerary; diff: ReplanDiff }> {
    const base = findItinerary(id) ?? await fetchItinerary(id)
    const r = await request<WireReplanResult>(`/itineraries/${id}/replan`, { method: 'POST', body: JSON.stringify({ change }), headers: { 'Idempotency-Key': idempotencyKey } })
    const out = A.replanFromWire(r, base, change)
    putPlan(out.itinerary)
    return { itinerary: JSON.parse(JSON.stringify(out.itinerary)) as Itinerary, diff: out.diff }
  },
  /* AI 放置建议：待添加途经点 → 「哪一天 + 上午/中午/晚上」（LLM 推荐，服务端带规则兜底） */
  async suggestPlacement(id: number, poiIds: number[]): Promise<PlacementSuggestionResult> {
    const r = await request<WirePlacementSuggestionResult>(`/itineraries/${id}/suggest-placement`, {
      method: 'POST',
      body: JSON.stringify({ poi_ids: poiIds })
    })
    return {
      placements: (r?.placements ?? []).map(p => ({
        poi_id: Number(p.poi_id),
        day_index: Number(p.day_index),
        slot: (p.slot === 'noon' || p.slot === 'evening') ? p.slot : 'morning',
        reason: String(p.reason ?? '')
      })),
      source: r?.source === 'llm' ? 'llm' : 'heuristic'
    }
  },
  async claim(id: number): Promise<Itinerary> {
    // 认领需要同时证明登录身份与游客归属：Authorization 带 access token，另以 X-Guest-Token 头带游客令牌
    const it = detailToItinerary(await request<WireItineraryDetail>(`/itineraries/${id}/claim`, { method: 'POST', withGuestHeader: true }))
    putPlan(it)
    return JSON.parse(JSON.stringify(it)) as Itinerary
  },
  async shareStatus(id: number): Promise<WireShareStatus> {
    return request<WireShareStatus>(`/itineraries/${id}/share`)
  },
  /* 尚未分享过的行程在此创建分享；已分享的换发新令牌，旧链接立即失效 */
  async createShare(id: number): Promise<WireShareStatus> {
    return request<WireShareStatus>(`/itineraries/${id}/share`, { method: 'POST' })
  },
  async revokeShare(id: number): Promise<WireShareStatus> {
    return request<WireShareStatus>(`/itineraries/${id}/share`, { method: 'DELETE' })
  },
  /* 导出文本：服务端按当前语种渲染 */
  exportText(id: number): Promise<string> {
    return requestText(`/itineraries/${id}/export?format=text`)
  },
  /* 手动重建离线快照（自包含，前端仍写本机 IndexedDB） */
  async offlineSnapshot(id: number): Promise<WireOfflineSnapshot> {
    return request<WireOfflineSnapshot>(`/itineraries/${id}/offline-snapshot`, { method: 'POST' })
  },

  /* ---- pois / facts / feedback ---- */
  listPois(category?: string): Poi[] {
    if (loadSession()) ensure('pois', () => refresh.pois())
    return category ? httpMirror.pois.filter(p => p.category === category) : httpMirror.pois
  },
  /* GET /facts 只按 fact_key / category / poi_id 过滤，不能按 id 取：整表拉一次后在本地检索 */
  listFacts(filter: { category?: string; status?: string; keyword?: string } = {}, locale: Locale = A.currentLocale()): FactRecord[] {
    ensure(`facts:${A.contentLocaleOf(locale)}`, () => refresh.facts(locale))
    const k = filter.keyword?.toLowerCase()
    return httpMirror.facts.filter(f => (!filter.category || f.category === filter.category) && (!filter.status || f.status === filter.status) && (!k || f.fact_key.toLowerCase().includes(k) || f.question.toLowerCase().includes(k) || f.answer_text.toLowerCase().includes(k)))
  },
  getFact(id: number): FactRecord | null {
    return this.listFacts().find(f => f.id === id) ?? null
  },
  /* 出处译文：按内容语种（th-TH 回退 en）取事实表里的缓存译文；没有译文返回 null，调用方沿用计划里自带的那份 */
  citationTranslation(factId: number, locale: Locale, fallback: Citation): Citation | null {
    const target = A.contentLocaleOf(locale)
    ensure(`facts:${target}`, () => refresh.facts(locale))
    const t = httpMirror.facts.find(f => f.id === factId)?.translations?.[target]
    if (!t || t.status === 'missing' || !(t.quote || t.answer)) return null
    return { ...fallback, translated_text: t.quote || t.answer || fallback.translated_text, translation_status: t.status }
  },
  async submitFeedback(input: { fact_id: number | null; itinerary_id: number | null; kind: Feedback['kind']; user_value: string; note: string; scenic_id?: string | null; scenic_name?: string | null }): Promise<Feedback> {
    // 景区详情页「报告问题」没有 fact 归属：走通用端点 POST /feedback（fact_id 可空）。
    // 此前这里直接抛 UNSUPPORTED_BY_SERVER，导致 fact_feedback 长期 0 行、反馈闭环从未跑通。
    const path = input.fact_id == null ? '/feedback' : `/facts/${input.fact_id}/feedback`
    // OpenAPI 的 user_value 是 object：以 {value} 包裹发送
    const fb = A.feedbackFromWire(await request<WireFeedback>(path, {
      method: 'POST',
      body: JSON.stringify({ kind: input.kind, itinerary_id: input.itinerary_id ?? null, user_value: { value: input.user_value }, note: input.note || null, scenic_id: input.scenic_id ?? null, scenic_name: input.scenic_name ?? null })
    }))
    upsert(httpMirror.feedback, fb)
    return fb
  },

  /* ---- admin ---- */
  listFeedback(status?: string): Feedback[] {
    ensure('feedback', () => refresh.feedback())
    return status ? httpMirror.feedback.filter(f => f.status === status) : [...httpMirror.feedback]
  },
  async reviewFeedback(id: number, action: 'accept' | 'reject' | 'hold'): Promise<Feedback> {
    const fb = A.feedbackFromWire(await request<WireFeedback>(`/admin/feedback/${id}`, { method: 'PATCH', body: JSON.stringify({ action }) }))
    upsert(httpMirror.feedback, fb)
    return fb
  },
  listImports(): ImportBatch[] {
    ensure('imports', () => refresh.imports())
    return [...httpMirror.imports]
  },
  /* 后端导入只接受 CSV（multipart file）：Markdown 导入没有服务端实现 */
  async importFile(filename: string, text: string): Promise<ImportBatch> {
    if (!/\.csv$/i.test(filename)) throw unsupportedByServer('Markdown 导入（后端仅支持 CSV）')
    const form = new FormData()
    form.append('file', new Blob([text], { type: 'text/csv' }), filename)
    form.append('kind', 'csv')
    const res = await request<WireImportBatch>('/admin/imports', { method: 'POST', body: form })
    const batch = A.importBatchFromWire(res, filename)
    upsert(httpMirror.imports, batch)
    return batch
  },
  /* 后端没有跑批列表接口（只有创建与按 id 查询）：列表只含本会话取到的 */
  async getEvalRun(id: number): Promise<EvalRun | null> {
    try {
      const run = A.evalRunFromWire(await request<WireEvalRun>(`/admin/eval/runs/${id}`))
      upsert(httpMirror.evalRuns, run)
      return run
    } catch (e) {
      if ((e as ApiHttpError)?.envelope?.error?.code === 'NOT_FOUND') return null
      throw e
    }
  },
  evalRuns(): EvalRun[] {
    return [...httpMirror.evalRuns].sort((a, b) => b.id - a.id)
  },

  /* ---- SSE ---- */
  streamMessages,
  streamStateOf,
  resumeStream,
  /* 仍在流式恢复记录里的输入（不论是否超出 30 秒窗口）：有记录说明上一轮没正常结束 */
  pendingStreamInput(convId: number): StreamInput | null {
    const rec = readStreamRecord()
    return rec && rec.convId === convId ? rec.input : null
  }
}
