import type { ApiError, ChatMessage, Conversation, DayOrigin, EvalRun, FactRecord, Feedback, ImportBatch, ImportRowResult, Itinerary, Locale, ReplanChange, ReplanDiff, SseEventWithId, StreamState, TimelineNode, User } from './types'
import { db, EVAL_CASES, getGuestCtx, nextId, persist, resetDb, setGuestCtx } from './mock/db'
import { ORIGIN_CANDIDATES, SEED_POIS } from './mock/seed'
import { agentStream, defaultSlots, detectLocale } from './mock/stream'
import { injectPreferences } from './mock/preferences'
import type { StreamInput } from './types'
import { clearUnplanned, deleteStopLocal, ensureSampleItinerary, explainText, moveStopLocal, poiById, removeStopToUnplanned, replanItinerary, setDayOrigin, todayISO } from './mock/engine'
import { http as httpApi, loadSession } from './http'

/* M1 联调开关：VITE_USE_MOCK=false 时 auth/meta 走真实 HTTP，其余模块仍走 mock。
   默认 mock，保证无后端时演示可用。 */
export const USE_HTTP = (import.meta.env.VITE_USE_MOCK ?? 'true') === 'false'
const GUEST_KEY = 'zhiyou.v1.guest'

const SESSION_KEY = 'zhiyou.v1.session'
const DEVICE_KEY = 'zhiyou.v1.device'

/* 错误体固定信封（设计文档 §7.2） */
export function err(code: string, message: string, details?: Record<string, unknown>): ApiError {
  return { error: { code, message, request_id: 'req-' + Math.random().toString(36).slice(2, 10), details } }
}
export function errCode(e: unknown): string | undefined {
  const env = e as ApiError
  if (env?.error?.code) return env.error.code
  return (e as { code?: string })?.code
}

/* ============ 会话与游客 ============ */
export interface Session { access_token: string; refresh_token?: string; user: User }

export function getSession(): Session | null {
  if (USE_HTTP) return loadSession()
  try {
    const raw = localStorage.getItem(SESSION_KEY)
    return raw ? (JSON.parse(raw) as Session) : null
  } catch { return null }
}
function setSession(s: Session | null) {
  if (s) localStorage.setItem(SESSION_KEY, JSON.stringify(s))
  else localStorage.removeItem(SESSION_KEY)
}
function mockToken(sub: string, role: string): string {
  return 'mock.' + btoa(unescape(encodeURIComponent(JSON.stringify({ sub, role, exp: Date.now() + 7200_000 }))))
}

export function deviceId(): string {
  let id = localStorage.getItem(DEVICE_KEY)
  if (!id) {
    id = 'dev-' + Math.random().toString(36).slice(2, 10)
    localStorage.setItem(DEVICE_KEY, id)
  }
  return id
}

/* CSV 固定 17 列表头（设计文档 §12.1，缺列整批拒绝） */
export const CSV_HEADER = ['fact_key', 'category', 'poi_amap_id', 'question', 'answer_value', 'answer_text', 'source_title', 'publisher', 'source_url', 'source_quote', 'locator', 'fetched_at', 'valid_until', 'review_due_at', 'verified_level', 'constraint_grade', 'conflict_group']

