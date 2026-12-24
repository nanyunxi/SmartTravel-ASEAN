/* 后端响应形状（types.ts 的 Wire*）→ 前端内存形状。纯映射，不发请求。
   供 http.ts 在 VITE_USE_MOCK=false 时使用；mock 模式不经过这里。 */
import type {
  ChatMessage, Citation, ConflictOption, ConstraintGrade, Conversation, DayOrigin, DayPlan, EvalRun, FactRecord, Feedback, ImportBatch,
  Itinerary, ItineraryStatus, Locale, Plan, Poi, PoiCategory, RecommendItem, ReplanChange, ReplanDiff, Segment, Slots, Stop,
  TimelineNode, ValidatorReport, Verdict, VerdictIssue, VerdictRepair, WireConflictOption, WireConversation, WireEvalRun, WireFact, WireFeedback, WireImportBatch,
  WireItineraryDetail, WireMessage, WirePoi, WireReplanResult, WireSegment, WireTimelineNode
} from './types'
import { messageIdMap, nextLocalMessageId } from './httpMirror'
import { defaultSlots } from './mock/engine'
import { i18n } from '@/i18n'

const LOCALES: Locale[] = ['zh-CN', 'en', 'vi-VN', 'th-TH']
const STATUSES: ItineraryStatus[] = ['draft', 'validated', 'unverified', 'reference_based', 'failed', 'offline_saved']
const CATEGORIES: PoiCategory[] = ['scenic', 'food', 'market', 'transport', 'hotel', 'meal']

function isObj(v: unknown): v is Record<string, unknown> {
  return !!v && typeof v === 'object' && !Array.isArray(v)
}
function arr(v: unknown): unknown[] {
  return Array.isArray(v) ? v : []
}
export function asLocale(v: unknown, fallback: Locale = 'vi-VN'): Locale {
  return (LOCALES as string[]).includes(v as string) ? (v as Locale) : fallback
}
/* th 的内容层回退 en（设计文档 §10.1） */
export function contentLocaleOf(locale: Locale): Locale {
  return locale === 'th-TH' ? 'en' : locale
}
export function currentLocale(): Locale {
  return asLocale(i18n.global.locale.value)
}

/* 按指定语种取语言包文案（th-TH 等缺 key 的语种回退 en），支持 {name} 占位 */
export function message(locale: Locale, key: string, params: Record<string, unknown> = {}): string {
  const pick = (loc: Locale): unknown => key.split('.').reduce<unknown>((o, k) => (isObj(o) ? o[k] : undefined), i18n.global.getLocaleMessage(loc))
  const candidates: Locale[] = locale === 'en' ? ['en'] : [locale, 'en']
  for (const loc of candidates) {
    const raw = pick(loc)
    if (typeof raw === 'string') return raw.replace(/\{(\w+)\}/g, (_, k: string) => String(params[k] ?? ''))
  }
  return key
}
function hasKey(key: unknown): key is string {
  return typeof key === 'string' && i18n.global.te(key, 'en')
}

/* ---- 槽位 / 计划 ---- */

export function normalizeSlots(raw: Partial<Slots> | null | undefined, locale: Locale): Slots {
  const base = defaultSlots(locale)
  if (!isObj(raw)) return base
  const party: Record<string, unknown> = isObj(raw.party) ? raw.party : {}
  const int = (v: unknown, d: number) => { const n = Number(v); return Number.isFinite(n) ? Math.trunc(n) : d }
  const o = isObj(raw.origin) ? raw.origin : null
  return {
    ...base,
    days: Math.min(5, Math.max(1, int(raw.days, base.days))),
    origin: o ? { name: String(o.name ?? ''), name_zh: String(o.name_zh ?? o.name ?? ''), lat: Number(o.lat), lng: Number(o.lng), poi_id: o.poi_id == null ? undefined : Number(o.poi_id) } : null,
    party: { adults: Math.max(0, int(party.adults, 1)), elders: Math.max(0, int(party.elders, 0)), children: Math.max(0, int(party.children, 0)) },
    budget_cny: raw.budget_cny == null ? null : Number(raw.budget_cny),
    diet: arr(raw.diet).map(String),
    interests: arr(raw.interests).map(String),
    rhythm: raw.rhythm === 'intensive' ? 'intensive' : 'relaxed',
    must_visit: arr(raw.must_visit).map(Number).filter(Number.isFinite),
    locale: asLocale(raw.locale, locale),
    start_date: raw.start_date || base.start_date,
    start_time: raw.start_time || base.start_time,
    opt_in: arr(raw.opt_in).map(String),
    strength: raw.strength === 'weak' ? 'weak' : raw.strength === 'normal' ? 'normal' : undefined,
    budget_per_day_cny: raw.budget_per_day_cny == null ? null : Number(raw.budget_per_day_cny)
  }
}

