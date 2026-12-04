import type { ConflictOption, Conversation, Itinerary, Locale, Slots, SseEvent, StreamInput } from '../types'
import { db, persist } from './db'
import { ORIGIN_CANDIDATES } from './seed'
import { conflictOptions, defaultSlots, explainText, makeItinerary, poiById, solve, statusOf, validate } from './engine'

const sleep = (ms: number) => new Promise<void>(r => setTimeout(r, ms))

/* ============ 语种检测（Unicode 区块启发式，§10.3） ============ */
export function detectLocale(text: string): Locale {
  if (/[฀-๿]/.test(text)) return 'th-TH'
  if (/[Ạ-ỹĐđ]/.test(text)) return 'vi-VN'
  if (/[一-鿿]/.test(text)) return 'zh-CN'
  return 'en'
}

/* ============ 规则抽取（演示用词典 + 正则，对应 FAIL_SOFT 兜底） ============ */
const CN_NUM: Record<string, number> = { 一: 1, 两: 2, 二: 2, 三: 3, 四: 4, 五: 5 }
const CN_MONEY: Record<string, number> = { 一百: 100, 两百: 200, 三百: 300, 四百: 400, 五百: 500, 六百: 600, 七百: 700, 八百: 800, 九百: 900, 一千: 1000, 两千: 2000 }
const EN_NUM: Record<string, number> = { one: 1, two: 2, three: 3, four: 4, five: 5 }
const VI_NUM: Record<string, number> = { một: 1, hai: 2, ba: 3, bốn: 4, năm: 5 }

/* ---- 出发日期（可选槽位，B3）：识别不了保持默认今天，缺省不追问 ---- */
function extractStartDate(t: string): string | null {
  const fmt = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  const addDays = (n: number) => { const d = new Date(); d.setDate(d.getDate() + n); return fmt(d) }
  if (/大后天/.test(t)) return addDays(3)
  if (/后天|ngày mốt|มะรืนนี้/.test(t)) return addDays(2)
  if (/明天|明日|tomorrow|ngày mai|พรุ่งนี้/.test(t)) return addDays(1)
  const inDays = t.match(/([一两二三四五\d]+)\s*(?:天|ngày|days?)\s*(?:后|後|sau|later)/) || t.match(/in\s*([一两二三四五\d]+)\s*days?/)
  if (inDays) {
    const n = CN_NUM[inDays[1]] ?? parseInt(inDays[1], 10)
    if (Number.isFinite(n) && n >= 1 && n <= 30) return addDays(n)
  }
  const iso = t.match(/(\d{4})-(\d{1,2})-(\d{1,2})/)
  if (iso) {
    const d = new Date(Number(iso[1]), Number(iso[2]) - 1, Number(iso[3]))
    if (!isNaN(d.getTime())) return fmt(d)
  }
  const cn = t.match(/(\d{1,2})月(\d{1,2})[日号]/)
  if (cn) {
    const now = new Date()
    let d = new Date(now.getFullYear(), Number(cn[1]) - 1, Number(cn[2]))
    if (isNaN(d.getTime())) return null
    if (d < new Date(now.getFullYear(), now.getMonth(), now.getDate())) d = new Date(now.getFullYear() + 1, Number(cn[1]) - 1, Number(cn[2]))
    return fmt(d)
  }
  const vi = t.match(/ngày\s*(\d{1,2})\s*tháng\s*(\d{1,2})/)
  if (vi) {
    const now = new Date()
    let d = new Date(now.getFullYear(), Number(vi[2]) - 1, Number(vi[1]))
    if (isNaN(d.getTime())) return null
    if (d < new Date(now.getFullYear(), now.getMonth(), now.getDate())) d = new Date(now.getFullYear() + 1, Number(vi[2]) - 1, Number(vi[1]))
    return fmt(d)
  }
  return null
}

