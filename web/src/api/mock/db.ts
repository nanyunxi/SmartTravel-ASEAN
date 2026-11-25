import type { Conversation, EvalRun, FactRecord, FactSource, Feedback, ImportBatch, Itinerary, Poi, Segment, TimelineNode, User, ChatMessage } from '../types'
import { SEED_EVAL_CASES, SEED_FACTS, SEED_POIS, SEED_SOURCES, SEED_USERS } from './seed'

const NS = 'zhiyou.v1.'
const SEED_VERSION = '2026-11-25.5'

interface DbShape {
  users: (User & { password: string })[]
  pois: Poi[]
  sources: FactSource[]
  facts: FactRecord[]
  itineraries: Itinerary[]
  conversations: Conversation[]
  messages: ChatMessage[]
  segments: Segment[]
  timeline: TimelineNode[]
  feedback: Feedback[]
  imports: ImportBatch[]
  evalRuns: EvalRun[]
  seq: Record<string, number>
  anonQuota: Record<string, number>
  demoFlags: { mapQuotaExhausted: boolean; llmTimeout: boolean }
}

let cache: DbShape | null = null

function freshDb(): DbShape {
  return {
    users: JSON.parse(JSON.stringify(SEED_USERS)),
    pois: JSON.parse(JSON.stringify(SEED_POIS)),
    sources: JSON.parse(JSON.stringify(SEED_SOURCES)),
    facts: JSON.parse(JSON.stringify(SEED_FACTS)),
    itineraries: [],
    conversations: [],
    messages: [],
    segments: [],
    timeline: [],
    feedback: [
      { id: 1, fact_id: 203, itinerary_id: null, user_id: 2, kind: 'wrong', user_value: '208 → 现场窗口 260', note: 'OTA 价与窗口价不一致，建议预算按 260', status: 'pending', created_at: '2026-11-24T10:20:00+08:00' },
      { id: 2, fact_id: 115, itinerary_id: null, user_id: 3, kind: 'onsite_answer', user_value: '电话确认：正常营业', note: '2026-11-24 致电 0773-8822949，前台答复正常营业', status: 'pending', created_at: '2026-11-24T15:42:00+08:00' }
    ],
    imports: [],
    evalRuns: [],
    seq: { user: 100, itinerary: 1000, conversation: 50, message: 500, segment: 10, timeline: 10, feedback: 10, import: 10, eval: 10, fact: 300 },
    anonQuota: {},
    demoFlags: { mapQuotaExhausted: false, llmTimeout: false }
  }
}

export function db(): DbShape {
  if (cache) return cache
  try {
    const ver = localStorage.getItem(NS + 'seedver')
    const raw = localStorage.getItem(NS + 'db')
    if (raw && ver === SEED_VERSION) {
      cache = JSON.parse(raw) as DbShape
      return cache
    }
  } catch { /* 损坏则重建 */ }
  cache = freshDb()
  persist()
  localStorage.setItem(NS + 'seedver', SEED_VERSION)
  return cache
}

export function persist() {
  if (!cache) return
  try {
    localStorage.setItem(NS + 'db', JSON.stringify(cache))
  } catch { /* 存储满时静默，内存态仍可用 */ }
}

export function nextId(kind: string): number {
  const d = db()
  d.seq[kind] = (d.seq[kind] || 1000) + 1
  return d.seq[kind]
}

export function resetDb() {
  cache = freshDb()
  persist()
}

/* 会话短期上下文（游客） */
export function getGuestCtx(deviceId: string): Conversation | null {
  try {
    const raw = localStorage.getItem(NS + 'guestctx.' + deviceId)
    return raw ? (JSON.parse(raw) as Conversation) : null
  } catch { return null }
}
export function setGuestCtx(deviceId: string, ctx: Conversation) {
  try { localStorage.setItem(NS + 'guestctx.' + deviceId, JSON.stringify(ctx)) } catch { /* ignore */ }
}

export const EVAL_CASES = SEED_EVAL_CASES