function normalizeCitation(raw: unknown): Citation {
  const c = isObj(raw) ? raw : {}
  return {
    fact_id: Number(c.fact_id ?? 0), fact_key: String(c.fact_key ?? ''),
    original_text: String(c.original_text ?? ''), original_lang: 'zh-CN',
    translated_text: String(c.translated_text ?? c.original_text ?? ''),
    translation_status: c.translation_status === 'reviewed' || c.translation_status === 'missing' ? c.translation_status : c.translation_status === 'pending' ? 'pending' : 'machine',
    show_original_default: !!c.show_original_default,
    fetched_at: String(c.fetched_at ?? ''), published_at: c.published_at == null ? null : String(c.published_at),
    url: String(c.url ?? ''), source_title: String(c.source_title ?? ''), publisher: String(c.publisher ?? ''),
    locator: String(c.locator ?? ''), answer_text: String(c.answer_text ?? ''),
    constraint_grade: (['hard', 'reference', 'blocked'] as ConstraintGrade[]).includes(c.constraint_grade as ConstraintGrade) ? c.constraint_grade as ConstraintGrade : 'reference'
  }
}

export function normalizeStop(raw: unknown): Stop {
  const s = isObj(raw) ? raw : {}
  const t = isObj(s.travel) ? s.travel : null
  return {
    seq: Number(s.seq ?? 0), poi_id: Number(s.poi_id),
    name_zh: String(s.name_zh ?? ''), name_vi: String(s.name_vi ?? ''), name_en: String(s.name_en ?? ''), name_th: String(s.name_th ?? ''),
    address_zh: String(s.address_zh ?? ''),
    category: (CATEGORIES as string[]).includes(s.category as string) ? s.category as PoiCategory : 'scenic',
    arrive: String(s.arrive ?? ''), leave: String(s.leave ?? ''),
    stay_minutes: Number(s.stay_minutes ?? 0), walk_minutes: Number(s.walk_minutes ?? 0),
    travel: t ? {
      mode: t.mode === 'transit' || t.mode === 'driving' || t.mode === 'rest' ? t.mode : 'walking', minutes: Number(t.minutes ?? 0),
      from: String(t.from ?? ''), from_zh: String(t.from_zh ?? ''), to_zh: String(t.to_zh ?? ''), estimated: !!t.estimated,
      distance_m: t.distance_m == null ? undefined : Number(t.distance_m), note: t.note == null ? undefined : String(t.note)
    } : null,
    ticket_cny: Number(s.ticket_cny ?? 0), ticket_note: s.ticket_note == null ? null : String(s.ticket_note), ticket_known: !!s.ticket_known,
    citations: arr(s.citations).map(normalizeCitation),
    warnings: arr(s.warnings).map(String),
    locked: !!s.locked
  }
}

export function normalizePlan(raw: unknown): Plan {
  const p = isObj(raw) ? raw : {}
  return {
    days: arr(p.days).map((d): DayPlan => {
      const day = isObj(d) ? d : {}
      return {
        day_index: Number(day.day_index ?? 0), date: String(day.date ?? ''),
        start_time: String(day.start_time ?? '09:00'), end_time: String(day.end_time ?? ''),
        walk_minutes: Number(day.walk_minutes ?? 0), cost_cny: Number(day.cost_cny ?? 0),
        cost_note: day.cost_note == null ? null : String(day.cost_note),
        stops: arr(day.stops).map(normalizeStop),
        origin: normalizeOrigin(day.origin),
        locked_day: !!day.locked_day
      }
    }),
    unplanned: arr(p.unplanned).map(normalizeStop)
  }
}

/* 每日出发地（enrich_plan 写入，前端展示用）：name 为界面语种名，address 取中文名 */
function normalizeOrigin(raw: unknown): DayOrigin | null {
  const o = isObj(raw) ? raw : null
  if (!o) return null
  const lat = Number(o.lat), lng = Number(o.lng)
  return {
    name: String(o.name ?? o.name_zh ?? ''), address: String(o.address ?? o.name_zh ?? ''),
    kind: o.kind === 'stay' ? 'stay' : 'origin', located: !!o.located,
    ...(Number.isFinite(lat) ? { lat } : {}), ...(Number.isFinite(lng) ? { lng } : {}),
    ...(o.poi_id == null ? {} : { poi_id: Number(o.poi_id) })
  }
}