export function extractSlots(text: string, base: Slots): { slots: Slots; understood: boolean } {
  const s: Slots = JSON.parse(JSON.stringify(base))
  const t = text.toLowerCase()
  let understood = false
  let daysChanged = false
  let partyChanged = false

  const daysMatch =
    t.match(/([一两二三四五\d])\s*天(?!\s*[后後])/) ||
    t.match(/(\d+|one|two|three|four|five)\s*day/) ||
    t.match(/(\d+|một|hai|ba|bốn|năm)\s*ngày/) ||
    t.match(/(\d+)\s*วัน/)
  if (daysMatch) {
    const raw = daysMatch[1]
    const n = CN_NUM[raw] ?? EN_NUM[raw] ?? VI_NUM[raw] ?? parseInt(raw, 10)
    if (n >= 1 && n <= 5) { s.days = n; daysChanged = true; understood = true }
  }
  if (/两天一晚|hai ngày một đêm|two days one night/.test(t)) { s.days = 2; daysChanged = true; understood = true }

  const budgetMatch = t.match(/预算\s*(\d+|[一两二三四五六七八九][百千])/) || t.match(/budget\s*(\d+)/) || t.match(/ngân sách\s*(\d+)/) || t.match(/งบประมาณ\s*(\d+)/)
  if (budgetMatch) {
    const raw = budgetMatch[1]
    const n = CN_MONEY[raw] ?? parseInt(raw, 10)
    if (!isNaN(n)) { s.budget_cny = n; understood = true }
  }

  if (/带老人|老人|elder|senior|người già|ผู้สูงอายุ/.test(t)) { s.party.elders = Math.max(1, s.party.elders); partyChanged = true; understood = true }
  if (/小孩|孩子|child|kid|trẻ em|เด็ก/.test(t)) { s.party.children = Math.max(1, s.party.children); partyChanged = true; understood = true }
  if (/两个人|两人|2人|couple|two of us|hai người|สองคน/.test(t)) { s.party.adults = 2; partyChanged = true; understood = true }
  if (/一个人|独自|solo|alone|một mình|คนเดียว/.test(t)) { s.party.adults = 1; partyChanged = true; understood = true }
  if (/一家人|family|gia đình|ครอบครัว/.test(t)) { s.party.adults = 2; s.party.children = Math.max(1, s.party.children); partyChanged = true; understood = true }

  if (/不吃辣|不要辣|no spicy|không ăn cay|ไม่เผ็ด|ไม่กินเผ็ด/.test(t)) { if (!s.diet.includes('no_spicy')) s.diet.push('no_spicy'); understood = true }
  if (/清真|halal/.test(t)) { if (!s.diet.includes('halal')) s.diet.push('halal'); understood = true }
  if (/素食|vegetarian|ăn chay|มังสวิรัติ/.test(t)) { if (!s.diet.includes('vegetarian')) s.diet.push('vegetarian'); understood = true }

  if (/山水|自然|nature|thiên nhiên|ธรรมชาติ|phong cảnh/.test(t)) { if (!s.interests.includes('nature')) s.interests.push('nature'); understood = true }
  if (/美食|小吃|food|ẩm thực|อาหาร|ăn uống/.test(t)) { if (!s.interests.includes('local_food')) s.interests.push('local_food'); understood = true }
  if (/古镇|文化|culture|văn hóa|วัฒนธรรม|cổ trấn/.test(t)) { if (!s.interests.includes('culture')) s.interests.push('culture'); understood = true }

  if (/特种兵|intensive|dày đặc|อัดแน่น/.test(t)) { s.rhythm = 'intensive'; understood = true }
  if (/休闲|慢慢|relaxed|thư giãn|từ từ|สบาย/.test(t)) { s.rhythm = 'relaxed'; understood = true }

  for (const poi of db().pois) {
    if (poi.category === 'transport' || poi.category === 'hotel' || poi.category === 'food') continue
    const names = [poi.name_zh, poi.name_en.toLowerCase(), poi.name_vi.toLowerCase(), poi.name_th.toLowerCase()]
    const hit = names.some(n => n && t.includes(n.toLowerCase()))
    if (hit) {
      if (/必须|一定|must|nhất định|ต้อง/.test(t)) {
        if (!s.must_visit.includes(poi.id)) s.must_visit.push(poi.id)
      } else if (!s.interests.length) {
        if (!s.must_visit.includes(poi.id)) s.must_visit.push(poi.id)
      }
      understood = true
    }
  }

  if (/桂林北站|guilin north|ga quế lâm bắc/.test(t)) {
    const p = poiById(11)!
    s.origin = { name: p.name_zh, name_zh: p.name_zh, lat: p.lat, lng: p.lng, poi_id: 11 }
    understood = true
  } else if (/阳朔高铁站|阳朔站|yangshuo station|ga dương sóc/.test(t)) {
    const p = poiById(12)!
    s.origin = { name: p.name_zh, name_zh: p.name_zh, lat: p.lat, lng: p.lng, poi_id: 12 }
    understood = true
  } else if (/酒店|县城|hotel|khách sạn| khách sạn/.test(t)) {
    const p = poiById(13)!
    s.origin = { name: p.name_zh, name_zh: p.name_zh, lat: p.lat, lng: p.lng, poi_id: 13 }
    understood = true
  }

  if (/日出|sunrise|bình minh|พระอาทิตย์ขึ้น/.test(t)) {
    if (!s.opt_in.includes('sunrise_special')) s.opt_in.push('sunrise_special')
    understood = true
  }

  const timeMatch = t.match(/(\d{1,2})[点:时](\d{2})?/) || t.match(/(\d{1,2})\s*(am|pm)/)
  if (timeMatch) {
    let h = parseInt(timeMatch[1], 10)
    if (timeMatch[2] === 'pm' && h < 12) h += 12
    if (timeMatch[2] === 'am' && h === 12) h = 0
    if (h >= 0 && h <= 23) { s.start_time = `${String(h).padStart(2, '0')}:${timeMatch[2] && !/am|pm/.test(timeMatch[2]) ? timeMatch[2] : '00'}`; understood = true }
  }

  /* 出发日期：可选槽位，识别到才覆盖；不进 missing 列表（缺省不追问） */
  const startDate = extractStartDate(t)
  if (startDate) { s.start_date = startDate; understood = true }

  /* 偏好预置了预算档锚点、且用户口头改了天数/同行人（没报具体数字）时，按「每人每天 × 天数 × 人数」重算总预算 */
  if (s.budget_per_day_cny != null && !budgetMatch && (daysChanged || partyChanged)) {
    const heads = s.party.adults + s.party.elders + s.party.children
    s.budget_cny = s.budget_per_day_cny * s.days * heads
  }

  return { slots: s, understood }
}

