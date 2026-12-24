import type { Citation, ConflictOption, Conversation, Itinerary, Locale, RecommendItem, Slots, SseEvent, StreamInput } from '../types'
import { db, persist } from './db'
import { ORIGIN_CANDIDATES } from './seed'
import { citationFor, conflictOptions, defaultSlots, explainText, makeItinerary, poiById, solve, statusOf, validate } from './engine'

const sleep = (ms: number) => new Promise<void>(r => setTimeout(r, ms))

/* ============ 语种检测（Unicode 区块启发式，§10.3） ============ */
export function detectLocale(text: string): Locale {
  if (/[฀-๿]/.test(text)) return 'th-TH'
  if (/[Ạ-ỹĐđ]/.test(text)) return 'vi-VN'
  if (/[一-鿿]/.test(text)) return 'zh-CN'
  return 'en'
}

/* ============ 规则抽取（演示用词典 + 正则，对应 FAIL_SOFT 兜底） ============ */
const CN_NUM: Record<string, number> = { 一: 1, 两: 2, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9, 十: 10 }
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

/* 城市 / 片区名 → `pois.city` 口径的城市名。
   城市追问已不再给按钮（任务 2.5），mock 必须能从自由文本认出城市，
   否则演示环境会反复问同一句（与后端 city_of_place/place_aliases 的最小同构实现）。 */
const MOCK_CITY_ALIASES: { alias: string; city: string }[] = [
  { alias: '桂林', city: '桂林市' }, { alias: '阳朔', city: '桂林市' },
  { alias: '兴坪', city: '桂林市' }, { alias: '西街', city: '桂林市' },
  { alias: '遇龙河', city: '桂林市' }, { alias: '漓江', city: '桂林市' },
  { alias: '南宁', city: '南宁市' }, { alias: '柳州', city: '柳州市' },
  { alias: '北海', city: '北海市' }, { alias: '涠洲岛', city: '北海市' },
  { alias: '银滩', city: '北海市' }, { alias: '河池', city: '河池市' },
  { alias: '百色', city: '百色市' }, { alias: '贵港', city: '贵港市' },
  { alias: '崇左', city: '崇左市' }, { alias: '梧州', city: '梧州市' },
  { alias: '玉林', city: '玉林市' }, { alias: '钦州', city: '钦州市' },
  { alias: '贺州', city: '贺州市' }, { alias: '来宾', city: '来宾市' },
  { alias: '防城港', city: '防城港市' }
]