/* ItineraryDetail 不带 request_json：用计划本身还原可知的槽位（天数 / 日期 / 出发地），其余取默认 */
function slotsFromPlan(plan: Plan, locale: Locale): Slots {
  const first = plan.days[0]
  const o = first?.origin
  return {
    ...defaultSlots(locale),
    days: Math.max(1, plan.days.length),
    start_date: first?.date || defaultSlots(locale).start_date,
    start_time: first?.start_time || '09:00',
    origin: o ? { name: o.name, name_zh: o.address || o.name, lat: Number(o.lat), lng: Number(o.lng), poi_id: o.poi_id } : null
  }
}

/* 与后端 default_title 同一口径："<出发地>出发 · N 天行程"；没有出发地时退到首个站点名 */
function fallbackTitle(plan: Plan): string {
  const first = plan.days[0]
  const origin = first?.origin?.address || first?.origin?.name || first?.stops[0]?.name_zh
  if (!origin) return '行程'
  return `${origin}出发 · ${plan.days.length} 天行程`
}

function normalizeStats(raw: unknown): Itinerary['solver_stats'] {
  const s = isObj(raw) ? raw : {}
  return { feasible: !!s.feasible, optimal: !!s.optimal, solve_ms: Number(s.solve_ms ?? 0), dropped: arr(s.dropped).map(String), relaxations: arr(s.relaxations).map(String) }
}

/* 校验裁决归一（后端 validator/verdict.py）。
   老报告没有 verdict 字段 → 返回 undefined，调用方按旧口径处理（不猜）。 */
function normalizeVerdict(raw: unknown): Verdict | undefined {
  if (!isObj(raw)) return undefined
  const status = raw.status
  if (status !== 'pass' && status !== 'repaired' && status !== 'degraded') return undefined
  const issues: VerdictIssue[] = arr(raw.issues).filter(isObj).map(i => ({
    ruleId: String(i.ruleId ?? i.code ?? ''),
    level: i.level === 'soft' ? 'soft' : 'hard',
    target: String(i.target ?? ''),
    message: String(i.message ?? ''),
    ...(i.fixHint ? { fixHint: String(i.fixHint) } : {})
  }))
  const repairs: VerdictRepair[] = arr(raw.repairs).filter(isObj).map(r => ({
    attempt: Number(r.attempt ?? 0),
    ruleId: String(r.ruleId ?? ''),
    action: String(r.action ?? ''),
    target: String(r.target ?? ''),
    before: String(r.before ?? ''),
    after: String(r.after ?? '')
  }))
  return {
    status,
    issues,
    repairs,
    ...(raw.checkedAt ? { checkedAt: String(raw.checkedAt) } : {})
  }
}

export function normalizeReport(raw: unknown): ValidatorReport {
  const r = isObj(raw) ? raw : {}
  const passed = !!r.passed
  const verdict = normalizeVerdict(r.verdict)
  return {
    passed,
    verified: r.verified == null ? passed : !!r.verified,
    errors: arr(r.errors).map(e => (isObj(e) ? { code: String(e.code ?? ''), message: String(e.message ?? '') } : { code: String(e), message: '' })),
    warnings: arr(r.warnings).map(w => (isObj(w) ? { code: String(w.code ?? ''), refs: arr(w.refs).map(String) } : { code: String(w), refs: [] as string[] })),
    unverified_segments: arr(r.unverified_segments).map(s => (isObj(s) ? { from: String(s.from ?? ''), to: String(s.to ?? ''), reason: String(s.reason ?? '') } : { from: '', to: '', reason: String(s) })),
    reference_based_stops: arr(r.reference_based_stops).map(Number).filter(Number.isFinite),
    ...(typeof r.stop_count === 'number' ? { stop_count: r.stop_count } : {}),
    ...(verdict ? { verdict } : {})
  }
}

/* 与后端 status_from_report 同一口径：0 站行程没有"时段"可校验，必须判 failed。
   与后端一致地只认显式的 stop_count === 0（老报告缺字段时按原口径，不猜）。 */
function statusOfReport(report: ValidatorReport): ItineraryStatus {
  if (report.errors.length) return 'failed'
  if (report.stop_count === 0) return 'failed'
  if (report.unverified_segments.length) return 'unverified'
  if (report.reference_based_stops.length) return 'reference_based'
  return 'validated'
}

export interface DetailContext {
  userId?: number | null
  guestId?: string | null
  conversationId?: number | null
  request?: Slots | Partial<Slots> | null
  title?: string | null
  shareToken?: string | null
}