/* ============ SSE 流 ============ */
export type { StreamInput }

export interface StreamOpts { anon?: boolean; turnKey?: string }

/* 断流恢复重跑时，按 turnKey 复用已生成的行程，避免重复落库 */
function itineraryForTurn(slots: Slots, plan: Parameters<typeof makeItinerary>[1], stats: Parameters<typeof makeItinerary>[2], report: Parameters<typeof makeItinerary>[3], owner: Parameters<typeof makeItinerary>[4], turnKey?: string): Itinerary {
  if (turnKey) {
    const existingId = db().turnItineraries[turnKey]
    const existing = existingId ? db().itineraries.find(i => i.id === existingId) : null
    if (existing) return existing
  }
  const itin = makeItinerary(slots, plan, stats, report, owner)
  if (turnKey) {
    db().turnItineraries[turnKey] = itin.id
    persist()
  }
  return itin
}

export async function* agentStream(conv: Conversation, input: StreamInput, opts: StreamOpts = {}): AsyncGenerator<SseEvent> {
  const t0 = performance.now()
  const declared = conv.slots.locale

  /* 冲突选择分支 */
  if (input.conflictChoice) {
    const opt = input.conflictChoice.options.find(o => o.key === input.conflictChoice!.key)!
    yield { event: 'state', data: { state: 'SOLVE' } }
    await sleep(500)
    const relax = {
      relaxBudget: opt.stats.relaxations.includes('预算上限'),
      relaxWalk: opt.stats.relaxations.includes('体力上限（改打车）')
    }
    const report = validate(opt.plan, conv.slots, relax)
    const itin = itineraryForTurn(conv.slots, opt.plan, { feasible: true, optimal: false, solve_ms: 500, dropped: opt.stats.dropped ?? [], relaxations: opt.stats.relaxations }, report, { user_id: conv.user_id, guest_id: conv.guest_id, conversation_id: conv.id }, opts.turnKey)
    yield { event: 'plan', data: { itinerary_id: itin.id, plan: itin.plan_json } }
    yield* explainStream(itin, conv)
    yield { event: 'done', data: { message_id: 0, latency_ms: Math.round(performance.now() - t0), awaiting_user: false } }
    return
  }

  /* 选择器作答分支（origin / ask） */
  if (input.choice) {
    const { slot, value } = input.choice
    if (slot === 'origin') {
      const pid = value as number
      const p = poiById(pid)
      if (p) conv.slots.origin = { name: p.name_zh, name_zh: p.name_zh, lat: p.lat, lng: p.lng, poi_id: p.id }
    } else if (slot === 'party') {
      conv.slots.party = value as Slots['party']
    } else if (slot === 'days') {
      conv.slots.days = value as number
    } else if (slot === 'budget_cny') {
      conv.slots.budget_cny = value as number
    }
    persist()
    yield* continueAfterSlots(conv, opts, t0)
    return
  }

  /* 自然语言分支 */
  const text = (input.text ?? '').trim()
  if (!text) {
    yield { event: 'error', data: { code: 'VALIDATION_ERROR', message: 'empty input' } }
    return
  }
  yield { event: 'state', data: { state: 'EXTRACT' } }
  await sleep(450)

  const detected = detectLocale(text)
  if (detected !== declared) {
    yield { event: 'locale', data: { detected, declared, action: 'forced_declared' } }
  }
  const { slots, understood } = extractSlots(text, conv.slots)
  if (opts.anon) {
    slots.days = 2
    if (slots.budget_per_day_cny != null) {
      const heads = slots.party.adults + slots.party.elders + slots.party.children
      slots.budget_cny = slots.budget_per_day_cny * 2 * heads
    }
  }
  conv.slots = slots
  if (!understood) {
    yield { event: 'warning', data: { code: 'UNDERSTANDING_UNCERTAIN', message: '理解可能不准，请确认槽位', refs: [] } }
  }
  const missing: string[] = []
  if (!slots.origin) missing.push('origin')
  if (!opts.anon && slots.days === 1 && !/\d|天|day|ngày|วัน/.test(text)) missing.push('days')
  const partyExplicit = slots.party.adults > 1 || slots.party.elders > 0 || slots.party.children > 0
  if (!partyExplicit) missing.push('party')
  yield { event: 'slots', data: { slots, missing } }
  await sleep(220)
  persist()

  if (missing.includes('origin')) {
    yield { event: 'done', data: { message_id: 0, latency_ms: Math.round(performance.now() - t0), awaiting_user: true, await: 'origin' } }
    return
  }
  if (missing.length && conv.ask_round < 2) {
    const slot = missing.includes('days') ? 'days' : 'party'
    conv.ask_round += 1
    persist()
    const options = slot === 'days'
      ? [1, 2, 3].map(n => ({ label_key: `ask.daysOpts.${n}`, value: n }))
      : [
          { label_key: 'ask.partyOpts.solo', value: { adults: 1, elders: 0, children: 0 } },
          { label_key: 'ask.partyOpts.couple', value: { adults: 2, elders: 0, children: 0 } },
          { label_key: 'ask.partyOpts.elders', value: { adults: 2, elders: 1, children: 0 } },
          { label_key: 'ask.partyOpts.children', value: { adults: 2, elders: 0, children: 1 } }
        ]
    yield { event: 'ask', data: { slot, question_key: `ask.${slot}`, options } }
    yield { event: 'done', data: { message_id: 0, latency_ms: Math.round(performance.now() - t0), awaiting_user: true } }
    return
  }
  yield* continueAfterSlots(conv, opts, t0)
}

