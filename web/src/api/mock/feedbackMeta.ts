import { db, persist } from './db'

export interface FeedbackMeta {
  reviewed_at?: string
  review_note?: string
}

const KEY = 'zhiyou.v1.feedbackMeta'
const SEED_META: Record<string, FeedbackMeta> = {
  '2': { reviewed_at: '2026-11-25T09:30:00+08:00', review_note: '已按现场信息更新' },
  '3': { reviewed_at: '2026-11-24T16:00:00+08:00', review_note: '暂无权威来源，暂不采纳' }
}

function read(): Record<string, FeedbackMeta> {
  try { return { ...SEED_META, ...JSON.parse(localStorage.getItem(KEY) ?? '{}') } } catch { return { ...SEED_META } }
}

function write(meta: Record<string, FeedbackMeta>) {
  try { localStorage.setItem(KEY, JSON.stringify(meta)) } catch { /* ignore */ }
}

export function feedbackMeta(id: number): FeedbackMeta {
  return read()[String(id)] ?? {}
}

export function ensureFeedbackDemo() {
  if (localStorage.getItem(`${KEY}.demoReady`)) return
  const pending = db().feedback.find(item => item.id === 2)
  const rejected = db().feedback.find(item => item.id === 3)
  if (pending) {
    pending.user_id = 2
    pending.status = 'accepted'
    pending.reviewed_by = 1
  }
  if (rejected) {
    rejected.user_id = 2
    rejected.status = 'rejected'
    rejected.reviewed_by = 1
    rejected.note = '暂无权威来源，暂不采纳'
  }
  persist()
  write(read())
  try { localStorage.setItem(`${KEY}.demoReady`, '1') } catch { /* ignore */ }
}