export function itineraryFromDetail(d: WireItineraryDetail, ctx: DetailContext = {}): Itinerary {
  const locale = asLocale(d?.locale)
  const plan = normalizePlan(d?.plan)
  return {
    id: Number(d?.itinerary_id ?? 0),
    user_id: ctx.userId ?? null,
    guest_id: ctx.userId == null ? (ctx.guestId ?? null) : null,
    conversation_id: ctx.conversationId ?? null,
    locale,
    title: ctx.title || fallbackTitle(plan),
    request_json: ctx.request ? normalizeSlots(ctx.request, locale) : slotsFromPlan(plan, locale),
    plan_json: plan,
    status: (STATUSES as string[]).includes(d?.status as string) ? d?.status as ItineraryStatus : 'draft',
    solver_stats: normalizeStats(d?.solver_stats),
    validator_report: normalizeReport(d?.validator_report),
    facts_snapshot: [...new Set(plan.days.flatMap(day => day.stops.flatMap(s => s.citations.map(c => c.fact_id))))].filter(n => Number.isFinite(n) && n > 0),
    share_token: ctx.shareToken ?? null,
    version: Number(d?.version ?? 1),
    created_at: new Date().toISOString()
  }
}

/* ---- 会话 / 消息 / 时间轴 ---- */

export function conversationFromWire(w: WireConversation, me: { userId: number | null; guestId: string | null }): Conversation {
  const locale = asLocale(w?.slots?.locale ?? w?.locale)
  return {
    id: Number(w?.id),
    user_id: w?.user_id ?? me.userId,
    guest_id: w?.user_id == null ? (w?.guest_id ?? me.guestId) : null,
    title: w?.title || '新对话',
    status: w?.status === 'archived' ? 'archived' : 'active',
    last_active_at: w?.last_active_at ?? new Date().toISOString(),
    slots: normalizeSlots(w?.slots, locale),
    ask_round: Number(w?.ask_round ?? 0),
    created_at: w?.created_at
  }
}

/* 后端 ask / conflict 里的 *_key 词表与前端语言包不一致，这里映射到前端 key：
   - 天数选项三个共用 ask.days.opt，按 value 展开成 ask.daysOpts.<n>
   - ask.party.opt.<x> → ask.partyOpts.<x>
   - ask.date.opt.<x> / ask.budget.opt.<x> → ask.dateOpts.<x> / ask.budgetOpts.<x>
   - explain.conflict.reason.<x> → conflict.reason.<x>
   语言包里仍不存在的 key 退到通用文案，避免 dev 环境缺 key 直接抛错 */
function optionLabelKey(key: unknown, value: unknown): string {
  if (key === 'ask.days.opt' && [1, 2, 3].includes(Number(value))) return `ask.daysOpts.${Number(value)}`
  if (typeof key === 'string' && key.startsWith('ask.party.opt.')) return `ask.partyOpts.${key.slice('ask.party.opt.'.length)}`
  if (typeof key === 'string' && key.startsWith('ask.date.opt.')) return `ask.dateOpts.${key.slice('ask.date.opt.'.length)}`
  if (typeof key === 'string' && key.startsWith('ask.budget.opt.')) return `ask.budgetOpts.${key.slice('ask.budget.opt.'.length)}`
  if (hasKey(key)) return key
  return 'chat.choiceGeneric'
}
function reasonKeyOf(key: unknown): string {
  if (typeof key === 'string' && key.startsWith('explain.conflict.reason.')) return `conflict.reason.${key.slice('explain.conflict.reason.'.length)}`
  return hasKey(key) ? key : 'conflict.reason.budget'
}
function conflictKeyOf(key: unknown, fallback: string): string {
  return hasKey(key) ? key : fallback
}

export function normalizeAsk(raw: unknown): NonNullable<ChatMessage['ask']> {
  const a = isObj(raw) ? raw : {}
  const out: NonNullable<ChatMessage['ask']> = {
    slot: String(a.slot ?? ''),
    question_key: hasKey(a.question_key) ? a.question_key : 'ask.party',
    options: arr(a.options).map((o): { label_key: string; value: unknown } => (isObj(o) ? { label_key: optionLabelKey(o.label_key, o.value), value: o.value } : { label_key: 'chat.choiceGeneric', value: o }))
  }
  /* summary 原样透传：它是「已了解」回显的数据，字段由后端决定，
     前端只负责展示，不做二次解释（避免两边口径漂移）。 */
  if (isObj(a.summary)) out.summary = a.summary as NonNullable<ChatMessage['ask']>['summary']
  return out
}