async function* continueAfterSlots(conv: Conversation, opts: StreamOpts, t0: number): AsyncGenerator<SseEvent> {
  const d = db()
  const slots = conv.slots
  const missing: string[] = []
  if (!slots.origin) missing.push('origin')
  if (missing.length) {
    yield { event: 'slots', data: { slots, missing } }
    yield { event: 'done', data: { message_id: 0, latency_ms: Math.round(performance.now() - t0), awaiting_user: true, await: 'origin' } }
    return
  }
  yield { event: 'state', data: { state: 'RETRIEVE' } }
  yield { event: 'tool', data: { name: 'search_facts', status: 'ok', ms: 180 } }
  await sleep(420)
  yield { event: 'tool', data: { name: 'get_route_matrix', status: d.demoFlags.mapQuotaExhausted ? 'quota_fallback' : 'ok', ms: 320 } }
  await sleep(300)
  yield { event: 'state', data: { state: 'SOLVE' } }
  await sleep(750)

  const out = solve(slots)
  yield { event: 'state', data: { state: 'VALIDATE' } }
  await sleep(420)

  if (out.infeasible) {
    const { options, reason_key } = conflictOptions(slots, out.infeasible.reason, out.infeasible.over)
    yield { event: 'conflict', data: { options, reason_key } }
    yield { event: 'done', data: { message_id: 0, latency_ms: Math.round(performance.now() - t0), awaiting_user: true } }
    return
  }

  const report = validate(out.plan, slots)
  const itin = itineraryForTurn(slots, out.plan, out.stats, report, { user_id: conv.user_id, guest_id: conv.guest_id, conversation_id: conv.id }, opts.turnKey)
  yield { event: 'plan', data: { itinerary_id: itin.id, plan: itin.plan_json } }
  for (const dItem of out.stats.dropped) {
    yield { event: 'warning', data: { code: 'POI_DROPPED', message: dItem, refs: [] } }
  }
  yield* explainStream(itin, conv)
  yield { event: 'done', data: { message_id: 0, latency_ms: Math.round(performance.now() - t0), awaiting_user: false } }
}