/** 从自由文本里认出城市（多城识别，保持出现顺序，去重）。 */
export function detectCities(text: string): string[] {
  const out: string[] = []
  for (const { alias, city } of MOCK_CITY_ALIASES) {
    if (text.includes(alias) && !out.includes(city)) out.push(city)
  }
  return out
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

  /* 预算：允许「预算改成/调整到/降到/是 500」这类中间动词，
     否则用户改口说「预算改成 500」时抽不到（实测漏抽）。 */
  const budgetMatch = t.match(/预算[^\d一两二三四五六七八九]{0,6}(\d+|[一两二三四五六七八九][百千])/)
    || t.match(/budget[^\d]{0,12}(\d+)/)
    || t.match(/ngân sách[^\d]{0,12}(\d+)/)
    || t.match(/งบประมาณ[^\d]{0,12}(\d+)/)
    || t.match(/(\d+)\s*(?:元|块|rmb|cny)/)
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

/* ============ 槽位完整性（与后端 app/agent/slot_policy.py 同一套口径） ============ */

/* 用户只回一个裸数字（追问「打算玩几天？」→「3」）时，按当前追问项写入。
   规则抽取只认「3天 / 2个人」这类带量词说法，裸数字一条都命中不了，
   会被判成「理解可能不准」并原样再问一遍（实测死循环）。
   `pending` 是上一轮追问项，裸数字在该上下文里没有歧义。 */
const BARE_ANSWER_UNITS: Record<string, RegExp> = {
  days: /^\s*([0-9]+|[一两二三四五六七八九十]+)\s*(?:天|日|days?|ngày|วัน)?\s*$/i,
  party: /^\s*([0-9]+|[一两二三四五六七八九十]+)\s*(?:个|位|名)?\s*(?:人|people|person)?\s*$/i,
  budget_cny: /^\s*([0-9]+|[一两二三四五六七八九十]+)\s*(?:元|块|rmb|cny)?\s*$/i,
  start_time: /^\s*([0-9]+|[一两二三四五六七八九十]+)\s*(?:点|时)?\s*$/i
}

function applyBareAnswer(s: Slots, text: string, pending: string | undefined): boolean {
  if (!pending) return false
  const re = BARE_ANSWER_UNITS[pending]
  if (!re) return false
  const m = re.exec(text.trim())
  if (!m) return false
  const raw = m[1]
  const n = /^[0-9]+$/.test(raw) ? parseInt(raw, 10) : CN_NUM[raw]
  if (n == null || !Number.isFinite(n)) return false
  if (pending === 'days' && n >= 1 && n <= 30) { s.days = n; return true }
  if (pending === 'party' && n >= 1 && n <= 20) { s.party.adults = n; return true }
  if (pending === 'budget_cny' && n > 0) { s.budget_cny = n; return true }
  if (pending === 'start_time' && n >= 0 && n <= 23) { s.start_time = `${String(n).padStart(2, '0')}:00`; return true }
  return false
}

/* 硬必填：缺一项都不出报告，追问不设轮次上限 */
const REQUIRED_SLOTS = ['origin', 'days', 'party'] as const
/* 可回退：缺失按默认值处理，但必须标注「按默认假设生成」 */
const DEFAULTABLE_SLOTS = ['start_date', 'start_time', 'budget_cny', 'rhythm'] as const

/* 显式天数表达：刻意不含裸数字——「我们 2 个人」不能当成「2 天」 */
const DAYS_RE = /[一两二三四五六七八九十\d]+\s*(?:天|日)|(?:one|two|three|four|five|six|seven|\d+)\s*(?:day|days|night|nights)\b|(?:một|hai|ba|bốn|năm|sáu|bảy|\d+)\s*ngày|\d+\s*วัน/i

/* 同行人构成的显式表达（含「独自一人」：默认值也是 1 人，必须靠语义区分） */
const PARTY_RE = /一个人|独自|单人|自己一个|solo|alone|by myself|một mình|คนเดียว|[一两二三四五六七八九十\d]+\s*(?:个)?人|[一两二三四五六七八九十\d]+\s*(?:位|名)\s*(?:成人|大人)|带(?:着)?\s*(?:老人|父母|爸|妈|孩子|小孩|娃)|elder|senior|child|kid|couple|family|người già|trẻ em|gia đình|hai người|ผู้สูงอายุ|เด็ก|ครอบครัว|สองคน/i

/* 本轮抽取出来的「用户明确给了哪些字段」 */
function providedOf(slots: Slots, text: string, base: Slots): string[] {
  const out: string[] = []
  if (DAYS_RE.test(text) || slots.days !== 1) out.push('days')
  if (slots.origin) out.push('origin')
  if (PARTY_RE.test(text) || slots.party.adults > 1 || slots.party.elders > 0 || slots.party.children > 0) out.push('party')
  if (slots.start_date && slots.start_date !== base.start_date) out.push('start_date')
  if (slots.start_time !== '09:00') out.push('start_time')
  if (slots.budget_cny != null && slots.budget_cny !== base.budget_cny) out.push('budget_cny')
  if (slots.diet.length) out.push('diet')
  if (slots.interests.length) out.push('interests')
  if (slots.must_visit.length) out.push('must_visit')
  if (slots.opt_in.length) out.push('opt_in')
  return out
}

/* 仍缺失、必须追问的槽位（按顺序：出发地 → 天数 → 同行人） */
function missingOf(slots: Slots, confirmed: string[], assumed: string[], anon: boolean): string[] {
  const done = new Set([...confirmed, ...assumed])
  const out: string[] = []
  if (!done.has('origin') && !slots.origin) out.push('origin')
  if (!anon && !done.has('days')) out.push('days')
  if (!done.has('party')) out.push('party')
  /* 附加追问项（与后端 slot_policy.ASKABLE_EXTRA 同构）：
     只在硬必填全齐之后才追加，问一次、可跳过（__assume__ → 09:00）。 */
  if (out.length === 0 && !done.has('start_time')) out.push('start_time')
  return out
}

/* 本次结果用到的默认值（用于标注，不阻塞生成） */
function assumedOf(slots: Slots, confirmed: string[], assumed: string[]): string[] {
  const done = new Set([...confirmed, ...assumed])
  const out: string[] = []
  if (!done.has('start_date')) out.push('start_date')
  if (!done.has('start_time') && slots.start_time === '09:00') out.push('start_time')
  if (!done.has('budget_cny') && slots.budget_cny == null) out.push('budget_cny')
  if (!done.has('rhythm') && slots.rhythm === 'relaxed') out.push('rhythm')
  return out
}

/* ============ 推荐流（mock 与真实后端同构） ============
   与 server/app/services/recommend.py 同口径：
   - 事实只来自 mock 的 fact_records（seed.ts 的 SEED_FACTS），不编造；
   - 取不到门票 / 营业时间就是 null，前端显示「暂无公开数据」；
   - 不进求解器（不产生 plan），事件序列与真实后端一致。 */
/* 城市追问**不再给按钮**（与后端 fsm 同步调整）。
   用户实测反馈：14 个按钮等于「必须按固定选项说话」，自由输入被引导成点选。
   问句保留，用户直接说城市名/一句话需求即可（后端 slot_policy.city_origin 与
   行程对象决策都能从自由文本里识别）。 */
const MOCK_CITY_OPTIONS: { label_key: string; value: unknown }[] = []

function mockRecommend(scope: string, city: string | undefined, locale: Locale): { items: RecommendItem[]; unavailable_reason?: string } {
  /* 住宿是区域级建议（services/lodging.py 实时查高德），库里没有 hotel POI：
     与后端同口径，如实给空 + 原因，不拿景区顶替成「酒店」。
     餐饮在 mock 种子里没有专门 POI（只有 8 条阳朔景区），同样如实说明。 */
  if (scope === 'lodging') {
    return { items: [], unavailable_reason: 'NO_LODGING_DATA' }
  }
  const d = db()
  let pois = d.pois.filter(p => p.status === 'active')
  if (scope === 'food') {
    pois = pois.filter(p => p.category === 'food' || /餐|食|饭|粉|小吃|夜市/.test(p.name_zh))
    if (!pois.length) return { items: [], unavailable_reason: 'NO_FOOD_DATA' }
  } else {
    pois = pois.filter(p => p.category === 'scenic')
    if (scope === 'culture') {
      /* mock 种子的 Poi 没有 theme 字段（后端才有）；按景区名里的文化线索筛，
         只为了「文化入口与景点入口不一样」这一条行为可验证。 */
      pois = pois.filter(p => /古镇|古村|旧址|纪念|博物|文庙|寺|庙/.test(p.name_zh))
    }
  }
  const chosen = city ? pois.filter(p => !p.city || p.city === city) : pois
  if (!chosen.length) return { items: [], unavailable_reason: 'NO_POI' }
  const factsOf = (poiId: number, cat: string) => d.facts.filter(f => f.poi_id === poiId && f.category === cat && f.status === 'active')
  const one = (rows: ReturnType<typeof factsOf>) => rows.find(f => !!f.answer_text)?.answer_text ?? null
  const cits = (rows: ReturnType<typeof factsOf>): Citation[] => rows.map(f => citationFor(f.id, locale)).filter((c): c is Citation => !!c)
  /* 3 条：与后端 recommend.DEFAULT_LIMIT 同口径（6 条在手机上是一屏长文） */
  const items = chosen.slice(0, 3).map((p): RecommendItem => {
    const hours = factsOf(p.id, 'hours')
    const tickets = factsOf(p.id, 'ticket')
    return {
      poi_id: p.id, name: p.name_zh, name_en: p.name_en, name_vi: p.name_vi,
      level: null, theme: null, category: p.category, address: p.address_zh, city: p.city ?? null,
      open_hours: one(hours), ticket: one(tickets), citations: cits([...hours, ...tickets])
    }
  })
  return { items }
}

async function* recommendFlow(input: StreamInput, opts: StreamOpts, t0: number, declared: Locale): AsyncGenerator<SseEvent> {
  const action = input.action ?? {}
  const scope = String(action.scope ?? 'sights')
  const city = typeof action.city === 'string' && action.city ? action.city : undefined

  // 线路入口：先问城市，不立刻追问天数 / 同行人，也不进求解
  if (scope === 'route') {
    yield { event: 'ask', data: { slot: 'recommend_city', question_key: 'recommend.askCity', options: MOCK_CITY_OPTIONS } }
    yield { event: 'done', data: { message_id: 0, latency_ms: Math.round(performance.now() - t0), awaiting_user: true } }
    return
  }

  yield { event: 'state', data: { state: 'RETRIEVE' } }
  const { items, unavailable_reason } = mockRecommend(scope, city, declared)
  yield { event: 'tool', data: { name: 'recommend', status: 'ok', ms: 120, count: items.length } }
  yield { event: 'ask', data: {
    slot: 'recommend', question_key: `recommend.${scope}.title`, options: [], scope, city, items,
    ...(unavailable_reason ? { unavailable_reason } : {})
  } }
  yield { event: 'ask', data: { slot: 'recommend_city', question_key: 'recommend.askCity', options: MOCK_CITY_OPTIONS } }
  yield { event: 'done', data: { message_id: 0, latency_ms: Math.round(performance.now() - t0), awaiting_user: true } }
}

/* 住宿区域中心坐标（与后端 slot_policy.LODGING_AREA_CENTERS 同值）：
   区域级建议没有具体酒店，取片区中心点作起点，名称里写清是区域中心。 */
const MOCK_LODGING_CENTERS: Record<string, [number, number, string]> = {
  阳朔县: [24.7760, 110.4940, '阳朔县城'],
  桂林市区: [25.2740, 110.2960, '桂林市中心'],
  南宁市区: [22.8170, 108.3660, '南宁市中心'],
  北海市区: [21.4730, 109.1190, '北海市中心'],
  兴坪镇: [24.9265, 110.5305, '兴坪镇中心'],
  遇龙河: [24.7950, 110.4460, '遇龙河沿岸']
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

  /* 结构化推荐入口（与后端 fsm._run_recommend 同构）：
     首页「景点 / 文化 / 住宿 / 美食」走这里，**不进 solver**，不产生 plan。
     线路入口（scope='route'）只先问城市，同样不求解。 */
  if (input.action) {
    yield* recommendFlow(input, opts, t0, declared)
    return
  }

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
    /* 已用选择器答完，清掉「等待裸数字归属」的上下文，避免下一句自由输入被误判。 */
    delete conv.slots._awaiting_ask
    /* 「先用默认值」：写默认值 + 记入 _assumed（origin 禁止走这条路） */
    if (value && typeof value === 'object' && (value as Record<string, unknown>).__assume__) {
      if (slot === 'origin') {
        yield { event: 'error', data: { code: 'VALIDATION_ERROR', message: '出发地必须由你确认，不能使用默认值' } }
        return
      }
      applyAssumption(conv, slot)
      persist()
      yield* continueAfterSlots(conv, opts, t0)
      return
    }
    if (slot === 'origin') {
      const pid = value as number
      const p = poiById(pid)
      if (!p) {
        yield { event: 'error', data: { code: 'VALIDATION_ERROR', message: '出发地无效，请重新选择' } }
        return
      }
      conv.slots.origin = { name: p.name_zh, name_zh: p.name_zh, lat: p.lat, lng: p.lng, poi_id: p.id }
    } else if (slot === 'recommend_city') {
      /* 推荐流之后的「你想去哪个城市」：写入 destination 后接回排程主链路（验收 #4）。
         与后端 _apply_choice_and_continue 的 recommend_city 分支同构。 */
      const names = Array.isArray(value) ? value.map(String) : [String(value ?? '')].filter(Boolean)
      if (!names.length) {
        yield { event: 'error', data: { code: 'VALIDATION_ERROR', message: '目的地无效' } }
        return
      }
      conv.slots.destination = names
      conv.slots.max_cities = Math.max(1, Math.min(3, names.length))
      conv.slots._confirmed = [...new Set([...(conv.slots._confirmed ?? []), 'destination', 'recommend_city'])]
      persist()
      yield* continueAfterSlots(conv, opts, t0)
      return
    } else if (slot === 'lodging_area') {
      /* 与后端同构（决策 D3-A）：住宿区域 → 行程起点。
         只写 lodging_area 不改 origin 的话，「按酒店规划起点」只是一句口号。 */
      const area = String(value ?? '').trim()
      const center = MOCK_LODGING_CENTERS[area]
      if (!center) {
        yield { event: 'error', data: { code: 'VALIDATION_ERROR', message: `未知住宿区域：${area}` } }
        return
      }
      const [lat, lng, label] = center
      conv.slots.lodging_area = area
      // poi_id 留空：住宿区域是区域中心，不是 POI（前端类型用 undefined 表达「无」）
      conv.slots.origin = { name: `${label}（住宿区域中心）`, name_zh: `${label}（住宿区域中心）`, lat, lng, poi_id: undefined }
      conv.slots._confirmed = [...new Set([...(conv.slots._confirmed ?? []), 'lodging_area', 'origin'])]
    } else if (slot === 'party') {
      conv.slots.party = value as Slots['party']
    } else if (slot === 'days') {
      conv.slots.days = value as number
    } else if (slot === 'budget_cny') {
      conv.slots.budget_cny = value as number
    } else if (slot === 'start_date') {
      const d = resolveDateChoice(value)
      if (!d) {
        yield { event: 'error', data: { code: 'VALIDATION_ERROR', message: '出发日期无效' } }
        return
      }
      conv.slots.start_date = d
    } else if (slot === 'start_time') {
      /* 与后端 _resolve_time_choice 同构：只接受 HH:MM，非法值转业务错误 */
      const t = String(value ?? '').trim()
      const m = /^(\d{1,2}):(\d{2})$/.exec(t)
      const hh = m ? Number(m[1]) : -1
      const mm = m ? Number(m[2]) : -1
      if (!m || hh < 0 || hh > 23 || mm < 0 || mm > 59) {
        yield { event: 'error', data: { code: 'VALIDATION_ERROR', message: '出发时间无效（需 HH:MM）' } }
        return
      }
      conv.slots.start_time = `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`
    } else {
      yield { event: 'error', data: { code: 'VALIDATION_ERROR', message: `不支持追问项 ${slot}` } }
      return
    }
    conv.slots._confirmed = [...new Set([...(conv.slots._confirmed ?? []), slot])]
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
  /* 追问阶段只回裸数字：「3」不能变成「理解不准 + 再问一遍」，
     按上一轮追问项归属到对应槽位（与后端 fsm.apply_bare_answer 同构）。 */
  const provided = providedOf(slots, text, conv.slots)
  const pending = conv.slots._awaiting_ask
  delete conv.slots._awaiting_ask
  let understoodNow = understood
  if (!understoodNow && applyBareAnswer(slots, text, pending)) {
    understoodNow = true
    provided.push(pending as string)
  }
  const merged: Slots = { ...conv.slots }
  if (provided.includes('days')) merged.days = slots.days
  if (provided.includes('origin') && slots.origin) merged.origin = slots.origin
  if (provided.includes('party')) merged.party = slots.party
  if (provided.includes('start_date')) merged.start_date = slots.start_date
  if (provided.includes('start_time')) merged.start_time = slots.start_time
  if (provided.includes('budget_cny')) merged.budget_cny = slots.budget_cny
  if (provided.includes('diet')) merged.diet = [...new Set([...merged.diet, ...slots.diet])]
  if (provided.includes('interests')) merged.interests = [...new Set([...merged.interests, ...slots.interests])]
  if (provided.includes('must_visit')) merged.must_visit = [...new Set([...merged.must_visit, ...slots.must_visit])]
  if (provided.includes('opt_in')) merged.opt_in = [...new Set([...merged.opt_in, ...slots.opt_in])]
  merged.rhythm = slots.rhythm
  merged.locale = slots.locale

  if (opts.anon) {
    merged.days = 2
    if (merged.budget_per_day_cny != null) {
      const heads = merged.party.adults + merged.party.elders + merged.party.children
      merged.budget_cny = merged.budget_per_day_cny * 2 * heads
    }
  }

  const confirmed = [...new Set([...(conv.slots._confirmed ?? []), ...provided, ...(opts.anon ? ['days'] : [])])]
  /* 城市从自由文本识别（与后端 decide_trip_object 同构）：城市追问没有按钮了，
     用户说「桂林」「带老人去阳朔」都得能落到 destination，否则会反复追问。 */
  if (pending === 'recommend_city' || !(merged.destination ?? []).length) {
    const cities = detectCities(text)
    if (cities.length) {
      merged.destination = cities
      merged.max_cities = Math.max(1, Math.min(3, cities.length))
      confirmed.push('destination')
      if (pending === 'recommend_city') confirmed.push('recommend_city')
      understoodNow = true
    }
  }
  merged._confirmed = [...new Set(confirmed)]
  conv.slots = merged
  if (!understoodNow) {
    yield { event: 'warning', data: { code: 'UNDERSTANDING_UNCERTAIN', message: '理解可能不准，请确认槽位', refs: [] } }
  }

  const missing = missingOf(merged, confirmed, merged._assumed ?? [], !!opts.anon)
  const assumed = assumedOf(merged, confirmed, merged._assumed ?? [])
  yield { event: 'slots', data: { slots: merged, missing, assumed } }
  await sleep(220)
  persist()

  /* 缺关键信息就一直问，不设轮次上限；origin 走候选卡，不消耗追问轮次 */
  if (missing.length) {
    yield* askOrWait(conv, missing, opts, t0)
    return
  }
  yield* continueAfterSlots(conv, opts, t0)
}

/* 按顺序追问第一个缺失项：origin 用候选卡，其余用选项卡 */
function* askOrWait(conv: Conversation, missing: string[], opts: StreamOpts, t0: number): Generator<SseEvent> {
  const slot = missing[0]
  if (slot === 'origin') {
    yield { event: 'done', data: { message_id: 0, latency_ms: Math.round(performance.now() - t0), awaiting_user: true, await: 'origin' } }
    return
  }
  conv.ask_round += 1
  /* 记下正在等哪个槽位：下一轮用户只回「3」这类裸数字时据此归属。 */
  conv.slots._awaiting_ask = slot
  persist()
  const options = slot === 'days'
    ? [1, 2, 3].map(n => ({ label_key: `ask.daysOpts.${n}`, value: n }))
    : slot === 'start_time'
      ? [
          { label_key: 'ask.time.opt.0800', value: '08:00' },
          { label_key: 'ask.time.opt.0900', value: '09:00' },
          { label_key: 'ask.time.opt.1e3', value: '10:00' },
          { label_key: 'ask.time.opt.assume', value: { __assume__: true } }
        ]
      : [
          { label_key: 'ask.partyOpts.solo', value: { adults: 1, elders: 0, children: 0 } },
          { label_key: 'ask.partyOpts.couple', value: { adults: 2, elders: 0, children: 0 } },
          { label_key: 'ask.partyOpts.elders', value: { adults: 2, elders: 1, children: 0 } },
          { label_key: 'ask.partyOpts.children', value: { adults: 2, elders: 0, children: 1 } }
        ]
  yield { event: 'ask', data: { slot, question_key: `ask.${slot}`, options } }
  yield { event: 'done', data: { message_id: 0, latency_ms: Math.round(performance.now() - t0), awaiting_user: true } }
}

/* 用户显式同意用默认值时写入默认值（origin 不在允许范围内） */
function applyAssumption(conv: Conversation, slot: string): void {
  if (slot === 'days') conv.slots.days = 1
  else if (slot === 'party') conv.slots.party = { adults: 1, elders: 0, children: 0 }
  else if (slot === 'start_date') conv.slots.start_date = todayISO()
  else if (slot === 'budget_cny') conv.slots.budget_cny = null
  else if (slot === 'start_time') conv.slots.start_time = '09:00'
  else return
  conv.slots._assumed = [...new Set([...(conv.slots._assumed ?? []), slot])]
  conv.slots._confirmed = [...new Set([...(conv.slots._confirmed ?? []), slot])]
}

/* 日期选项卡：today / tomorrow / 直接 YYYY-MM-DD */
function resolveDateChoice(value: unknown): string | null {
  if (value && typeof value === 'object') {
    const key = String((value as Record<string, unknown>).__date__ ?? '')
    if (key === 'today') return todayISO()
    if (key === 'tomorrow') {
      const d = new Date()
      d.setDate(d.getDate() + 1)
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    }
    return null
  }
  return /^\d{4}-\d{2}-\d{2}$/.test(String(value ?? '')) ? String(value) : null
}

function todayISO(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

async function* continueAfterSlots(conv: Conversation, opts: StreamOpts, t0: number): AsyncGenerator<SseEvent> {
  const d = db()
  const slots = conv.slots

  /* 求解前最后一道完整性闸门：任何路径只要还缺关键信息，就回到追问 */
  const missing = missingOf(slots, slots._confirmed ?? [], slots._assumed ?? [], !!opts.anon)
  const assumed = assumedOf(slots, slots._confirmed ?? [], slots._assumed ?? [])
  if (missing.length) {
    yield { event: 'slots', data: { slots, missing, assumed } }
    yield* askOrWait(conv, missing, opts, t0)
    return
  }
  /* 信息已齐备：再发一次 slots，让前端把「还缺：…」的需求卡刷新成最终状态 */
  yield { event: 'slots', data: { slots, missing: [], assumed } }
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
  /* 交付完成：清空确认标记，下一次需求重新完整收集（保留本轮快照供诊断） */
  conv.slots._last_task = { confirmed: conv.slots._confirmed ?? [], assumed: conv.slots._assumed ?? [] }
  conv.slots._confirmed = []
  conv.slots._assumed = []
  conv.ask_round = 0
  persist()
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
    yield { event: 'explain_delta', data: { text: c, purpose: 'explain' } }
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