/* null 与空串统一成 null：推荐卡里「没有值」必须能被区分出来（显示「暂无公开数据」） */
function nullableStr(x: unknown): string | null {
  return x == null || x === '' ? null : String(x)
}

/* 推荐卡：后端 ask{slot:'recommend'} 里的 items 拆成独立的 kind='recommend' 消息。
   事实字段缺失一律归一成 null —— 前端显示「暂无公开数据」，绝不填占位值冒充事实。 */
export function normalizeRecommend(raw: unknown): NonNullable<ChatMessage['recommend']> {
  const a = isObj(raw) ? raw : {}
  const items: RecommendItem[] = arr(a.items).map((v): RecommendItem => {
    const it = isObj(v) ? v : {}
    const str = nullableStr
    return {
      poi_id: Number(it.poi_id ?? 0),
      name: String(it.name ?? ''),
      name_en: str(it.name_en),
      name_vi: str(it.name_vi),
      level: str(it.level),
      theme: str(it.theme),
      rating: typeof it.rating === 'number' ? it.rating : (it.rating == null ? null : Number(it.rating) || null),
      category: str(it.category),
      address: str(it.address),
      city: str(it.city),
      open_hours: str(it.open_hours),
      open_at: str(it.open_at),
      close_at: str(it.close_at),
      ticket: str(it.ticket),
      citations: arr(it.citations).map((c): Citation => {
        const x = isObj(c) ? c : {}
        return {
          fact_id: Number(x.fact_id ?? 0),
          fact_key: String(x.fact_key ?? ''),
          original_text: String(x.original_text ?? ''),
          original_lang: String(x.original_lang ?? 'zh-CN'),
          translated_text: String(x.translated_text ?? x.original_text ?? ''),
          translation_status: (x.translation_status === 'reviewed' || x.translation_status === 'machine' || x.translation_status === 'missing') ? x.translation_status : 'pending',
          show_original_default: x.show_original_default === true,
          fetched_at: String(x.fetched_at ?? ''),
          published_at: str(x.published_at),
          url: String(x.url ?? ''),
          source_title: String(x.source_title ?? ''),
          publisher: String(x.publisher ?? ''),
          locator: String(x.locator ?? ''),
          answer_text: String(x.answer_text ?? ''),
          constraint_grade: String(x.constraint_grade ?? 'reference')
        } as Citation
      })
    }
  })
  const reason = nullableStr(a.unavailable_reason)
  return {
    scope: String(a.scope ?? 'sights'),
    city: nullableStr(a.city),
    items,
    ...(reason ? { unavailable_reason: reason } : {})
  }
}

export function normalizeConflict(raw: unknown): NonNullable<ChatMessage['conflict']> {
  const c = isObj(raw) ? raw : {}
  const options: ConflictOption[] = arr(c.options).map((o): ConflictOption => {
    const w = (isObj(o) ? o : {}) as WireConflictOption
    const s = isObj(w.stats) ? w.stats : {}
    const num = (v: unknown) => (v == null || !Number.isFinite(Number(v)) ? undefined : Number(v))
    return {
      key: w.key === 'more' ? 'more' : 'less',
      title_key: conflictKeyOf(w.title_key, 'conflict.none.title'),
      desc_key: conflictKeyOf(w.desc_key, 'conflict.none.desc'),
      stats: { dropped: arr(s.dropped).map(String), extra_cost: num(s.extra_cost), taxi_legs: num(s.taxi_legs), relaxations: arr(s.relaxations).map(String) },
      plan: normalizePlan(w.plan),
      itinerary_id: w.itinerary_id == null ? undefined : Number(w.itinerary_id)
    }
  })
  return { options, reason_key: reasonKeyOf(c.reason_key) }
}

export function normalizeWarnings(raw: unknown): NonNullable<ChatMessage['warnings']> {
  return arr(raw).map(w => (isObj(w) ? { code: String(w.code ?? ''), message: String(w.message ?? ''), refs: arr(w.refs).map(String) } : { code: String(w), message: '', refs: [] as string[] }))
}

/* 服务端在 done 时把整轮 slots / ask / conflict / plan / explain 合并进一条 assistant 消息，
   这里拆回前端逐条渲染的消息；本地 id 单调递增，并记录 服务端 id → 本地 id 的映射 */