export const api = {
  /* ---- auth ---- */
  async register(email: string, password: string, locale: Locale, displayName: string): Promise<Session> {
    if (USE_HTTP) return httpApi.register(email, password, locale, displayName)
    const d = db()
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) throw err('VALIDATION_ERROR', '邮箱格式不正确')
    if (password.length < 6) throw err('VALIDATION_ERROR', '密码至少 6 位')
    if (d.users.some(u => u.email.toLowerCase() === email.toLowerCase())) throw err('VALIDATION_ERROR', '该邮箱已注册')
    const user: User & { password: string } = { id: nextId('user'), email, password, role: 'user', display_name: displayName || email.split('@')[0], locale, memory_enabled: true }
    d.users.push(user)
    persist()
    const session = { access_token: mockToken(String(user.id), user.role), user: { ...user, password: undefined } as unknown as User }
    setSession(session)
    return session
  },
  async login(email: string, password: string): Promise<Session> {
    if (USE_HTTP) return httpApi.login(email, password)
    const u = db().users.find(x => x.email.toLowerCase() === email.toLowerCase() && x.password === password)
    if (!u) throw err('AUTH_INVALID', '邮箱或密码不正确')
    const session = { access_token: mockToken(String(u.id), u.role), user: { id: u.id, email: u.email, role: u.role, display_name: u.display_name, locale: u.locale, memory_enabled: u.memory_enabled } }
    setSession(session)
    return session
  },
  logout() {
    if (USE_HTTP) { httpApi.logout(); return }
    setSession(null)
  },
  async patchMe(patch: Partial<Pick<User, 'locale' | 'display_name' | 'memory_enabled'>>): Promise<User> {
    if (USE_HTTP) return httpApi.patchMe(patch)
    const s = getSession()
    if (!s) throw err('AUTH_INVALID', '未登录')
    const u = db().users.find(x => x.id === s.user.id)
    if (!u) throw err('AUTH_INVALID', '未登录')
    Object.assign(u, patch)
    Object.assign(s.user, patch)
    setSession(s)
    persist()
    return s.user
  },
  /* 匿名链路第一步：先取游客令牌（设计文档 §5.5） */
  async guestSession(): Promise<{ guest_token: string; device_id: string }> {
    if (USE_HTTP) {
      const r = await httpApi.guestSession()
      localStorage.setItem(GUEST_KEY, r.guest_token)
      return r
    }
    const id = deviceId()
    const token = 'guest.' + mockToken('guest:' + id, 'guest')
    db().guestTokens[id] = token
    persist()
    return { guest_token: token, device_id: id }
  },
  hasGuestToken(): boolean {
    if (USE_HTTP) return !!localStorage.getItem(GUEST_KEY)
    return !!db().guestTokens[deviceId()]
  },

  /* ---- meta ---- */
  config() {
    return {
      locales: ['zh-CN', 'en', 'vi-VN', 'th-TH'],
      rhythm: { relaxed: { poi_cap: 5, walk_cap: 120 }, intensive: { poi_cap: 8, walk_cap: 240 } },
      anon: { device_daily: 2, ip_daily: 5 },
      demo: true
    }
  },
  demoFlags() { return { ...db().demoFlags } },
  setDemoFlag(key: 'mapQuotaExhausted' | 'llmTimeout', value: boolean) {
    db().demoFlags[key] = value
    persist()
  },
  resetDemo() {
    resetDb()
    setSession(null)
  },

  /* ---- 记忆（§5.6：关闭后不再写入，已有行 7 天到期清理） ---- */
  memoryPrefs(): { rhythm?: 'relaxed' | 'intensive'; diet?: string[] } | null {
    const s = getSession()
    if (!s || !s.user.memory_enabled) return null
    const p = db().prefs[String(s.user.id)]
    if (!p) return null
    if (Date.now() - p.at > 7 * 86400_000) {
      delete db().prefs[String(s.user.id)]
      persist()
      return null
    }
    return { rhythm: p.rhythm, diet: p.diet }
  },

  /* ---- conversations ---- */
  listConversations(): Conversation[] {
    const s = getSession()
    if (!s) return []
    return db().conversations.filter(c => c.user_id === s.user.id).sort((a, b) => b.last_active_at.localeCompare(a.last_active_at))
  },
  createConversation(locale: Locale): Conversation {
    const s = getSession()
    /* 「我的」里保存的偏好在此注入槽位：新会话首轮即生效（关闭长期记忆则不注入） */
    const slots = injectPreferences(defaultSlots(locale))
    const conv: Conversation = {
      id: nextId('conversation'),
      user_id: s?.user.id ?? null,
      guest_id: s ? null : deviceId(),
      title: '新对话',
      status: 'active',
      last_active_at: new Date().toISOString(),
      slots,
      ask_round: 0
    }
    if (s) { db().conversations.push(conv); persist() }
    else setGuestCtx(conv.guest_id!, conv)
    return conv
  },
  getConversation(id: number): Conversation | null {
    const inDb = db().conversations.find(c => c.id === id)
    if (inDb) return inDb
    const g = getGuestCtx(deviceId())
    return g && g.id === id ? g : null
  },
  saveConversation(conv: Conversation) {
    if (conv.user_id) {
      const d = db()
      const i = d.conversations.findIndex(c => c.id === conv.id)
      if (i >= 0) d.conversations[i] = conv
      else d.conversations.push(conv)
      persist()
    } else if (conv.guest_id) {
      setGuestCtx(conv.guest_id, conv)
    }
  },
  getMessages(convId: number): ChatMessage[] {
    return db().messages.filter(m => m.conversation_id === convId).sort((a, b) => a.id - b.id)
  },
  saveMessage(msg: ChatMessage) {
    const d = db()
    const i = d.messages.findIndex(m => m.id === msg.id)
    if (i >= 0) d.messages[i] = msg
    else d.messages.push(msg)
    persist()
  },
  newMessageId() { return nextId('message') },
  removeMessage(id: number) {
    const d = db()
    const i = d.messages.findIndex(m => m.id === id)
    if (i >= 0) d.messages.splice(i, 1)
    persist()
  },
  addTimelineNode(convId: number, type: TimelineNode['type'], messageId: number, label: string): TimelineNode {
    const node: TimelineNode = { id: nextId('timeline'), conversation_id: convId, type, message_id: messageId, label, created_at: new Date().toISOString() }
    db().timeline.push(node)
    persist()
    return node
  },
  lastMessageId(convId: number): number {
    const msgs = this.getMessages(convId)
    return msgs.length ? msgs[msgs.length - 1].id : 0
  },

  /* ---- chat SSE（事件带 id；Last-Event-ID 重连，补发 ≤30s） ---- */
  getStreamState(convId: number): StreamState | null {
    return db().streamState[String(convId)] ?? null
  },
  ackEvent(convId: number, id: number) {
    const st = db().streamState[String(convId)]
    if (st) { st.lastAck = Math.max(st.lastAck, id); persist() }
  },
  async *sendMessage(convId: number, input: StreamInput, clientMessageId?: number): AsyncGenerator<SseEventWithId> {
    const conv = this.getConversation(convId)
    if (!conv) throw err('VALIDATION_ERROR', '会话不存在')
    const s = getSession()
    const anon = !s
    if (anon) {
      if (!this.hasGuestToken()) throw err('GUEST_INVALID', '游客令牌缺失或失效')
      const quotaKey = `${deviceId()}:${todayISO()}`
      const used = db().anonQuota[quotaKey] ?? 0
      if (input.text && used >= 2) throw err('ANON_QUOTA_EXCEEDED', '今日免费试用次数已用完，登录后可继续')
    }
    const userMsg: ChatMessage = {
      id: clientMessageId ?? nextId('message'), conversation_id: convId, role: 'user',
      kind: input.text ? 'text' : 'choice',
      text: input.text ?? (input.choice ? `choice:${input.choice.slot}` : input.conflictChoice ? `conflict:${input.conflictChoice.key}` : ''),
      created_at: new Date().toISOString(), segment_id: null
    }
    this.saveMessage(userMsg)
    conv.last_active_at = new Date().toISOString()
    if (input.text && conv.title === '新对话') conv.title = input.text.slice(0, 30)
    this.saveConversation(conv)

    const key = String(convId)
    const prev = db().streamState[key]
    const st: StreamState = {
      status: 'streaming', input, produced: 0, lastAck: 0,
      startedAt: Date.now(), seq: prev?.seq ?? 0,
      turnKey: `${convId}:${Date.now()}`,
      slotsSnapshot: JSON.parse(JSON.stringify(conv.slots)),
      askRound: conv.ask_round
    }
    db().streamState[key] = st
    db().streamLogs[key] = []
    persist()

    let counted = false
    for await (const ev of agentStream(conv, input, { anon, turnKey: st.turnKey })) {
      st.seq += 1
      st.produced += 1
      db().streamLogs[key].push({ id: st.seq, at: Date.now(), ev })
      if (ev.event === 'plan' && anon && !counted) {
        const quotaKey = `${deviceId()}:${todayISO()}`
        db().anonQuota[quotaKey] = (db().anonQuota[quotaKey] ?? 0) + 1
        counted = true
      }
      persist()
      yield { ...ev, id: st.seq }
    }
    st.status = 'done'
    this.saveConversation(conv)
    if (s && s.user.memory_enabled) {
      db().prefs[String(s.user.id)] = { rhythm: conv.slots.rhythm, diet: [...conv.slots.diet], at: Date.now() }
    }
    persist()
  },
  /* 断流恢复：先按 Last-Event-ID 补发 30s 内事件，再续跑未完成的部分（按 turnKey 复用行程） */
  async *resumeStream(convId: number, lastEventId: number): AsyncGenerator<SseEventWithId> {
    const key = String(convId)
    const st = db().streamState[key]
    if (!st) return
    const log = db().streamLogs[key] ?? []
    const cutoff = Date.now() - 30_000
    for (const entry of log) {
      if (entry.id > lastEventId && entry.at >= cutoff) yield { ...entry.ev, id: entry.id }
    }
    if (st.status !== 'streaming') return
    const conv = this.getConversation(convId)
    if (!conv) { st.status = 'done'; persist(); return }
    conv.slots = JSON.parse(JSON.stringify(st.slotsSnapshot))
    conv.ask_round = st.askRound
    let skipped = 0
    for await (const ev of agentStream(conv, st.input, { anon: !getSession(), turnKey: st.turnKey })) {
      skipped += 1
      if (skipped <= st.produced) continue
      st.seq += 1
      st.produced += 1
      log.push({ id: st.seq, at: Date.now(), ev })
      persist()
      yield { ...ev, id: st.seq }
    }
    st.status = 'done'
    this.saveConversation(conv)
    persist()
  },
  anonQuotaUsed(): number {
    return db().anonQuota[`${deviceId()}:${todayISO()}`] ?? 0
  },

  /* ---- itineraries ---- */
  getItinerary(id: number): Itinerary {
    const it = db().itineraries.find(x => x.id === id)
    if (!it) throw err('VALIDATION_ERROR', '行程不存在')
    const s = getSession()
    if (it.user_id && (!s || (s.user.id !== it.user_id && s.user.role !== 'admin'))) throw err('AUTH_FORBIDDEN', '无权查看该行程')
    if (it.guest_id && it.guest_id !== deviceId() && !s) throw err('AUTH_FORBIDDEN', '无权查看该行程')
    return it
  },
  getByShareToken(token: string): Itinerary {
    if (token === 'demo-sample') return ensureSampleItinerary()
    const it = db().itineraries.find(x => x.share_token === token)
    if (!it) throw err('VALIDATION_ERROR', '分享链接不存在或已失效')
    return it
  },
  listMyItineraries(): Itinerary[] {
    const s = getSession()
    const dev = deviceId()
    return db().itineraries
      .filter(i => (s && i.user_id === s.user.id) || (!s && i.guest_id === dev) || i.share_token === 'demo-sample')
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
  },
  claim(id: number): Itinerary {
    const s = getSession()
    if (!s) throw err('AUTH_INVALID', '请先登录')
    const it = db().itineraries.find(x => x.id === id)
    if (!it) throw err('VALIDATION_ERROR', '行程不存在')
    if (it.guest_id !== deviceId() && it.user_id !== s.user.id) throw err('AUTH_FORBIDDEN', '只能认领本设备的匿名行程')
    it.user_id = s.user.id
    it.guest_id = null
    persist()
    return it
  },
  /* 重排必带 Idempotency-Key：同 key 10 分钟内返回同一结果（设计文档 §7.1）。
     C2 契约：change.type 扩展 lock_day / unlock_day / swap_poi；对锁定天的增删换返回
     LOCKED_DAY_CONFLICT（业务态），前端按 code 提示。 */
  replan(id: number, change: ReplanChange, idempotencyKey: string): { itinerary: Itinerary; diff: ReplanDiff } {
    const hit = db().idempotency[idempotencyKey]
    if (hit && Date.now() - hit.at < 600_000) {
      return { itinerary: this.getItinerary(hit.itineraryId), diff: hit.diff }
    }
    const it = this.getItinerary(id)
    const r = replanItinerary(it, change)
    if ('error' in r) throw err(r.error, r.error, { business: true })
    db().idempotency[idempotencyKey] = { at: Date.now(), itineraryId: r.itinerary.id, diff: r.diff }
    persist()
    return r
  },
  sampleItinerary(): Itinerary { return ensureSampleItinerary() },

  /* 分享页「一键复制为我的行程」：深拷贝分享快照，生成新行程归属当前用户。
     每次调用生成新副本（新 id / 新 share_token），不覆盖已有行程；未登录抛 AUTH_INVALID。 */
  cloneItineraryByToken(token: string): Itinerary {
    const s = getSession()
    if (!s) throw err('AUTH_INVALID', '请先登录')
    const src = this.getByShareToken(token)
    const clone: Itinerary = JSON.parse(JSON.stringify(src))
    clone.id = nextId('itinerary')
    clone.user_id = s.user.id
    clone.guest_id = null
    clone.conversation_id = null
    clone.share_token = Math.random().toString(36).slice(2, 10) + Math.random().toString(36).slice(2, 10)
    clone.version = 1
    clone.created_at = new Date().toISOString()
    delete clone.sample_origin_seeded
    db().itineraries.push(clone)
    persist()
    return clone
  },

  /* ---- 本地行程编辑（不跑求解器：出发地 / 排序 / 移动 / 移出 / 删除） ----
     出发地写 plan_json.days[n].origin，「移出当天」写 plan_json.unplanned；见 types.ts 注释 */
  setDayOrigin(id: number, dayIndex: number, origin: DayOrigin | null): Itinerary {
    return setDayOrigin(this.getItinerary(id), dayIndex, origin)
  },
  moveStopLocal(id: number, fromDay: number, poiId: number, toDay: number, toIndex?: number): Itinerary {
    return moveStopLocal(this.getItinerary(id), fromDay, poiId, toDay, toIndex)
  },
  removeStopLocal(id: number, dayIndex: number, poiId: number): Itinerary {
    return removeStopToUnplanned(this.getItinerary(id), dayIndex, poiId)
  },
  deleteStopLocal(id: number, dayIndex: number, poiId: number): Itinerary {
    return deleteStopLocal(this.getItinerary(id), dayIndex, poiId)
  },
  clearUnplanned(id: number, poiId: number): Itinerary {
    return clearUnplanned(this.getItinerary(id), poiId)
  },
  exportText(it: Itinerary, locale: Locale): string {
    const lines: string[] = []
    lines.push(`# ${it.title} (v${it.version})`)
    lines.push(explainText(it.plan_json, it.request_json, it.status, locale))
    for (const day of it.plan_json.days) {
      lines.push('', `## Day ${day.day_index} · ${day.date} (${day.start_time}–${day.end_time})`)
      for (const s of day.stops) {
        const name = locale === 'zh-CN' ? s.name_zh : locale === 'vi-VN' ? s.name_vi : locale === 'th-TH' ? s.name_th : s.name_en
        lines.push(`- ${s.arrive}–${s.leave} ${name} (${s.name_zh})`)
        if (s.travel) lines.push(`  ${s.travel.mode} ${s.travel.minutes} min${s.travel.estimated ? ' [estimate]' : ''} from ${s.travel.from_zh}`)
        if (s.ticket_known) lines.push(`  ticket ¥${s.ticket_cny}`)
        for (const c of s.citations) lines.push(`  [source] ${c.source_title} (${c.fetched_at}): ${c.original_text}`)
      }
    }
    lines.push('', '## 中文对照 / Chinese reference')
    for (const day of it.plan_json.days) {
      for (const s of day.stops) {
        lines.push(`第${day.day_index}天 第${s.seq}站 ${s.name_zh} · ${s.address_zh} · ${s.arrive}到达`)
        if (s.travel) lines.push(`  从「${s.travel.from_zh}」${s.travel.mode === 'walking' ? '步行' : s.travel.mode === 'transit' ? '公交' : '打车'}约${s.travel.minutes}分钟`)
      }
    }
    return lines.join('\n')
  },

  /* ---- pois & facts ---- */
  listPois(category?: string) {
    return db().pois.filter(p => !category || p.category === category)
  },
  originCandidates() {
    return ORIGIN_CANDIDATES.map(id => poiById(id)).filter(Boolean)
  },
  listFacts(filter?: { category?: string; status?: string; keyword?: string; dueSort?: boolean }): FactRecord[] {
    let list = [...db().facts]
    if (filter?.category) list = list.filter(f => f.category === filter.category)
    if (filter?.status) list = list.filter(f => f.status === filter.status)
    if (filter?.keyword) {
      const k = filter.keyword.toLowerCase()
      list = list.filter(f => f.fact_key.toLowerCase().includes(k) || f.question.toLowerCase().includes(k) || f.answer_text.toLowerCase().includes(k) || (poiById(f.poi_id ?? -1)?.name_zh ?? '').includes(filter.keyword!))
    }
    if (filter?.dueSort) list.sort((a, b) => (a.review_due_at ?? '9999').localeCompare(b.review_due_at ?? '9999'))
    return list
  },
  getFact(id: number) { return db().facts.find(f => f.id === id) ?? null },
  sourceOf(f: FactRecord) { return f.source_id ? db().sources.find(s => s.id === f.source_id) ?? null : null },
  submitFeedback(input: { fact_id: number | null; itinerary_id: number | null; kind: Feedback['kind']; user_value: string; note: string; scenic_id?: string | null; scenic_name?: string | null }): Feedback {
    const s = getSession()
    const fb: Feedback = {
      id: nextId('feedback'),
      fact_id: input.fact_id, itinerary_id: input.itinerary_id,
      user_id: s?.user.id ?? null,
      kind: input.kind, user_value: input.user_value, note: input.note,
      scenic_id: input.scenic_id ?? null, scenic_name: input.scenic_name ?? null,
      status: 'pending', created_at: new Date().toISOString()
    }
    db().feedback.push(fb)
    persist()
    return fb
  },

  /* ---- admin：反馈复核（采纳 / 驳回 / 待定，状态回写） ---- */
  listFeedback(status?: string) {
    return db().feedback.filter(f => !status || f.status === status).sort((a, b) => a.created_at.localeCompare(b.created_at))
  },
  reviewFeedback(id: number, action: 'accept' | 'reject' | 'hold') {
    const fb = db().feedback.find(f => f.id === id)
    if (!fb) throw err('VALIDATION_ERROR', '反馈不存在')
    fb.status = action === 'accept' ? 'accepted' : action === 'reject' ? 'rejected' : 'held'
    fb.reviewed_by = getSession()?.user.id ?? null
    if (action === 'accept' && fb.fact_id) {
      const f = db().facts.find(x => x.id === fb.fact_id)
      if (f) {
        f.answer_text = f.answer_text + `（用户回填：${fb.user_value}，待二次核实）`
        f.fetched_at = todayISO()
        const d = new Date()
        d.setDate(d.getDate() + 180)
        f.review_due_at = d.toISOString().slice(0, 10)
        // 防污染：user 来源最高 reference（设计文档 §12.4）
        if (f.constraint_grade === 'hard') f.constraint_grade = 'reference'
      }
    }
    persist()
    return fb
  },

  /* ---- admin：导入（CSV 17 列 / MD front-matter，§12.1–12.2） ---- */
  listImports(): ImportBatch[] {
    return [...db().imports].sort((a, b) => b.id - a.id)
  },
  parseImportFile(filename: string, text: string): { kind: 'csv' | 'md'; rows: Record<string, string>[]; headerError?: string } {
    const isMd = /\.md$/i.test(filename) || /^---\r?\n/.test(text)
    if (isMd) {
      const rows = parseMdFrontMatter(text)
      return { kind: 'md', rows }
    }
    const grid = parseCsv(text)
    const header = grid[0] ?? []
    const missing = CSV_HEADER.filter(c => !header.includes(c))
    if (missing.length) return { kind: 'csv', rows: [], headerError: `缺少必需列：${missing.join(', ')}（表头固定 17 列，整批拒绝）` }
    const rows = grid.slice(1).filter(r => r.some(c => c.trim())).map(r => {
      const o: Record<string, string> = {}
      CSV_HEADER.forEach((c, i) => { o[c] = (r[header.indexOf(c)] ?? '').trim() })
      return o
    })
    return { kind: 'csv', rows }
  },
  importFile(filename: string, text: string): ImportBatch {
    const parsed = this.parseImportFile(filename, text)
    const errors: ImportBatch['errors'] = []
    const results: ImportRowResult[] = []
    let ok = 0
    if (parsed.headerError) {
      const batch: ImportBatch = { id: nextId('import'), filename, kind: parsed.kind, row_count: 0, ok_count: 0, error_count: 1, errors: [{ row: 1, field: 'header', message: parsed.headerError }], results: [{ row: 1, ok: false, field: 'header', message: parsed.headerError }], created_at: new Date().toISOString() }
      db().imports.push(batch)
      persist()
      return batch
    }
    parsed.rows.forEach((row, i) => {
      const rowNo = i + 2
      const get = (c: string) => (row[c] ?? '').trim()
      const fail = (field: string, message: string) => {
        errors.push({ row: rowNo, field, message })
        results.push({ row: rowNo, ok: false, field, message })
      }
      let bad = false
      for (const c of ['fact_key', 'category', 'question', 'answer_text', 'source_quote', 'fetched_at']) {
        if (!get(c)) { fail(c, '必填字段为空'); bad = true }
      }
      if (get('category') && !['ticket', 'hours', 'taboo', 'transfer', 'market'].includes(get('category'))) { fail('category', '不属于五类之一'); bad = true }
      if (get('source_quote') && get('source_quote').length < 15) { fail('source_quote', '原文片段少于 15 字'); bad = true }
      if (get('verified_level') !== 'A') { fail('verified_level', `证据级别 ${get('verified_level') || '空'} 不得入库（仅 A 级）`); bad = true }
      const grade = get('constraint_grade')
      if (!['hard', 'reference', 'blocked'].includes(grade)) { fail('constraint_grade', '必须为 hard/reference/blocked'); bad = true }
      if (grade === 'hard') {
        const official = isOfficialSource(get('source_url'), get('publisher'), get('source_title'))
        const freeOpen = /免费|全天|全日/.test(get('answer_text'))
        if (!official && !freeOpen) { fail('constraint_grade', 'hard 要求运营方官网或政府公示来源（街区免费全天开放例外，评审 v3 N1）'); bad = true }
      }
      const amapId = get('poi_amap_id')
      const poi = amapId ? db().pois.find(p => p.amap_id === amapId) ?? null : null
      if (amapId && !poi) { fail('poi_amap_id', `未知点位 ID：${amapId}（须已存在）`); bad = true }
      if (get('review_due_at') && get('fetched_at') && get('review_due_at') <= get('fetched_at')) { fail('review_due_at', '复审日期须晚于抓取日期'); bad = true }
      const dup = db().facts.find(f => f.fact_key === get('fact_key'))
      if (dup) {
        const dupSrc = dup.source_id ? db().sources.find(s => s.id === dup.source_id) : null
        if ((dupSrc?.url ?? '') === get('source_url')) {
          results.push({ row: rowNo, ok: false, skipped: true, field: 'fact_key', message: '同键同源，跳过' })
          return
        }
        // 同键不同来源 → 进 conflict 组（不静默覆盖）
        const group = dup.conflict_group || dup.fact_key
        dup.conflict_group = group
        row['conflict_group'] = group
        row['__conflict'] = '1'
      }
      if (bad) return
      let answerValue: Record<string, unknown> = {}
      if (get('answer_value')) {
        try { answerValue = JSON.parse(get('answer_value')) } catch { fail('answer_value', 'JSON 解析失败'); return }
      }
      const srcId = nextId('fact')
      db().sources.push({ id: srcId, title: get('source_title') || filename, publisher: get('publisher') || '—', url: get('source_url'), source_type: isOfficialSource(get('source_url'), get('publisher'), get('source_title')) ? 'official' : 'media', fetched_at: get('fetched_at'), published_at: null })
      db().facts.push({
        id: nextId('fact'), fact_key: get('fact_key'), category: get('category') as FactRecord['category'],
        poi_id: poi?.id ?? null, question: get('question'), answer_value: answerValue, answer_text: get('answer_text'),
        source_id: srcId, source_quote: get('source_quote'), locator: get('locator'),
        fetched_at: get('fetched_at'), valid_until: get('valid_until') || null, review_due_at: get('review_due_at') || null,
        status: row['__conflict'] ? 'conflict' : 'active', conflict_group: get('conflict_group') || null,
        verified_level: 'A', constraint_grade: grade as FactRecord['constraint_grade'],
        grade_exception: grade === 'hard' && !isOfficialSource(get('source_url'), get('publisher'), get('source_title')) ? '街区免费全天开放，低风险断言例外（评审 v3 N1）' : undefined,
        translations: {}
      })
      ok++
      results.push({ row: rowNo, ok: true, message: row['__conflict'] ? '入库（同键异源，进 conflict 组）' : '入库' })
    })
    const batch: ImportBatch = { id: nextId('import'), filename, kind: parsed.kind, row_count: parsed.rows.length, ok_count: ok, error_count: errors.length, errors, results, created_at: new Date().toISOString() }
    db().imports.push(batch)
    persist()
    return batch
  },

  /* ---- admin：评测（只读：跑批结果列表 + 报告预览） ---- */
  listEvalRuns(): EvalRun[] {
    return [...db().evalRuns].sort((a, b) => b.id - a.id)
  },
  getEvalRun(id: number): EvalRun | null {
    return db().evalRuns.find(r => r.id === id) ?? null
  },
  evalCase(caseNo: number) {
    return EVAL_CASES.find(c => c.case_no === caseNo) ?? null
  }
}

