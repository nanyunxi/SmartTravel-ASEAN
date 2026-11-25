import type { ApiError, ChatMessage, ConflictOption, Conversation, EvalRun, FactRecord, Feedback, ImportBatch, Itinerary, Locale, ReplanDiff, Slots, SseEvent, User } from './types'
import { db, EVAL_CASES, getGuestCtx, nextId, persist, resetDb, setGuestCtx } from './mock/db'
import { ORIGIN_CANDIDATES, SEED_POIS } from './mock/seed'
import { agentStream, defaultSlots, detectLocale, type StreamInput } from './mock/stream'
import { ensureSampleItinerary, explainText, poiById, replanItinerary, todayISO } from './mock/engine'

const SESSION_KEY = 'zhiyou.v1.session'
const DEVICE_KEY = 'zhiyou.v1.device'

export function err(code: string, message: string, details?: Record<string, unknown>): ApiError {
  return { code, message, details }
}

/* ============ 会话与游客 ============ */
interface Session { access_token: string; user: User }

export function getSession(): Session | null {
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

export const api = {
  /* ---- auth ---- */
  register(email: string, password: string, locale: Locale, displayName: string): Session {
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
  login(email: string, password: string): Session {
    const u = db().users.find(x => x.email.toLowerCase() === email.toLowerCase() && x.password === password)
    if (!u) throw err('AUTH_INVALID', '邮箱或密码不正确')
    const session = { access_token: mockToken(String(u.id), u.role), user: { id: u.id, email: u.email, role: u.role, display_name: u.display_name, locale: u.locale, memory_enabled: u.memory_enabled } }
    setSession(session)
    return session
  },
  logout() { setSession(null) },
  patchMe(patch: Partial<Pick<User, 'locale' | 'display_name' | 'memory_enabled'>>) {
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
  guestSession(): { guest_token: string; device_id: string } {
    const id = deviceId()
    return { guest_token: 'guest.' + mockToken('guest:' + id, 'guest'), device_id: id }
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

  /* ---- conversations ---- */
  listConversations(): Conversation[] {
    const s = getSession()
    if (!s) return []
    return db().conversations.filter(c => c.user_id === s.user.id).sort((a, b) => b.last_active_at.localeCompare(a.last_active_at))
  },
  createConversation(locale: Locale): Conversation {
    const s = getSession()
    const conv: Conversation = {
      id: nextId('conversation'),
      user_id: s?.user.id ?? null,
      guest_id: s ? null : deviceId(),
      title: '新对话',
      status: 'active',
      last_active_at: new Date().toISOString(),
      slots: defaultSlots(locale),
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

  /* ---- chat SSE ---- */
  async *sendMessage(convId: number, input: StreamInput): AsyncGenerator<SseEvent> {
    const conv = this.getConversation(convId)
    if (!conv) throw err('VALIDATION_ERROR', '会话不存在')
    const s = getSession()
    const anon = !s
    if (anon) {
      const quotaKey = `${deviceId()}:${todayISO()}`
      const used = db().anonQuota[quotaKey] ?? 0
      if (input.text && used >= 2) throw err('ANON_QUOTA_EXCEEDED', '今日免费试用次数已用完，登录后可继续')
    }
    const userMsg: ChatMessage = {
      id: nextId('message'), conversation_id: convId, role: 'user',
      kind: input.text ? 'text' : 'choice',
      text: input.text ?? (input.choice ? `choice:${input.choice.slot}` : input.conflictChoice ? `conflict:${input.conflictChoice.key}` : ''),
      created_at: new Date().toISOString(), segment_id: null
    }
    this.saveMessage(userMsg)
    conv.last_active_at = new Date().toISOString()
    if (input.text && conv.title === '新对话') conv.title = input.text.slice(0, 30)
    this.saveConversation(conv)
    let counted = false
    for await (const ev of agentStream(conv, input, { anon })) {
      if (ev.event === 'plan' && anon && !counted) {
        const quotaKey = `${deviceId()}:${todayISO()}`
        db().anonQuota[quotaKey] = (db().anonQuota[quotaKey] ?? 0) + 1
        persist()
        counted = true
      }
      yield ev
    }
    this.saveConversation(conv)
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
  replan(id: number, change: { type: 'add_poi' | 'remove_poi' | 'lock' | 'unlock'; poi_id: number; day_index?: number }): { itinerary: Itinerary; diff: ReplanDiff } {
    const it = this.getItinerary(id)
    const r = replanItinerary(it, change)
    if ('error' in r) throw err('SOLVER_INFEASIBLE', r.error)
    return r
  },
  sampleItinerary(): Itinerary { return ensureSampleItinerary() },
  exportText(it: Itinerary, locale: Locale): string {
    const lines: string[] = []
    lines.push(`# ${it.title} (v${it.version})`)
    lines.push(explainText(it.plan_json, it.request_json, it.status, locale))
    for (const day of it.plan_json.days) {
      lines.push('', `## Day ${day.day_index} · ${day.date} (${day.start_time}–${day.end_time})`)
      for (const s of day.stops) {
        const name = locale === 'zh-CN' ? s.name_zh : locale === 'vi-VN' ? s.name_vi : s.name_en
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
  patchFact(id: number, patch: Partial<FactRecord>) {
    const f = db().facts.find(x => x.id === id)
    if (!f) throw err('VALIDATION_ERROR', '事实不存在')
    Object.assign(f, patch)
    persist()
    return f
  },
  reviewFact(id: number) {
    const f = db().facts.find(x => x.id === id)
    if (!f) throw err('VALIDATION_ERROR', '事实不存在')
    const d = new Date()
    d.setDate(d.getDate() + 180)
    f.review_due_at = d.toISOString().slice(0, 10)
    f.fetched_at = todayISO()
    if (f.status === 'review' || f.status === 'expired') f.status = 'active'
    persist()
    return f
  },
  offlineFact(id: number) {
    const f = db().facts.find(x => x.id === id)
    if (!f) throw err('VALIDATION_ERROR', '事实不存在')
    f.status = 'offline'
    persist()
    return f
  },
  submitFeedback(input: { fact_id: number | null; itinerary_id: number | null; kind: Feedback['kind']; user_value: string; note: string }): Feedback {
    const s = getSession()
    const fb: Feedback = {
      id: nextId('feedback'),
      fact_id: input.fact_id, itinerary_id: input.itinerary_id,
      user_id: s?.user.id ?? null,
      kind: input.kind, user_value: input.user_value, note: input.note,
      status: 'pending', created_at: new Date().toISOString()
    }
    db().feedback.push(fb)
    persist()
    return fb
  },

  /* ---- admin ---- */
  listFeedback(status?: string) {
    return db().feedback.filter(f => !status || f.status === status).sort((a, b) => a.created_at.localeCompare(b.created_at))
  },
  reviewFeedback(id: number, accept: boolean) {
    const fb = db().feedback.find(f => f.id === id)
    if (!fb) throw err('VALIDATION_ERROR', '反馈不存在')
    fb.status = accept ? 'accepted' : 'rejected'
    fb.reviewed_by = getSession()?.user.id ?? null
    if (accept && fb.fact_id) {
      const f = db().facts.find(x => x.id === fb.fact_id)
      if (f) {
        f.answer_text = f.answer_text + `（用户回填：${fb.user_value}，待二次核实）`
        f.fetched_at = todayISO()
        // 防污染：user 来源最高 reference
        if (f.constraint_grade === 'hard') f.constraint_grade = 'reference'
      }
    }
    persist()
    return fb
  },
  listImports(): ImportBatch[] {
    return [...db().imports].sort((a, b) => b.id - a.id)
  },
  importCsv(filename: string, text: string): ImportBatch {
    const rows = parseCsv(text)
    const errors: ImportBatch['errors'] = []
    let ok = 0
    const header = rows[0] ?? []
    const required = ['fact_key', 'category', 'question', 'answer_text', 'source_quote', 'fetched_at', 'verified_level', 'constraint_grade']
    const missingCols = required.filter(c => !header.includes(c))
    if (missingCols.length) {
      const batch: ImportBatch = { id: nextId('import'), filename, kind: 'csv', row_count: rows.length - 1, ok_count: 0, error_count: 1, errors: [{ row: 1, field: missingCols.join(','), message: '缺少必需列，整批拒绝' }], created_at: new Date().toISOString() }
      db().imports.push(batch)
      persist()
      return batch
    }
    const idx = (r: string[], c: string) => r[header.indexOf(c)] ?? ''
    for (let i = 1; i < rows.length; i++) {
      const r = rows[i]
      if (r.every(c => !c.trim())) continue
      const rowNo = i + 1
      const get = (c: string) => idx(r, c).trim()
      const fail = (field: string, message: string) => errors.push({ row: rowNo, field, message })
      let bad = false
      for (const c of ['fact_key', 'category', 'question', 'answer_text', 'fetched_at']) {
        if (!get(c)) { fail(c, '必填字段为空'); bad = true }
      }
      if (!['ticket', 'hours', 'taboo', 'transfer', 'market'].includes(get('category'))) { fail('category', '不属于五类之一'); bad = true }
      if (get('source_quote').length < 15) { fail('source_quote', '原文片段少于 15 字'); bad = true }
      if (get('verified_level') !== 'A') { fail('verified_level', `证据级别 ${get('verified_level') || '空'} 不得入库（仅 A 级）`); bad = true }
      const grade = get('constraint_grade')
      if (!['hard', 'reference', 'blocked'].includes(grade)) { fail('constraint_grade', '必须为 hard/reference/blocked'); bad = true }
      if (grade === 'hard') {
        const srcType = get('source_type')
        const isFreeOpen = /免费|全天|全日/.test(get('answer_text'))
        if (srcType !== 'official' && !isFreeOpen) { fail('constraint_grade', 'hard 要求运营方官网来源（街区免费全天开放例外）'); bad = true }
      }
      if (get('review_due_at') && get('fetched_at') && get('review_due_at') <= get('fetched_at')) { fail('review_due_at', '复审日期须晚于抓取日期'); bad = true }
      const dup = db().facts.find(f => f.fact_key === get('fact_key'))
      if (dup) { fail('fact_key', '同键已存在，跳过（冲突请走并列口径）'); bad = true }
      if (bad) continue
      const poi = db().pois.find(p => p.name_zh === get('poi_name')) ?? null
      const srcId = nextId('fact')
      db().sources.push({ id: srcId, title: get('source_title') || filename, publisher: get('publisher') || '—', url: get('source_url'), source_type: (get('source_type') as 'official') || 'media', fetched_at: get('fetched_at'), published_at: get('published_at') || null })
      db().facts.push({
        id: nextId('fact'), fact_key: get('fact_key'), category: get('category') as FactRecord['category'],
        poi_id: poi?.id ?? null, question: get('question'), answer_value: {}, answer_text: get('answer_text'),
        source_id: srcId, source_quote: get('source_quote'), locator: get('locator'),
        fetched_at: get('fetched_at'), valid_until: get('valid_until') || null, review_due_at: get('review_due_at') || null,
        status: 'active', conflict_group: get('conflict_group') || null,
        verified_level: 'A', constraint_grade: grade as FactRecord['constraint_grade'], translations: {}
      })
      ok++
    }
    const batch: ImportBatch = { id: nextId('import'), filename, kind: 'csv', row_count: rows.length - 1, ok_count: ok, error_count: errors.length, errors, created_at: new Date().toISOString() }
    db().imports.push(batch)
    persist()
    return batch
  },

  /* ---- eval ---- */
  async runEval(tier: EvalRun['tier'], onProgress: (p: number) => void): Promise<EvalRun> {
    const run: EvalRun = {
      id: nextId('eval'), tier, dataset_version: 'v1',
      started_at: new Date().toISOString(), finished_at: null,
      progress: 0, metrics: null, items: []
    }
    db().evalRuns.push(run)
    const cases = EVAL_CASES
    for (let i = 0; i < cases.length; i++) {
      const c = cases[i]
      const seed = (c.case_no * 7 + tier.length * 13) % 10
      let verdict: 'correct' | 'wrong' | 'unsupported'
      let output: string
      if (tier === 'validated') {
        verdict = 'correct'
        output = c.expected
      } else if (tier === 'rag') {
        if (c.kind === 'no_evidence') { verdict = seed < 5 ? 'unsupported' : 'correct'; output = verdict === 'correct' ? c.expected : '（模拟）末班 18:00' }
        else { verdict = seed < 8 ? 'correct' : 'wrong'; output = verdict === 'correct' ? c.expected : '（模拟）约 50 元' }
      } else {
        if (c.kind === 'no_evidence') { verdict = seed < 7 ? 'unsupported' : 'correct'; output = verdict === 'correct' ? c.expected : '（模拟）17:30 末班' }
        else { verdict = seed < 4 ? 'correct' : 'wrong'; output = verdict === 'correct' ? c.expected : '（模拟）门票 80 元，开放至 22:00' }
      }
      run.items.push({ case_no: c.case_no, verdict, output })
      run.progress = Math.round(((i + 1) / cases.length) * 100)
      onProgress(run.progress)
      await new Promise(r => setTimeout(r, 45))
    }
    const total = run.items.length
    const bad = run.items.filter(x => x.verdict !== 'correct').length
    run.metrics = {
      fabrication_rate: Math.round((bad / total) * 1000) / 10,
      citation_accuracy: tier === 'validated' ? 100 : tier === 'rag' ? 82 : 0,
      constraint_violation: tier === 'validated' ? 0 : tier === 'rag' ? 6 : 14,
      p95_ms: tier === 'validated' ? 6800 : tier === 'rag' ? 4200 : 2100
    }
    run.finished_at = new Date().toISOString()
    persist()
    return run
  },
  listEvalRuns(): EvalRun[] {
    return [...db().evalRuns].sort((a, b) => b.id - a.id)
  }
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
export type { ConflictOption, Slots }