export function messagesFromWire(raw: WireMessage[], conversationId: number): ChatMessage[] {
  const out: ChatMessage[] = []
  for (const m of raw) {
    const c = isObj(m?.content_json) ? m.content_json : {}
    const base = { conversation_id: conversationId, created_at: m?.created_at ?? '', segment_id: m?.segment_id ?? null }
    const ids: number[] = []
    const push = (msg: Partial<ChatMessage>) => {
      const id = nextLocalMessageId()
      ids.push(id)
      out.push({ ...base, ...msg, id } as ChatMessage)
    }
    if (m?.role !== 'assistant') {
      const kind = c.kind === 'choice' ? 'choice' : 'text'
      // 选择回执服务端不存文本：给个通用占位，由 choiceText 渲染成「已确认」
      push({ role: m?.role === 'system' ? 'system' : 'user', kind, text: typeof c.text === 'string' ? c.text : (kind === 'choice' ? 'choice:' : '') })
    } else {
      if (isObj(c.slots)) {
        push({ role: 'assistant', kind: 'slots', slots: normalizeSlots(c.slots, asLocale(c.slots.locale)), missing: arr(c.missing).map(String) })
        if (arr(c.missing).map(String).includes('origin')) push({ role: 'assistant', kind: 'origin' })
      }
      /* 推荐卡单独存在 content_json.recommend（后端 chat.py 分开持久化），
         刷新后仍能与追问城市的 ask 卡共存 */
      if (isObj(c.recommend)) push({ role: 'assistant', kind: 'recommend', recommend: normalizeRecommend(c.recommend) })
      if (isObj(c.ask)) push({ role: 'assistant', kind: 'ask', ask: normalizeAsk(c.ask) })
      if (isObj(c.conflict)) push({ role: 'assistant', kind: 'conflict', conflict: normalizeConflict(c.conflict) })
      if (isObj(c.plan) || c.itinerary_id != null) push({ role: 'assistant', kind: 'plan', itinerary_id: Number(c.itinerary_id ?? 0), plan: normalizePlan(c.plan) })
      if (typeof c.explain_text === 'string' && c.explain_text) push({
        role: 'assistant', kind: 'explain', text: c.explain_text, warnings: normalizeWarnings(c.warnings),
        /* 历史消息无 explain_purpose 字段 → 不传 explainPurpose → 前端默认不显示标题
           （禁止把「行程说明」默认套到所有 explain，避免问答回答标题错位）。 */
        ...(c.explain_purpose === 'explain' || c.explain_purpose === 'qa' || c.explain_purpose === 'chat'
          ? { explainPurpose: c.explain_purpose as 'explain' | 'qa' | 'chat' } : {}),
      })
      if (isObj(c.error)) push({ role: 'assistant', kind: 'error', text: String(c.error.code ?? 'INTERNAL') })
      // 追问轮（ask / origin）没有解释文本：警告挂在最后一条上，刷新后不丢
      if (arr(c.warnings).length && ids.length && !out[out.length - 1].warnings) out[out.length - 1].warnings = normalizeWarnings(c.warnings)
    }
    messageIdMap.set(Number(m?.id), ids)
  }
  return out
}

const NODE_TYPES: TimelineNode['type'][] = ['plan_created', 'replan', 'lock', 'segment_marker']

/* 时间轴 / 分段引用的是服务端消息 id，经 messageIdMap 换成本地 id（取该消息拆分后的首 / 末条） */
function localIdOf(serverId: number | null | undefined, pos: 'first' | 'last'): number {
  const ids = serverId == null ? undefined : messageIdMap.get(serverId)
  if (!ids || !ids.length) return 0
  return pos === 'first' ? ids[0] : ids[ids.length - 1]
}

export function timelineFromWire(raw: unknown, conversationId: number): TimelineNode[] {
  return arr(raw).reduce<TimelineNode[]>((out, n) => {
    const w = (isObj(n) ? n : {}) as WireTimelineNode
    if (!NODE_TYPES.includes(w.type as TimelineNode['type'])) return out
    const messageId = localIdOf(w.message_id, w.type === 'segment_marker' ? 'last' : 'first')
    if (!messageId) return out
    out.push({
      id: w.id ?? `${w.type}_${w.message_id}`,
      conversation_id: conversationId,
      type: w.type as TimelineNode['type'],
      message_id: messageId,
      itinerary_id: w.itinerary_id ?? null,
      label: w.label ?? '',
      created_at: w.at ?? ''
    })
    return out
  }, [])
}

export function segmentFromWire(w: WireSegment): Segment {
  return {
    id: Number(w?.id),
    conversation_id: Number(w?.conversation_id),
    marker: w?.marker ?? '',
    start_message_id: localIdOf(w?.start_message_id, 'first'),
    end_message_id: localIdOf(w?.end_message_id, 'last'),
    collapsed: !!w?.collapsed
  }
}