async function* explainStream(itin: ReturnType<typeof makeItinerary>, conv: Conversation): AsyncGenerator<SseEvent> {
  const d = db()
  yield { event: 'state', data: { state: 'EXPLAIN' } }
  if (d.demoFlags.llmTimeout) {
    yield { event: 'warning', data: { code: 'LLM_TIMEOUT', message: '行程已生成，解释暂不可用', refs: [] } }
    return
  }
  const text = explainText(itin.plan_json, conv.slots, itin.status, conv.slots.locale)
  const chunks = text.match(/.{1,6}/g) ?? [text]
  for (const c of chunks) {
    yield { event: 'explain_delta', data: { text: c } }
    await sleep(24)
  }
  if (itin.status === 'unverified') {
    yield { event: 'warning', data: { code: 'MAP_QUOTA_EXCEEDED', message: '部分路段为估算值', refs: [] } }
  }
  for (const w of itin.validator_report.warnings) {
    if (w.code === 'FACT_EXPIRED') yield { event: 'warning', data: { code: 'FACT_EXPIRED', message: '引用的信息可能已变更，请现场确认', refs: w.refs } }
    if (w.code === 'MEAL_UNCOVERED') yield { event: 'warning', data: { code: 'MEAL_UNCOVERED', message: '该时段暂无可用餐饮点位，请自行安排用餐', refs: [] } }
  }
}

export { ORIGIN_CANDIDATES, defaultSlots, statusOf }