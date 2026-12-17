import type { Citation, ConflictOption, DayOrigin, DayPlan, Itinerary, Locale, Plan, Poi, ReplanChange, ReplanDiff, Slots, SolverStats, Stop, TravelLeg, ValidatorReport } from '../types'
import { db, nextId, persist } from './db'
import { ORIGIN_CANDIDATES, ROUTE_MATRIX } from './seed'
import { QUOTE_TRANS } from './trans'

/* ============ 时间工具 ============ */
export const toMin = (hhmm: string): number => {
  const [h, m] = hhmm.split(':').map(Number)
  return h * 60 + m
}
export const toHHMM = (min: number): string => {
  const m = ((min % 1440) + 1440) % 1440
  return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`
}
export const roundUp30 = (min: number): number => Math.ceil(min / 30) * 30
export const todayISO = (): string => {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
export const addDaysISO = (iso: string, n: number): string => {
  const d = new Date(iso + 'T00:00:00')
  d.setDate(d.getDate() + n)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const WALK_BY_INTENSITY: Record<number, number> = { 1: 20, 2: 40, 3: 70 }
const walkOf = (poi: Poi): number => (poi.category === 'food' ? 10 : WALK_BY_INTENSITY[poi.walk_intensity])
const REFERENCE_BUFFER = 30 // 评审 v3 N2：reference 级时间窗整体收窄 ±30 分钟
const DAY_START = '08:00'
const DAY_END = '21:00'

/* ---- 餐饮估算常量表（B5：餐饮并入预算口径） ----
   人均每餐区间（元），档位锚点与 preferences.ts 的 BUDGET_PER_DAY_CNY 对齐：
   300 元/人/天 → economy；600 → comfort；无锚点（不限制）→ unlimited。
   口径：每天按午 + 晚 2 餐；当天无停留点不计餐。只做展示与预算超支上限口径，
   不写入 day.cost_cny（cost_cny 仍为门票 + 交通，与卡片门票合计一致）。 */
type MealTier = 'economy' | 'comfort' | 'unlimited'
const MEAL_ESTIMATE_PER_MEAL: Record<MealTier, [number, number]> = {
  economy: [15, 30],
  comfort: [30, 60],
  unlimited: [50, 100]
}
const MEALS_PER_DAY = 2

function mealTierOf(slots: Slots): MealTier {
  const per = slots.budget_per_day_cny ?? null
  if (per != null && per <= 300) return 'economy'
  if (per != null && per <= 600) return 'comfort'
  return 'unlimited'
}

function mealRangeForDay(slots: Slots, stopCount: number): { min: number; max: number } {
  if (!stopCount) return { min: 0, max: 0 }
  const [lo, hi] = MEAL_ESTIMATE_PER_MEAL[mealTierOf(slots)]
  const heads = slots.party.adults + slots.party.elders + slots.party.children
  return { min: lo * MEALS_PER_DAY * heads, max: hi * MEALS_PER_DAY * heads }
}

function costNoteOf(ticket: number, transit: number, meal: { min: number; max: number }): string {
  if (ticket === 0 && transit === 0) return `门票 ¥0 + 交通估算 ¥0 + 餐饮估算 ¥${meal.min}-${meal.max}（按档位估算）`
  return `门票 ¥${ticket} + 交通估算 ¥${transit} + 餐饮估算 ¥${meal.min}-${meal.max}（按档位估算）`
}

export function defaultSlots(locale: Locale): Slots {
  return {
    days: 1, origin: null,
    party: { adults: 1, elders: 0, children: 0 },
    budget_cny: null, diet: [], interests: [],
    rhythm: 'relaxed', must_visit: [], locale,
    start_date: todayISO(), start_time: '09:00', opt_in: []
  }
}

/* ============ 事实读取 ============ */
export function poiById(id: number): Poi | undefined {
  return db().pois.find(p => p.id === id)
}

interface Window { open: number; cutoff: number; grade: 'hard' | 'reference'; factIds: number[]; multi: boolean }

export function poiWindow(poiId: number, optIn: string[] = []): Window | null {
  const poi = poiById(poiId)
  const facts = db().facts.filter(f => f.poi_id === poiId && f.category === 'hours' && f.status === 'active')
  const usable = facts.filter(f => {
    if (f.constraint_grade !== 'blocked') return true
    if (poiId === 6 && f.fact_key === 'poi:6:sunrise' && optIn.includes('sunrise_special')) return true
    return false
  })
  if (!usable.length) {
    // 街区级餐饮带：继承西街「全天开放」口径（评审 v3 R5），标 reference 而非硬约束
    if (poi?.category === 'food') {
      return { open: 0, cutoff: 1440, grade: 'reference', factIds: [101], multi: false }
    }
    return null
  }
  if (poi && (poi.id === 1 || poi.id === 2)) {
    return { open: 0, cutoff: 1440, grade: 'hard', factIds: usable.map(f => f.id), multi: false }
  }
  let open = 0
  let close = 1440
  let grade: 'hard' | 'reference' = 'hard'
  for (const f of usable) {
    const v = f.answer_value as { open?: string; close?: string; depart?: string[]; end?: string; entry_cutoff?: string }
    if (v.depart && v.end) {
      open = Math.max(open, toMin(v.depart[0]))
      close = Math.min(close, toMin(v.end))
    } else if (v.open && v.close) {
      open = Math.max(open, toMin(v.open))
      close = Math.min(close, toMin(v.close))
    }
    if (f.constraint_grade === 'reference') grade = 'reference'
  }
  if (grade === 'reference') { open += REFERENCE_BUFFER; close -= REFERENCE_BUFFER }
  const explicit = usable.find(f => (f.answer_value as { entry_cutoff?: string }).entry_cutoff)
  const entryCutoff = explicit ? toMin((explicit.answer_value as { entry_cutoff: string }).entry_cutoff) : close
  return { open, cutoff: Math.max(open, entryCutoff), grade, factIds: usable.map(f => f.id), multi: usable.length > 1 }
}

interface TicketInfo { total: number; known: boolean; note: string | null; factIds: number[]; perPerson: string | null }

export function ticketFor(poiId: number, party: Slots['party']): TicketInfo {
  const d = db()
  const facts = d.facts.filter(f => f.poi_id === poiId && f.category === 'ticket' && f.status === 'active' && f.constraint_grade !== 'blocked')
  const people = party.adults + party.elders + party.children
  if (!facts.length) {
    const blocked = d.facts.find(f => f.poi_id === poiId && f.category === 'ticket')
    return { total: 0, known: false, note: blocked ? '票价暂无公开依据，请现场确认（未计入预算）' : null, factIds: blocked ? [blocked.id] : [], perPerson: null }
  }
  // 按 includes 分组；组内取 hard，无 hard 取 reference 最高值（评审 v3 R3，防预算低估）
  const groups = new Map<string, typeof facts>()
  for (const f of facts) {
    const inc = (f.answer_value as { includes?: string[] }).includes
    if (!inc) continue // includes 缺失不得进预算
    const key = JSON.stringify(inc)
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key)!.push(f)
  }
  if (!groups.size) return { total: 0, known: false, note: '票面包含项未确认，不计入预算', factIds: facts.map(f => f.id), perPerson: null }
  let best: { total: number; factIds: number[]; label: string } | null = null
  for (const [, gf] of groups) {
    const hard = gf.filter(f => f.constraint_grade === 'hard')
    const pool = hard.length ? hard : gf
    const pick = pool.reduce((a, b) => {
      const av = (a.answer_value as { adult?: number }).adult ?? 0
      const bv = (b.answer_value as { adult?: number }).adult ?? 0
      return bv > av ? b : a
    })
    const v = pick.answer_value as { adult?: number; concession?: number; raft?: number; seats?: number; unit?: string }
    let total = 0
    let label = ''
    if (v.raft && v.seats) {
      const rafts = Math.ceil(people / v.seats)
      total = v.raft * rafts
      label = `${v.raft} 元/筏 × ${rafts} 筏`
    } else {
      const adult = v.adult ?? 0
      const conc = v.concession
      total = adult * party.adults + (conc != null ? conc * party.elders : adult * party.elders)
      label = conc != null && party.elders > 0 ? `${adult} 元/成人 · ${conc} 元/优待` : `${adult} 元/人`
    }
    if (!best || total < best.total) best = { total, factIds: gf.map(f => f.id), label }
  }
  if (!best) return { total: 0, known: false, note: null, factIds: [], perPerson: null }
  const note = poiId === 3 && party.elders > 0 ? '70 岁以上不能坐冲坝竹筏，请现场确认年龄限制' : null
  return { total: best.total, known: true, note, factIds: best.factIds, perPerson: best.label }
}

/* ============ 路径 ============ */
export function legBetween(fromId: number, toId: number, opts: { preferTransit?: boolean; forceEstimate?: boolean; taxi?: boolean } = {}): TravelLeg {
  const from = poiById(fromId)
  const to = poiById(toId)
  const fromName = from?.name_zh ?? '起点'
  const toName = to?.name_zh ?? '终点'
  const table = ROUTE_MATRIX[String(fromId)]?.[String(toId)]
  const modes: ('walking' | 'transit' | 'driving')[] = opts.taxi ? ['driving'] : ['walking', 'transit', 'driving']
  let chosen: { mode: 'walking' | 'transit' | 'driving'; minutes: number; distance_m: number; estimated: boolean } | null = null
  if (table) {
    if (opts.preferTransit && table.transit) chosen = { mode: 'transit', ...table.transit }
    else {
      for (const m of modes) {
        if (table[m] && !table[m]!.estimated) { chosen = { mode: m, ...table[m]! }; break }
      }
      if (!chosen) {
        for (const m of modes) {
          if (table[m]) { chosen = { mode: m, ...table[m]! }; break }
        }
      }
    }
  }
  if (!chosen && from && to) {
    const dist = Math.round(Math.hypot((from.lat - to.lat) * 111000, (from.lng - to.lng) * 111000 * Math.cos(from.lat * Math.PI / 180)))
    const minutes = Math.max(5, Math.round((dist * 1.4) / 400))
    chosen = { mode: 'driving', minutes, distance_m: dist, estimated: true }
  }
  if (!chosen) chosen = { mode: 'driving', minutes: 30, distance_m: 10000, estimated: true }
  const estimated = chosen.estimated || !!opts.forceEstimate
  return {
    mode: chosen.mode, minutes: chosen.minutes,
    from: fromName, from_zh: fromName, to_zh: toName,
    estimated, distance_m: chosen.distance_m,
    note: estimated ? '估算路段：直线距离×1.4，请现场确认' : undefined
  }
}

function legCost(leg: TravelLeg, people: number): number {
  if (leg.mode === 'walking') return 0
  if (leg.mode === 'transit') return leg.estimated ? 10 * people : 15 * people
  return Math.ceil(((leg.distance_m ?? 8000) / 1000) * 2.5)
}

/* ============ 引文 ============ */
export function citationFor(factId: number, locale: Locale): Citation | null {
  const d = db()
  const f = d.facts.find(x => x.id === factId)
  if (!f) return null
  const src = f.source_id ? d.sources.find(s => s.id === f.source_id) : null
  const trans = QUOTE_TRANS[factId]
  let translated = f.source_quote
  let status: Citation['translation_status'] = 'pending'
  if (locale === 'zh-CN') {
    translated = f.source_quote
    status = 'reviewed'
  } else if (locale === 'th-TH') {
    translated = trans?.en.quote ?? f.source_quote
    status = trans ? 'machine' : 'pending'
  } else {
    const t = locale === 'vi-VN' ? trans?.vi : trans?.en
    translated = t?.quote ?? f.source_quote
    status = t ? 'machine' : 'pending'
  }
  return {
    fact_id: f.id, fact_key: f.fact_key,
    original_text: f.source_quote, original_lang: 'zh-CN',
    translated_text: translated, translation_status: status,
    show_original_default: locale === 'zh-CN',
    fetched_at: f.fetched_at, published_at: src?.published_at ?? null,
    url: src?.url ?? '', source_title: src?.title ?? '内部待核清单',
    publisher: src?.publisher ?? '—', locator: f.locator,
    answer_text: f.answer_text, constraint_grade: f.constraint_grade
  }
}

function answerTrans(factId: number, locale: Locale): string {
  const f = db().facts.find(x => x.id === factId)
  if (!f) return ''
  if (locale === 'zh-CN') return f.answer_text
  const t = QUOTE_TRANS[factId]
  if (locale === 'vi-VN') return t?.vi.answer ?? f.answer_text
  return t?.en.answer ?? f.answer_text
}

/* 求解期还没有 plan_json.days[n].origin，统一走全局出发地 */
function originForDay(slots: Slots, _i: number): number | undefined {
  return slots.origin?.poi_id
}

/* ============ 求解（确定性演示求解器：全排列 + 时间窗模拟） ============ */
interface SimResult { stops: Stop[]; dropped: { id: number; reason: string }[]; travelMin: number; walkMin: number; ticketCost: number; transitCost: number; endTime: number; mealCovered: boolean; spansMeal: boolean }

function simulateDay(subset: number[], slots: Slots, dayStart: number, forceEstimate: boolean, taxi: boolean, dayOriginId?: number): SimResult {
  /* 当天出发地优先：计划里 plan_json.days[n].origin 存在时，用它替代全局 request_json.origin */
  const originId = dayOriginId ?? slots.origin?.poi_id ?? 13
  let t = dayStart
  let prev = originId
  const stops: Stop[] = []
  const dropped: { id: number; reason: string }[] = []
  let travelMin = 0, walkMin = 0, ticketCost = 0, transitCost = 0
  let mealInserted = subset.includes(10)
  const spansMeal = dayStart < toMin('13:30') && dayStart + 600 > toMin('11:30')

  for (const poiId of subset) {
    const poi = poiById(poiId)
    if (!poi) continue
    const win = poiWindow(poiId, slots.opt_in)
    if (!win) { dropped.push({ id: poiId, reason: '无可用时间窗' }); continue }
    // 餐窗：进入 11:30–13:00 且未插餐 → 先插西街餐饮带
    if (spansMeal && !mealInserted && t >= toMin('11:30') && t <= toMin('13:00')) {
      const foodLeg = legBetween(prev, 10, { forceEstimate, taxi })
      const arrive = roundUp30(t + foodLeg.minutes)
      if (arrive <= toMin('13:30')) {
        stops.push(makeStop(10, arrive, 60, foodLeg, stops.length + 1, slots, forceEstimate))
        travelMin += foodLeg.minutes
        walkMin += 10
        t = arrive + 60
        prev = 10
        mealInserted = true
      }
    }
    const leg = legBetween(prev, poiId, { forceEstimate, taxi })
    let arrive = roundUp30(t + leg.minutes)
    if (arrive < win.open) arrive = roundUp30(win.open)
    const stay = poi.stay_minutes
    if (arrive + stay > win.cutoff) {
      dropped.push({ id: poiId, reason: `时间窗不足（须 ${toHHMM(win.cutoff)} 前结束游览）` })
      continue
    }
    if (arrive + stay > toMin(DAY_END)) {
      dropped.push({ id: poiId, reason: '超出当日 21:00 收尾' })
      continue
    }
    stops.push(makeStop(poiId, arrive, stay, leg, stops.length + 1, slots, forceEstimate))
    travelMin += leg.minutes
    walkMin += walkOf(poi) + (leg.mode === 'walking' ? leg.minutes : 0)
    const tk = ticketFor(poiId, slots.party)
    ticketCost += tk.total
    transitCost += legCost(leg, slots.party.adults + slots.party.elders + slots.party.children)
    t = arrive + stay
    prev = poiId
  }
  const back = legBetween(prev, originId, { forceEstimate, taxi })
  travelMin += back.minutes
  transitCost += legCost(back, slots.party.adults + slots.party.elders + slots.party.children)
  t += back.minutes
  return { stops, dropped, travelMin, walkMin, ticketCost, transitCost, endTime: t, mealCovered: mealInserted || !spansMeal, spansMeal }
}

function makeStop(poiId: number, arriveMin: number, stay: number, leg: TravelLeg | null, seq: number, slots: Slots, forceEstimate: boolean): Stop {
  const poi = poiById(poiId)!
  const win = poiWindow(poiId, slots.opt_in)
  const tk = ticketFor(poiId, slots.party)
  const factIds = new Set<number>([...(win?.factIds ?? []), ...tk.factIds])
  const taboo = db().facts.filter(f => f.poi_id === poiId && f.category === 'taboo' && f.status === 'active')
  taboo.forEach(f => factIds.add(f.id))
  const warnings: string[] = []
  if (win?.multi) warnings.push('MULTI_SOURCE')
  if (win?.grade === 'reference') warnings.push('REFERENCE_WINDOW')
  if (!tk.known && poi.category !== 'food' && poi.category !== 'market') warnings.push('TICKET_UNKNOWN')
  if (poiId === 3 && slots.party.elders > 0) warnings.push('RAFT_AGE_LIMIT')
  if (poiId === 10) warnings.push('FOOD_STREET_LEVEL')
  for (const f of db().facts.filter(f => factIds.has(f.id))) {
    if (f.valid_until && f.valid_until < todayISO()) warnings.push('FACT_EXPIRED')
  }
  const citations = [...factIds].map(id => citationFor(id, slots.locale)).filter((c): c is Citation => !!c)
  return {
    seq, poi_id: poiId,
    name_zh: poi.name_zh, name_vi: poi.name_vi, name_en: poi.name_en, name_th: poi.name_th,
    address_zh: poi.address_zh, category: poi.category,
    arrive: toHHMM(arriveMin), leave: toHHMM(arriveMin + stay),
    stay_minutes: stay, walk_minutes: walkOf(poi),
    travel: leg ? { ...leg, estimated: leg.estimated || forceEstimate } : null,
    ticket_cny: tk.total, ticket_note: tk.note, ticket_known: tk.known,
    citations, warnings: [...new Set(warnings)],
    locked: slots.must_visit.includes(poiId)
  }
}

function permutations<T>(arr: T[]): T[][] {
  if (arr.length <= 1) return [arr]
  const out: T[][] = []
  arr.forEach((x, i) => {
    const rest = [...arr.slice(0, i), ...arr.slice(i + 1)]
    for (const p of permutations(rest)) out.push([x, ...p])
  })
  return out
}

function bestOrder(subset: number[], slots: Slots, dayStart: number, forceEstimate: boolean, taxi: boolean, dayOriginId?: number): SimResult {
  let best: SimResult | null = null
  let bestScore = Infinity
  for (const perm of permutations(subset)) {
    const r = simulateDay(perm, slots, dayStart, forceEstimate, taxi, dayOriginId)
    const score = r.dropped.length * 10000 + r.travelMin + (r.mealCovered ? 0 : 300)
    if (score < bestScore) { bestScore = score; best = r }
  }
  return best!
}

export interface SolveOutcome {
  plan: Plan
  stats: SolverStats
  infeasible: null | { reason: 'budget' | 'walk'; over: number }
}

export function solve(slots: Slots, opts: { forceEstimate?: boolean; taxi?: boolean; relaxBudget?: boolean; relaxWalk?: boolean; dropIds?: number[] } = {}): SolveOutcome {
  const t0 = performance.now()
  const d = db()
  const forceEstimate = !!opts.forceEstimate || d.demoFlags.mapQuotaExhausted
  const taxi = !!opts.taxi
  const candidates = d.pois.filter(p =>
    (p.category === 'scenic' || p.category === 'market') &&
    p.status === 'active' && p.grade !== 'blocked' &&
    !opts.dropIds?.includes(p.id)
  )
  const north = candidates.filter(p => p.lat > 24.88).map(p => p.id)
  const south = candidates.filter(p => p.lat <= 24.88).map(p => p.id)
  const days = Math.max(1, Math.min(5, slots.days))
  const cap = slots.rhythm === 'relaxed' ? 5 : 8
  const walkLimit = (slots.rhythm === 'relaxed' ? 120 : 240) * (slots.party.elders > 0 ? 0.6 : 1) * (slots.strength === 'weak' ? 0.7 : 1)

  let daySubsets: number[][]
  let dayStarts: number[]
  const sunrise = slots.opt_in.includes('sunrise_special') && days >= 2
  if (days === 1) {
    const all = [...candidates].sort((a, b) => {
      const am = slots.must_visit.includes(a.id) ? 1 : 0
      const bm = slots.must_visit.includes(b.id) ? 1 : 0
      if (am !== bm) return bm - am
      return a.lat - b.lat
    }).map(p => p.id).slice(0, cap)
    daySubsets = [all]
    dayStarts = [toMin(slots.start_time)]
  } else if (sunrise) {
    daySubsets = [north.slice(0, cap), south.slice(0, cap)]
    dayStarts = [toMin('04:30'), toMin(slots.start_time)]
    for (let i = 2; i < days; i++) { daySubsets.push([]); dayStarts.push(toMin(slots.start_time)) }
  } else {
    daySubsets = [south.slice(0, cap), north.slice(0, cap)]
    dayStarts = [toMin(slots.start_time), toMin('08:30')]
    for (let i = 2; i < days; i++) { daySubsets.push([]); dayStarts.push(toMin(slots.start_time)) }
  }
  // must_visit 强制进入对应日
  for (const mid of slots.must_visit) {
    if (!candidates.some(c => c.id === mid)) continue
    const isNorth = north.includes(mid)
    const target = days >= 2 ? (isNorth ? 1 : 0) : 0
    if (!daySubsets[target].includes(mid)) daySubsets[target].push(mid)
  }
  // 体力上限裁剪：超出步行上限的日，舍弃步行贡献最大的非锁定点
  const trimmed: { id: number; reason: string }[] = []
  for (let i = 0; i < days; i++) {
    const mealWalk = dayStarts[i] < toMin('13:30') ? 10 : 0
    const sum = () => daySubsets[i].reduce((s, id) => s + walkOf(poiById(id)!), 0) + mealWalk
    while (sum() > walkLimit) {
      const removable = daySubsets[i].filter(id => !slots.must_visit.includes(id))
      if (!removable.length) break
      const victim = removable.sort((a, b) => walkOf(poiById(b)!) - walkOf(poiById(a)!))[0]
      daySubsets[i] = daySubsets[i].filter(id => id !== victim)
      trimmed.push({ id: victim, reason: `体力上限（单日步行 ≤${Math.round(walkLimit)} 分钟）` })
    }
  }

  const dayPlans: DayPlan[] = []
  const droppedAll: { id: number; reason: string }[] = [...trimmed]
  let totalCost = 0
  let totalCostMax = 0 // 预算判定口径：门票 + 交通 + 餐饮估算上限
  let maxWalk = 0
  for (let i = 0; i < days; i++) {
    const r = bestOrder(daySubsets[i], slots, dayStarts[i], forceEstimate, taxi, originForDay(slots, i))
    droppedAll.push(...r.dropped)
    const cost = r.ticketCost + r.transitCost
    const meal = mealRangeForDay(slots, r.stops.length)
    totalCost += cost
    totalCostMax += cost + meal.max
    maxWalk = Math.max(maxWalk, r.walkMin)
    const last = r.stops[r.stops.length - 1]
    dayPlans.push({
      day_index: i + 1,
      date: addDaysISO(slots.start_date, i),
      start_time: toHHMM(dayStarts[i]),
      end_time: toHHMM(r.endTime),
      walk_minutes: r.walkMin,
      cost_cny: cost,
      cost_note: costNoteOf(r.ticketCost, r.transitCost, meal),
      stops: r.stops
    })
    if (!r.mealCovered && r.spansMeal) {
      // MEAL_UNCOVERED 由校验器记录
    }
  }

  const plan: Plan = { days: dayPlans }
  const stats: SolverStats = {
    feasible: true, optimal: true,
    solve_ms: Math.round(performance.now() - t0),
    dropped: droppedAll.map(x => `${poiById(x.id)?.name_zh ?? x.id}：${x.reason}`),
    relaxations: [
      ...(opts.relaxBudget ? ['预算上限'] : []),
      ...(opts.relaxWalk || taxi ? ['体力上限（改打车）'] : []),
      ...(opts.dropIds?.length ? ['兴趣（减少站点）'] : [])
    ]
  }

  let infeasible: SolveOutcome['infeasible'] = null
  if (!opts.relaxBudget && slots.budget_cny != null && totalCostMax > slots.budget_cny) {
    infeasible = { reason: 'budget', over: totalCostMax - slots.budget_cny }
    stats.feasible = false
  }
  if (!opts.relaxWalk && !taxi && maxWalk > walkLimit) {
    infeasible = { reason: 'walk', over: Math.round(maxWalk - walkLimit) }
    stats.feasible = false
  }
  return { plan, stats, infeasible }
}

/* ============ 校验器（独立重算，不复用求解中间结果） ============ */
export function validate(plan: Plan, slots: Slots, opts: { relaxWalk?: boolean; relaxBudget?: boolean } = {}): ValidatorReport {
  const errors: ValidatorReport['errors'] = []
  const warnings: ValidatorReport['warnings'] = []
  const unverified: ValidatorReport['unverified_segments'] = []
  const referenceStops: number[] = []
  const walkLimit = (slots.rhythm === 'relaxed' ? 120 : 240) * (slots.party.elders > 0 ? 0.6 : 1) * (slots.strength === 'weak' ? 0.7 : 1)
  const stopCount = plan.days.reduce((s, d) => s + d.stops.length, 0)

  for (const day of plan.days) {
    /* 空天：没有任何站点可校验。必须记 error，否则下面各项检查零次执行、
       errors 为空会被判成"全部有官方硬依据"（与后端 checker.py 同构）。 */
    if (!day.stops.length) {
      errors.push({ code: 'EMPTY_DAY', message: `第 ${day.day_index} 天没有任何站点` })
      continue
    }
    /* 当天出发地优先，和卡片上显示的出发地保持一致 */
    const originId = day.origin?.poi_id ?? slots.origin?.poi_id ?? 13
    let prevLeave = toMin(day.start_time)
    let prevId = originId
    let walk = 0
    let cost = 0
    let spansMeal = toMin(day.start_time) < toMin('13:30') && toMin(day.end_time) > toMin('11:30')
    let hasFood = false
    for (const stop of day.stops) {
      if (stop.travel) {
        const expect = roundUp30(prevLeave + stop.travel.minutes)
        const actual = toMin(stop.arrive)
        const win = poiWindow(stop.poi_id, slots.opt_in)
        const waitAdjusted = win && actual >= win.open && expect < win.open ? roundUp30(win.open) : expect
        if (Math.abs(actual - waitAdjusted) > 1) {
          errors.push({ code: 'CHAIN_MISMATCH', message: `${stop.name_zh} 到达时刻与上一段推算不符` })
        }
        if (stop.travel.estimated) unverified.push({ from: stop.travel.from_zh, to: stop.name_zh, reason: 'estimate' })
        walk += stop.travel.mode === 'walking' ? stop.travel.minutes : 0
        cost += legCost(stop.travel, slots.party.adults + slots.party.elders + slots.party.children)
      }
      const win = poiWindow(stop.poi_id, slots.opt_in)
      if (win) {
        if (toMin(stop.arrive) < win.open) errors.push({ code: 'WINDOW_VIOLATION', message: `${stop.name_zh} 早于开放时段` })
        if (toMin(stop.leave) > win.cutoff) errors.push({ code: 'WINDOW_VIOLATION', message: `${stop.name_zh} 晚于停止入场时段` })
        if (win.grade === 'reference') referenceStops.push(stop.poi_id)
        if (win.multi) warnings.push({ code: 'MULTI_SOURCE', refs: win.factIds.map(String) })
      }
      walk += stop.walk_minutes
      cost += stop.ticket_cny
      if (stop.category === 'food') hasFood = true
      for (const fid of stop.citations.map(c => c.fact_id)) {
        const f = db().facts.find(x => x.id === fid)
        if (!f || !f.source_quote) {
          if (f && f.verified_level === 'C') warnings.push({ code: 'NO_EVIDENCE', refs: [String(fid)] })
          else errors.push({ code: 'CITATION_BROKEN', message: `引用 ${fid} 无法回跳` })
        }
        if (f?.valid_until && f.valid_until < todayISO()) warnings.push({ code: 'FACT_EXPIRED', refs: [String(fid)] })
      }
      prevLeave = toMin(stop.leave)
      prevId = stop.poi_id
    }
    const back = legBetween(prevId, originId)
    prevLeave += back.minutes
    if (!opts.relaxWalk && walk > walkLimit + 1) errors.push({ code: 'WALK_EXCEEDED', message: `第 ${day.day_index} 天步行 ${walk} 分钟超上限 ${Math.round(walkLimit)}` })
    if (spansMeal && !hasFood) warnings.push({ code: 'MEAL_UNCOVERED', refs: [] })
    if (prevLeave > toMin(DAY_END) + 30) warnings.push({ code: 'LATE_RETURN', refs: [] })
    void cost
  }
  /* 预算口径与求解一致：门票 + 交通 + 餐饮估算上限（行程级，独立重算，不复用 solve 中间值） */
  if (!opts.relaxBudget && slots.budget_cny != null) {
    const tripCost = plan.days.reduce((s, dd) => s + dd.cost_cny, 0)
    const tripMealMax = plan.days.reduce((s, dd) => s + mealRangeForDay(slots, dd.stops.length).max, 0)
    const total = tripCost + tripMealMax
    if (total > slots.budget_cny + 1) errors.push({ code: 'BUDGET_EXCEEDED', message: `总花费（含餐饮估算上限）¥${total} 超预算 ¥${slots.budget_cny}` })
  }
  for (const mid of slots.must_visit) {
    const present = plan.days.some(dd => dd.stops.some(s => s.poi_id === mid))
    if (!present && poiById(mid)?.grade !== 'blocked') errors.push({ code: 'LOCK_MISSING', message: `锁定点位 ${poiById(mid)?.name_zh ?? mid} 缺失` })
  }
  /* 整份行程一个站点都没有：比 EMPTY_DAY 更明确的一条（与后端 checker.py 同构） */
  if (plan.days.length && stopCount === 0) {
    errors.push({ code: 'EMPTY_PLAN', message: '行程没有任何站点，不能视为可行方案' })
  }
  const passed = errors.length === 0 && unverified.length === 0 && referenceStops.length === 0
  return {
    passed, verified: passed,
    errors,
    warnings: dedupeWarnings(warnings),
    unverified_segments: unverified,
    reference_based_stops: [...new Set(referenceStops)],
    stop_count: stopCount
  }
}

function dedupeWarnings(w: ValidatorReport['warnings']): ValidatorReport['warnings'] {
  const seen = new Set<string>()
  return w.filter(x => {
    const k = x.code + x.refs.join(',')
    if (seen.has(k)) return false
    seen.add(k)
    return true
  })
}

export function statusOf(report: ValidatorReport): Itinerary['status'] {
  if (report.errors.length) return 'failed'
  /* 0 站行程没有"时段"可校验：与后端 status_from_report 同一口径 */
  if (report.stop_count === 0) return 'failed'
  if (report.unverified_segments.length) return 'unverified'
  if (report.reference_based_stops.length) return 'reference_based'
  return 'validated'
}

/* ============ 解释模板（数字全部注入，不经模型） ============ */
export function explainText(plan: Plan, slots: Slots, status: Itinerary['status'], locale: Locale): string {
  const stops = plan.days.reduce((s, d) => s + d.stops.length, 0)
  const cost = plan.days.reduce((s, d) => s + d.cost_cny, 0)
  const maxWalk = Math.max(...plan.days.map(d => d.walk_minutes), 0)
  const dayLines = plan.days.map(d => {
    const names = d.stops.map(s => locale === 'zh-CN' ? s.name_zh : locale === 'vi-VN' ? s.name_vi : locale === 'th-TH' ? s.name_th : s.name_en)
    return locale === 'zh-CN' ? `第${d.day_index}天 ${names.join(' → ')}（${d.stops.length} 站）`
      : locale === 'vi-VN' ? `Ngày ${d.day_index}: ${names.join(' → ')} (${d.stops.length} điểm)`
        : `Day ${d.day_index}: ${names.join(' → ')} (${d.stops.length} stops)`
  })
  /* 0 站行程不出任何信任背书：没有任何"时段"可依据（与后端 render_explanation 同构） */
  const trust = stops === 0
    ? { zh: '当前约束下排不进任何站点，请放宽预算、步行上限或日期范围。', vi: 'Không xếp được điểm nào trong các ràng buộc hiện tại. Hãy nới ngân sách, giới hạn đi bộ hoặc khoảng ngày.', en: 'No stops could be scheduled within your constraints. Please relax the budget, the walking limit, or the date range.' }
    : status === 'validated'    ? { zh: '所有时段均有官方硬依据。', vi: 'Mọi khung giờ đều có căn cứ chính thức.', en: 'All time windows have official hard evidence.' }
    : status === 'unverified'
      ? { zh: '含估算路段，已在对应位置标注，请现场确认。', vi: 'Có đoạn ước tính, đã đánh dấu tại chỗ, hãy xác nhận tại hiện trường.', en: 'Some legs are estimates, marked inline — please verify on site.' }
      : { zh: '部分时段为多口径保守值，建议现场确认。', vi: 'Một số khung giờ là giá trị bảo thủ từ nhiều nguồn, nên xác nhận tại chỗ.', en: 'Some windows are conservative values from multiple sources — verify on site.' }
  const sep = locale === 'zh-CN' ? '；' : '; '
  if (locale === 'zh-CN') {
    return `已排好 ${plan.days.length} 天 ${stops} 站。${dayLines.join(sep)}。全程门票与交通约 ¥${cost}，单日步行最多 ${maxWalk} 分钟。${trust.zh}`
  }
  if (locale === 'vi-VN') {
    return `Đã xếp lịch ${plan.days.length} ngày, ${stops} điểm. ${dayLines.join(sep)}. Tổng vé và đi lại khoảng ¥${cost}, đi bộ nhiều nhất ${maxWalk} phút/ngày. ${trust.vi}`
  }
  return `Planned ${plan.days.length} days, ${stops} stops. ${dayLines.join(sep)}. Tickets and transport about ¥${cost}, max ${maxWalk} min walking per day. ${trust.en}`
}

/* ============ 行程持久化 ============ */
export function makeItinerary(slots: Slots, plan: Plan, stats: SolverStats, report: ValidatorReport, owner: { user_id: number | null; guest_id: string | null; conversation_id: number | null }, title?: string): Itinerary {
  const factIds = new Set<number>()
  plan.days.forEach(d => d.stops.forEach(s => s.citations.forEach(c => factIds.add(c.fact_id))))
  const itin: Itinerary = {
    id: nextId('itinerary'),
    user_id: owner.user_id, guest_id: owner.guest_id, conversation_id: owner.conversation_id,
    locale: slots.locale,
    title: title ?? defaultTitle(slots),
    request_json: JSON.parse(JSON.stringify(slots)),
    plan_json: plan,
    status: statusOf(report),
    solver_stats: stats,
    validator_report: report,
    facts_snapshot: [...factIds],
    share_token: Math.random().toString(36).slice(2, 10) + Math.random().toString(36).slice(2, 10),
    version: 1,
    created_at: new Date().toISOString()
  }
  db().itineraries.push(itin)
  persist()
  return itin
}

export function defaultTitle(slots: Slots): string {
  const o = slots.origin?.name_zh ?? '阳朔'
  return `${o}出发 · ${slots.days} 天行程`
}

/* ============ 冲突两方案 ============ */
export function conflictOptions(slots: Slots, reason: 'budget' | 'walk', over: number): { options: ConflictOption[]; reason_key: string } {
  /* 方案一：逐级舍弃贡献最大的站点，直到严格可行（体力/预算/硬约束不动） */
  const dropIds: number[] = []
  let less = solve(slots)
  for (let i = 0; i < 6 && less.infeasible; i++) {
    const stops = less.plan.days.flatMap(d => d.stops).filter(s => !s.locked && !dropIds.includes(s.poi_id))
    if (!stops.length) break
    const victim = less.infeasible.reason === 'budget'
      ? stops.sort((a, b) => b.ticket_cny - a.ticket_cny)[0]
      : stops.sort((a, b) => b.walk_minutes - a.walk_minutes)[0]
    dropIds.push(victim.poi_id)
    less = solve(slots, { dropIds })
  }
  /* 方案二：全保留，放宽预算/体力（改打车），显式标注 */
  const more = solve(slots, { taxi: true, relaxWalk: true, relaxBudget: true })
  if (less.infeasible) {
    less = solve(slots, { dropIds, relaxBudget: true, relaxWalk: true })
  }
  /* BUG-05：方案一不得把站点删空。与后端 conflict_options 的 min_stops 下限对齐——
     预算极紧时若已无站可删仍不可行，就不再给这个"0 站方案"，避免用户点出一条空行程。 */
  const minStops = Math.max(1, slots.days)
  const lessStopCount = less.plan.days.reduce((s, d) => s + d.stops.length, 0)
  const lessUsable = !less.infeasible && lessStopCount >= minStops
  const lessRelax = [
    '兴趣（减少站点）',
    ...(less.stats.relaxations.includes('预算上限') ? ['预算上限'] : []),
    ...(less.stats.relaxations.includes('体力上限（改打车）') ? ['体力上限（改打车）'] : [])
  ]
  const droppedNames = dropIds.map(id => poiById(id)?.name_zh ?? String(id))
  const moreCost = more.plan.days.reduce((s, d) => s + d.cost_cny, 0)
  /* BUG-04：文案里的 ¥{n} 必须与卡片显示的方案总价同口径。
     extra_cost 是"超出预算的金额" = 方案总价 − 预算，不能拿求解器的原始 over
     （那是未放宽前的估算，和最终方案对不上，曾出现"超 ¥1026 / 总价 ¥526"自相矛盾）。 */
  const extraCost = slots.budget_cny != null ? Math.max(0, moreCost - slots.budget_cny) : over
  const moreUsable = more.plan.days.some(d => d.stops.length > 0)
  const options: ConflictOption[] = []
  if (lessUsable) {
    options.push({
      key: 'less', title_key: 'conflict.less.title', desc_key: reason === 'budget' ? 'conflict.less.budget' : 'conflict.less.walk',
      stats: { dropped: droppedNames, relaxations: lessRelax },
      plan: less.plan
    })
  }
  if (moreUsable) {
    options.push({
      key: 'more', title_key: 'conflict.more.title', desc_key: reason === 'budget' ? 'conflict.more.budget' : 'conflict.more.walk',
      stats: { extra_cost: reason === 'budget' ? extraCost : undefined, taxi_legs: reason === 'walk' ? more.plan.days.flatMap(d => d.stops).filter(s => s.travel?.mode === 'driving').length : undefined, relaxations: reason === 'budget' ? ['预算上限'] : ['体力上限（改打车）'] },
      plan: more.plan
    })
  }
  if (!options.length) {
    /* 两套放宽都不可行：给一条无 plan 的说明项（与后端同口径），不产出空行程 */
    options.push({
      key: 'less', title_key: 'conflict.none.title', desc_key: 'conflict.none.desc',
      stats: { relaxations: [] },
      plan: { days: [], unplanned: [] } as ConflictOption['plan']
    })
  }
  return { options, reason_key: reason === 'budget' ? 'conflict.reason.budget' : 'conflict.reason.walk' }
}

/* ============ 局部重排（C2：支持天级锁定 / swap_poi / 重排整天，错误码化） ============ */
export function replanItinerary(itin: Itinerary, change: ReplanChange): { itinerary: Itinerary; diff: ReplanDiff } | { error: string } {
  const slots = itin.request_json
  const oldPlan = itin.plan_json
  const dayIdx = (change.day_index ?? 1) - 1
  const day = oldPlan.days[dayIdx]
  if (!day) return { error: 'INVALID_DAY' }
  /* 当天出发地（用户自填）优先于全局出发地 */
  const dayOrigin = day.origin?.poi_id ?? slots.origin?.poi_id ?? 13
  const before = JSON.parse(JSON.stringify(oldPlan)) as Plan
  let noteKey: 'add' | 'remove' | 'lock' | 'unlock' | 'lock_day' | 'unlock_day' | 'swap' = 'add'
  let poiName = poiById(change.poi_id ?? -1)?.name_zh ?? ''

  /* 锁定天：任何增删换都被拒（业务错误码 LOCKED_DAY_CONFLICT，per-point 锁定/解锁仍允许） */
  if (day.locked_day && (change.type === 'add_poi' || change.type === 'remove_poi' || change.type === 'swap_poi')) {
    return { error: 'LOCKED_DAY_CONFLICT' }
  }

  if (change.type === 'lock_day') {
    day.locked_day = true
    noteKey = 'lock_day'
  } else if (change.type === 'unlock_day') {
    day.locked_day = false
    noteKey = 'unlock_day'
  } else if (change.type === 'lock' || change.type === 'unlock') {
    if (change.poi_id == null) return { error: 'STOP_NOT_FOUND' }
    const stop = day.stops.find(s => s.poi_id === change.poi_id)
    if (!stop) return { error: 'STOP_NOT_FOUND' }
    stop.locked = change.type === 'lock'
    if (change.type === 'lock' && !slots.must_visit.includes(change.poi_id)) slots.must_visit.push(change.poi_id)
    if (change.type === 'unlock') slots.must_visit = slots.must_visit.filter(x => x !== change.poi_id)
    noteKey = change.type
  } else if (change.type === 'remove_poi') {
    if (change.poi_id == null) return { error: 'STOP_NOT_FOUND' }
    const i = day.stops.findIndex(s => s.poi_id === change.poi_id)
    if (i < 0) return { error: 'STOP_NOT_FOUND' }
    poiName = day.stops[i].name_zh
    day.stops.splice(i, 1)
    retimeDay(day, slots, dayOrigin)
    noteKey = 'remove'
  } else if (change.type === 'swap_poi') {
    if (change.poi_id == null || change.replacement_poi_id == null) return { error: 'SWAP_POI_NOT_FOUND' }
    const removedId = change.poi_id
    const replacementId = change.replacement_poi_id
    const fromStop = day.stops.find(s => s.poi_id === removedId)
    if (!fromStop) return { error: 'STOP_NOT_FOUND' }
    const rep = poiById(replacementId)
    if (!rep) return { error: 'SWAP_POI_NOT_FOUND' }
    if (rep.grade === 'blocked') return { error: 'POI_BLOCKED' }
    if (oldPlan.days.some(dd => dd.stops.some(s => s.poi_id === replacementId))) return { error: 'POI_EXISTS' }
    const win = poiWindow(replacementId, slots.opt_in)
    if (!win) return { error: 'NO_WINDOW' }
    const ids = day.stops.map(s => (s.poi_id === removedId ? replacementId : s.poi_id)).filter((id): id is number => id != null)
    const r = simulateDay(ids, slots, toMin(day.start_time), false, false, dayOrigin)
    if (r.dropped.length || !r.stops.some(s => s.poi_id === replacementId)) return { error: 'NO_FIT' }
    poiName = `「${fromStop.name_zh}」→「${rep.name_zh}」`
    day.stops = r.stops
    day.walk_minutes = r.walkMin
    day.cost_cny = r.ticketCost + r.transitCost
    day.cost_note = costNoteOf(r.ticketCost, r.transitCost, mealRangeForDay(slots, r.stops.length))
    day.end_time = toHHMM(r.endTime)
    noteKey = 'swap'
  } else {
    const poi = poiById(change.poi_id ?? -1)
    if (!poi) return { error: 'POI_NOT_FOUND' }
    if (poi.grade === 'blocked') return { error: 'POI_BLOCKED' }
    if (oldPlan.days.some(dd => dd.stops.some(s => s.poi_id === change.poi_id))) return { error: 'POI_EXISTS' }
    poiName = poi.name_zh
    const win = poiWindow(change.poi_id!, slots.opt_in)
    if (!win) return { error: 'NO_WINDOW' }
    // 找插入位：模拟每个位置，取可行且绕行最少
    let bestSeq = -1
    let bestDetour = Infinity
    for (let pos = 0; pos <= day.stops.length; pos++) {
      const trial = JSON.parse(JSON.stringify(day)) as DayPlan
      const ids = trial.stops.map(s => s.poi_id)
      ids.splice(pos, 0, change.poi_id!)
      const r = simulateDay(ids, slots, toMin(trial.start_time), false, false, dayOrigin)
      if (r.stops.some(s => s.poi_id === change.poi_id) && r.dropped.length === 0) {
        const detour = r.travelMin
        if (detour < bestDetour) { bestDetour = detour; bestSeq = pos }
      }
    }
    if (bestSeq < 0) return { error: 'NO_FIT' }
    const ids = day.stops.map(s => s.poi_id)
    ids.splice(bestSeq, 0, change.poi_id!)
    const r = simulateDay(ids, slots, toMin(day.start_time), false, false, dayOrigin)
    day.stops = r.stops
    day.walk_minutes = r.walkMin
    day.cost_cny = r.ticketCost + r.transitCost
    day.end_time = toHHMM(r.endTime)
    noteKey = 'add'
  }

  // 重新编号 + 校验
  oldPlan.days.forEach(dd => dd.stops.forEach((s, i) => { s.seq = i + 1 }))
  const report = validate(oldPlan, slots)
  if (report.errors.length) return { error: 'INFEASIBLE' }
  itin.plan_json = oldPlan
  itin.validator_report = report
  itin.status = statusOf(report)
  itin.version += 1
  itin.request_json = slots
  const factIds = new Set<number>()
  oldPlan.days.forEach(d => d.stops.forEach(s => s.citations.forEach(c => factIds.add(c.fact_id))))
  itin.facts_snapshot = [...factIds]
  persist()

  // diff 统计
  const oldStops = before.days.flatMap(d => d.stops.map(s => ({ ...s, day: d.day_index })))
  const newStops = oldPlan.days.flatMap(d => d.stops.map(s => ({ ...s, day: d.day_index })))
  let changed = 0
  const newById = new Map(newStops.map(s => [s.poi_id, s]))
  for (const os of oldStops) {
    const ns = newById.get(os.poi_id)
    if (!ns || ns.arrive !== os.arrive || ns.leave !== os.leave || ns.day !== os.day || ns.seq !== os.seq) changed++
  }
  const added = newStops.filter(s => !oldStops.some(o => o.poi_id === s.poi_id)).length
  const removed = oldStops.filter(s => !newById.has(s.poi_id)).length
  const total = oldStops.length
  const changedTotal = changed + added + removed
  const unaffected = oldStops.filter(os => {
    const ns = newById.get(os.poi_id)
    return ns && ns.arrive === os.arrive && ns.leave === os.leave && ns.day === os.day
  })
  const stability = unaffected.length ? unaffected.length / Math.max(1, oldStops.length - removed) : 1
  const diff: ReplanDiff = {
    changed_stops: changedTotal,
    unchanged_stops: Math.max(0, newStops.length - changedTotal),
    total_stops: newStops.length,
    changed_ratio: total ? changedTotal / total : 0,
    unaffected_field_stability: Math.round(stability * 100) / 100,
    note: {
      'zh-CN': replanNote(noteKey, poiName, dayIdx + 1, 'zh-CN'),
      'vi-VN': replanNote(noteKey, poiName, dayIdx + 1, 'vi-VN'),
      en: replanNote(noteKey, poiName, dayIdx + 1, 'en'),
      'th-TH': replanNote(noteKey, poiName, dayIdx + 1, 'en')
    }
  }
  return { itinerary: itin, diff }
}

function retimeDay(day: DayPlan, slots: Slots, dayOriginId?: number) {
  const ids = day.stops.map(s => s.poi_id)
  const r = simulateDay(ids, slots, toMin(day.start_time), false, false, dayOriginId)
  day.stops = r.stops
  day.walk_minutes = r.walkMin
  day.cost_cny = r.ticketCost + r.transitCost
  day.end_time = toHHMM(r.endTime)
}

/* ============ 本地行程编辑（出发地 / 排序 / 移动 / 移出） ============
   这些操作只改本地行程数据，不跑求解器、不改校验报告：
   - 出发地写在 plan_json.days[n].origin（新字段）
   - 「移出当天」的点位进 plan_json.unplanned（新字段）
   改完按给定顺序就地重算时刻，保证卡片顺序与 arrive/leave 一致。 */
export function dayOriginPoiId(itin: Itinerary, day: DayPlan): number {
  return day.origin?.poi_id ?? itin.request_json.origin?.poi_id ?? 13
}

function retimeDayInOrder(day: DayPlan, slots: Slots, originId: number) {
  const people = slots.party.adults + slots.party.elders + slots.party.children
  let t = toMin(day.start_time)
  let prev = originId
  let walk = 0
  let ticket = 0
  let transit = 0
  day.stops.forEach((s, i) => {
    const leg = legBetween(prev, s.poi_id)
    let arrive = roundUp30(t + leg.minutes)
    const win = poiWindow(s.poi_id, slots.opt_in)
    if (win && arrive < win.open) arrive = roundUp30(win.open)
    s.seq = i + 1
    s.travel = { ...leg }
    s.arrive = toHHMM(arrive)
    s.leave = toHHMM(arrive + s.stay_minutes)
    t = arrive + s.stay_minutes
    prev = s.poi_id
    walk += s.walk_minutes + (leg.mode === 'walking' ? leg.minutes : 0)
    ticket += s.ticket_cny
    transit += legCost(leg, people)
  })
  const back = legBetween(prev, originId)
  day.walk_minutes = walk
  day.cost_cny = ticket + transit
  day.cost_note = costNoteOf(ticket, transit, mealRangeForDay(slots, day.stops.length))
  day.end_time = toHHMM(t + back.minutes)
}

export function setDayOrigin(itin: Itinerary, dayIndex: number, origin: DayOrigin | null): Itinerary {
  const day = itin.plan_json.days[dayIndex - 1]
  if (!day) return itin
  if (origin) day.origin = { ...origin }
  else delete day.origin
  retimeDayInOrder(day, itin.request_json, dayOriginPoiId(itin, day))
  persist()
  return itin
}

/* 同一天内排序 + 跨天移动：toIndex 省略时追加到目标天末尾 */
export function moveStopLocal(itin: Itinerary, fromDayIndex: number, poiId: number, toDayIndex: number, toIndex?: number): Itinerary {
  const days = itin.plan_json.days
  const from = days[fromDayIndex - 1]
  const to = days[toDayIndex - 1]
  if (!from || !to) return itin
  const at = from.stops.findIndex(s => s.poi_id === poiId)
  if (at < 0) return itin
  const [stop] = from.stops.splice(at, 1)
  const insert = Math.max(0, Math.min(toIndex ?? to.stops.length, to.stops.length))
  to.stops.splice(insert, 0, stop)
  retimeDayInOrder(from, itin.request_json, dayOriginPoiId(itin, from))
  if (to !== from) retimeDayInOrder(to, itin.request_json, dayOriginPoiId(itin, to))
  persist()
  return itin
}

/* 移出当天：从当天移除并存入 unplanned，仍可用于其它天 */
export function removeStopToUnplanned(itin: Itinerary, dayIndex: number, poiId: number): Itinerary {
  const day = itin.plan_json.days[dayIndex - 1]
  if (!day) return itin
  const at = day.stops.findIndex(s => s.poi_id === poiId)
  if (at < 0) return itin
  const [stop] = day.stops.splice(at, 1)
  const pool = itin.plan_json.unplanned ?? (itin.plan_json.unplanned = [])
  if (!pool.some(s => s.poi_id === poiId)) pool.push(stop)
  retimeDayInOrder(day, itin.request_json, dayOriginPoiId(itin, day))
  persist()
  return itin
}

/* 删除：从行程里彻底去掉（本地数据，不跑求解器） */
export function deleteStopLocal(itin: Itinerary, dayIndex: number, poiId: number): Itinerary {
  const day = itin.plan_json.days[dayIndex - 1]
  if (!day) return itin
  const at = day.stops.findIndex(s => s.poi_id === poiId)
  if (at < 0) return itin
  day.stops.splice(at, 1)
  if (itin.plan_json.unplanned) itin.plan_json.unplanned = itin.plan_json.unplanned.filter(s => s.poi_id !== poiId)
  retimeDayInOrder(day, itin.request_json, dayOriginPoiId(itin, day))
  persist()
  return itin
}

/* 重新排入行程的点位从「未安排」池里清掉 */
export function clearUnplanned(itin: Itinerary, poiId: number): Itinerary {
  if (itin.plan_json.unplanned) itin.plan_json.unplanned = itin.plan_json.unplanned.filter(s => s.poi_id !== poiId)
  persist()
  return itin
}

type ReplanNoteKind = 'add' | 'remove' | 'lock' | 'unlock' | 'lock_day' | 'unlock_day' | 'swap'
function replanNote(kind: ReplanNoteKind, poi: string, day: number, locale: Locale): string {
  if (locale === 'zh-CN') {
    if (kind === 'add') return `加了「${poi}」，第 ${day} 天后续时刻已顺延，其余天未动。`
    if (kind === 'remove') return `去掉「${poi}」后，第 ${day} 天已重新计时，其余天保持不变。`
    if (kind === 'lock') return `已锁定「${poi}」，之后重排它的位置不动。`
    if (kind === 'unlock') return `已解锁「${poi}」，重排时它可以移动。`
    if (kind === 'lock_day') return `已锁定第 ${day} 天，之后重排整天保持不动。`
    if (kind === 'unlock_day') return `已解锁第 ${day} 天，之后可以调整。`
    return `第 ${day} 天已把${poi}替换，后续时刻已重新计时。`
  }
  if (locale === 'vi-VN') {
    if (kind === 'add') return `Đã thêm "${poi}", giờ các điểm sau trong ngày ${day} đã dời lại, các ngày khác giữ nguyên.`
    if (kind === 'remove') return `Đã bỏ "${poi}", ngày ${day} đã tính lại giờ, các ngày khác giữ nguyên.`
    if (kind === 'lock') return `Đã khóa "${poi}", vị trí sẽ cố định khi xếp lại.`
    if (kind === 'unlock') return `Đã mở khóa "${poi}", có thể di chuyển khi xếp lại.`
    if (kind === 'lock_day') return `Đã khóa ngày ${day}, cả ngày sẽ giữ nguyên khi xếp lại.`
    if (kind === 'unlock_day') return `Đã mở khóa ngày ${day}, có thể chỉnh sửa lại.`
    return `Ngày ${day} đã thay ${poi} — các giờ sau được tính lại.`
  }
  if (kind === 'add') return `Added "${poi}" — later times on day ${day} shifted; other days untouched.`
  if (kind === 'remove') return `Removed "${poi}" — day ${day} retimed; other days unchanged.`
  if (kind === 'lock') return `Locked "${poi}" — its position stays fixed on replans.`
  if (kind === 'unlock') return `Unlocked "${poi}" — it may move on replans.`
  if (kind === 'lock_day') return `Locked day ${day} — it will stay unchanged on replans.`
  if (kind === 'unlock_day') return `Unlocked day ${day} — it can be changed again.`
  return `Day ${day}: swapped ${poi} — later times retimed.`
}

/* ============ 示例行程（首页免登录可看） ============ */
function sampleStayOrigin(): DayOrigin {
  return {
    name: '阳朔县城（酒店）',
    address: '桂林市阳朔县阳朔镇',
    kind: 'stay',
    located: false,
    lat: 24.776,
    lng: 110.494,
    poi_id: 13
  }
}

export function ensureSampleItinerary(): Itinerary {
  const d = db()
  const found = d.itineraries.find(i => i.share_token === 'demo-sample')
  if (found) {
    /* 老设备里已存在的示例行程不会重新生成：只做一次迁移补上住宿出发地。
       标记保证用户之后主动删除出发地不会被再次写回。 */
    if (!found.sample_origin_seeded) {
      if (found.plan_json.days[0] && !found.plan_json.days[0].origin) {
        found.plan_json.days[0].origin = sampleStayOrigin()
      }
      found.sample_origin_seeded = true
      persist()
    }
    return found
  }
  const slots: Slots = {
    ...defaultSlots('zh-CN'),
    days: 2,
    origin: { name: '阳朔县城（酒店）', name_zh: '阳朔县城（酒店）', lat: 24.776, lng: 110.494, poi_id: 13 },
    party: { adults: 2, elders: 0, children: 0 },
    budget_cny: null,
    interests: ['nature', 'local_food'],
    start_date: todayISO()
  }
  const out = solve(slots)
  /* 示例行程第一天从住处出发：酒店名只是地点文案（plan_json.days[0].origin），
     没有价格、房型、可订状态，也没有任何预订入口。第二天留空，展示「未设置出发地」态。 */
  out.plan.days[0].origin = sampleStayOrigin()
  const report = validate(out.plan, slots)
  const itin = makeItinerary(slots, out.plan, out.stats, report, { user_id: null, guest_id: null, conversation_id: null }, '示例行程 · 阳朔两天一晚')
  itin.share_token = 'demo-sample'
  itin.sample_origin_seeded = true
  persist()
  return itin
}

export { ORIGIN_CANDIDATES }