/* ---- 局部重排 ---- */

const LOCK_CHANGES: ReplanChange['type'][] = ['lock', 'unlock', 'lock_day', 'unlock_day']

/* ReplanResult 是扁平结构且 diff 不带 note：合并回已有行程，note 按 change 类型用语言包渲染 */
export function replanFromWire(r: WireReplanResult | null | undefined, base: Itinerary, change: ReplanChange): { itinerary: Itinerary; diff: ReplanDiff } {
  const plan = r?.plan && typeof r.plan === 'object' ? normalizePlan(r.plan) : base.plan_json
  const validator_report = r?.validator_report ? normalizeReport(r.validator_report) : base.validator_report
  // 状态变更（lock / unlock / 锁天）不改日程与校验报告，行程状态沿用原值
  const status = LOCK_CHANGES.includes(change.type) ? base.status : statusOfReport(validator_report)
  const itinerary: Itinerary = {
    ...base,
    plan_json: plan,
    version: Number(r?.version ?? base.version + 1),
    solver_stats: r?.solver_stats ? normalizeStats(r.solver_stats) : base.solver_stats,
    validator_report,
    status,
    facts_snapshot: [...new Set(plan.days.flatMap(day => day.stops.flatMap(s => s.citations.map(c => c.fact_id))))].filter(n => n > 0)
  }
  const total = Number(r?.diff?.total_stops ?? plan.days.reduce((s, d) => s + d.stops.length, 0))
  const changed = Number(r?.diff?.changed_stops ?? 0)
  /* 说明文案（与 mock 引擎的 replanNote 同款）：点位名取变更前计划里的中文名，
     天序取 change 指定的，没指定就用点位原所在天 */
  const hit = plan.days.flatMap(d => d.stops.map(s => ({ day: d.day_index, s }))).find(x => x.s.poi_id === change.poi_id)
  const params = { name: hit?.s.name_zh || `#${change.poi_id}`, n: change.day_index ?? hit?.day ?? 1 }
  const note = (locale: Locale) => message(locale, `itinerary.replanNotes.${change.type}`, params)
  const diff: ReplanDiff = {
    changed_stops: changed,
    unchanged_stops: Number(r?.diff?.unchanged_stops ?? Math.max(0, total - changed)),
    total_stops: total,
    changed_ratio: Number(r?.diff?.changed_ratio ?? 0),
    unaffected_field_stability: Number(r?.diff?.unaffected_field_stability ?? 1),
    // th-TH 的内容层回退 en（设计文档 §10.1）
    note: { 'zh-CN': note('zh-CN'), 'vi-VN': note('vi-VN'), en: note('en'), 'th-TH': note('en') }
  }
  return { itinerary, diff }
}

/* ---- POI / 事实 / 反馈 / 导入 / 评测 ---- */

export function poiFromWire(p: WirePoi): Poi {
  const intensity = Math.min(3, Math.max(1, Math.trunc(Number(p.walk_intensity) || 2)))
  return {
    id: Number(p.id), amap_id: p.amap_id ?? null,
    name_zh: p.name_zh ?? '', name_vi: p.name_vi ?? '', name_en: p.name_en ?? '',
    // 后端 POI 没有泰语名：留空，由各渲染点的 th→en 回退处理
    name_th: '',
    category: (CATEGORIES as string[]).includes(p.category as string) ? p.category as PoiCategory : 'scenic',
    lat: Number(p.lat), lng: Number(p.lng), address_zh: p.address_zh ?? '',
    stay_minutes: Number(p.stay_minutes) || 60, walk_intensity: intensity as Poi['walk_intensity'],
    lang_service: !!p.lang_service,
    status: p.status === 'review' || p.status === 'offline' ? p.status : 'active',
    // grade / note 是演示用的点位级标注，后端不下发；统一按 reference，可否排程由服务端判定
    grade: 'reference', note: null
  }
}