/* hard 级来源判定：运营方官网或政府公示（§12.2） */
function isOfficialSource(url: string, publisher: string, title: string): boolean {
  if (/\.gov\.cn(\/|$)/.test(url)) return true
  return /官网|官方|政府|管理委员会|管理局|运营方/.test(publisher + title)
}

/* MD 导入：YAML front-matter + 正文（§12.1），字段与 CSV 一致，正文进 answer_text */
export function parseMdFrontMatter(text: string): Record<string, string>[] {
  const m = text.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$/)
  if (!m) return []
  const row: Record<string, string> = {}
  for (const line of m[1].split(/\r?\n/)) {
    const kv = line.match(/^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$/)
    if (!kv) continue
    let v = kv[2].trim()
    if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) v = v.slice(1, -1)
    row[kv[1]] = v
  }
  row['answer_text'] = m[2].trim()
  return [row]
}

/* 简单 CSV 解析（支持引号包裹与转义） */
export function parseCsv(text: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let cur = ''
  let inQ = false
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    if (inQ) {
      if (ch === '"') {
        if (text[i + 1] === '"') { cur += '"'; i++ }
        else inQ = false
      } else cur += ch
    } else if (ch === '"') inQ = true
    else if (ch === ',') { row.push(cur); cur = '' }
    else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && text[i + 1] === '\n') i++
      row.push(cur); cur = ''
      rows.push(row); row = []
    } else cur += ch
  }
  if (cur || row.length) { row.push(cur); rows.push(row) }
  return rows.filter(r => r.some(c => c.trim()))
}

export { SEED_POIS, detectLocale, defaultSlots }
export type { ConflictOption, Slots } from './types'