export function factFromWire(f: WireFact): FactRecord {
  const grade = (['hard', 'reference', 'blocked'] as ConstraintGrade[]).includes(f.constraint_grade as ConstraintGrade) ? f.constraint_grade as ConstraintGrade : 'reference'
  const status = ['active', 'review', 'expired', 'conflict', 'offline'].includes(f.status ?? '') ? f.status as FactRecord['status'] : 'active'
  const translations: FactRecord['translations'] = {}
  for (const [loc, t] of Object.entries(isObj(f.translations) ? f.translations : {})) {
    if (!LOCALES.includes(loc as Locale) || !isObj(t)) continue
    translations[loc as Locale] = { quote: String(t.quote ?? ''), answer: String(t.answer ?? ''), status: t.status === 'reviewed' || t.status === 'missing' ? t.status : 'machine' }
  }
  return {
    id: Number(f.id), fact_key: f.fact_key ?? '',
    category: ['ticket', 'hours', 'taboo', 'transfer', 'market'].includes(f.category ?? '') ? f.category as FactRecord['category'] : 'market',
    poi_id: f.poi_id ?? null, question: f.question ?? '',
    answer_value: isObj(f.answer_value) ? f.answer_value : {}, answer_text: f.answer_text ?? '',
    source_id: null, source_quote: f.source_quote ?? '', locator: f.locator ?? '',
    source: isObj(f.source) && f.source.title != null
      ? { title: String(f.source.title), publisher: f.source.publisher == null ? null : String(f.source.publisher), url: f.source.url == null ? null : String(f.source.url), source_type: f.source.source_type == null ? undefined : String(f.source.source_type) }
      : null,
    fetched_at: f.fetched_at ?? '', valid_until: f.valid_until ?? null, review_due_at: f.review_due_at ?? null,
    status, conflict_group: f.conflict_group ?? null,
    verified_level: f.verified_level === 'B' || f.verified_level === 'C' ? f.verified_level : 'A',
    constraint_grade: grade, translations
  }
}

/* OpenAPI 的 user_value 是 object：前端发送时包成 {value}，这里还原成字符串 */
export function feedbackValue(v: unknown): string {
  if (v == null) return ''
  if (typeof v === 'string') return v
  try { return JSON.stringify(v) } catch { return String(v) }
}

const FEEDBACK_KINDS: readonly string[] = ['wrong', 'expired', 'missing', 'onsite_answer']
const FEEDBACK_STATUS: readonly string[] = ['pending', 'accepted', 'rejected', 'duplicate', 'held']

export function feedbackFromWire(f: WireFeedback): Feedback {
  const value = isObj(f.user_value) && typeof f.user_value.value === 'string' ? f.user_value.value : feedbackValue(f.user_value)
  return {
    id: Number(f.id), fact_id: f.fact_id ?? null, itinerary_id: f.itinerary_id ?? null, user_id: f.user_id ?? null,
    kind: FEEDBACK_KINDS.includes(f.kind ?? '') ? f.kind as Feedback['kind'] : 'wrong',
    user_value: value, note: f.note ?? '',
    status: FEEDBACK_STATUS.includes(f.status ?? '') ? f.status as Feedback['status'] : 'pending',
    created_at: f.created_at ?? '', reviewed_by: f.reviewed_by ?? null, reviewed_at: f.reviewed_at ?? null
  }
}

export function importBatchFromWire(b: WireImportBatch, filename?: string): ImportBatch {
  const okCount = Number(b.ok_count ?? 0)
  const errors = arr(b.errors).map(e => (isObj(e) ? { row: Number(e.row ?? 0), field: String(e.field ?? ''), message: String(e.message ?? '') } : { row: 0, field: '', message: String(e) }))
  const rowsWithError = new Set(errors.map(e => e.row)).size
  return {
    id: Number(b.id ?? b.batch_id ?? 0),
    filename: filename ?? b.filename ?? '',
    kind: 'csv',
    row_count: Number(b.row_count ?? (b.ok === false ? okCount + rowsWithError : okCount)),
    ok_count: okCount, error_count: Number(b.error_count ?? errors.length),
    errors, results: [],
    created_at: b.created_at ?? new Date().toISOString()
  }
}

export function evalRunFromWire(r: WireEvalRun): EvalRun {
  const m = isObj(r.metrics) ? r.metrics : {}
  const num = (v: unknown) => (v == null || !Number.isFinite(Number(v)) ? 0 : Number(v))
  return {
    id: Number(r.id), tier: r.tier === 'rag' || r.tier === 'validated' ? r.tier : 'bare',
    dataset_version: r.dataset_version ?? 'v1',
    started_at: r.started_at ?? '', finished_at: r.finished_at ?? null,
    progress: r.status === 'finished' ? 1 : 0,
    metrics: m.fabrication_rate != null || m.citation_hit_rate != null || m.citation_accuracy != null
      ? { fabrication_rate: num(m.fabrication_rate), citation_accuracy: num(m.citation_accuracy ?? m.citation_hit_rate), constraint_violation: num(m.constraint_violation ?? m.hard_constraint_violation_rate), p95_ms: num(m.p95_ms ?? m.p95_latency_ms) }
      : null,
    items: []
  }
}
