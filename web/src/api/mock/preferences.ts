import type { Locale, Slots } from '../types'
import { deviceId, getSession } from '../client'
import { db, persist } from './db'
import { clearMemory } from './footprints'

export interface TravelPreferences {
  locale: Locale
  rhythm: 'relaxed' | 'intensive'
  /* 「无」统一用空数组表达，不再有 'none' 值 */
  companions: Array<'elders' | 'children'>
  budget: 'economy' | 'comfort' | 'unlimited'
  diet: Array<'halal' | 'vegetarian' | 'no_spicy'>
  strength: 'normal' | 'weak'
}

/* 预算档 → 每人每天金额（元/人/天）；unlimited 不设上限 */
export const BUDGET_PER_DAY_CNY: Record<TravelPreferences['budget'], number | null> = { economy: 300, comfort: 600, unlimited: null }

const PREFIX = 'zhiyou.v1.preferences.'
const MIGRATED_PREFIX = 'zhiyou.v1.preferences.migrated.'

export function defaultPreferences(locale: Locale): TravelPreferences {
  return { locale, rhythm: 'relaxed', companions: [], budget: 'unlimited', diet: [], strength: 'normal' }
}

function scope() {
  const session = getSession()
  return session ? `user.${session.user.id}` : `device.${deviceId()}`
}

export function loadPreferences(locale: Locale): TravelPreferences {
  try {
    const raw = localStorage.getItem(PREFIX + scope())
    if (!raw) return defaultPreferences(locale)
    const parsed = JSON.parse(raw) as Partial<TravelPreferences>
    /* 兼容旧数据：剔除历史 'none' 值，「无」只保留空数组一种表达 */
    parsed.companions = ((parsed.companions ?? []) as string[]).filter(item => item !== 'none') as TravelPreferences['companions']
    parsed.diet = ((parsed.diet ?? []) as string[]).filter(item => item !== 'none') as TravelPreferences['diet']
    return { ...defaultPreferences(locale), ...parsed }
  } catch {
    return defaultPreferences(locale)
  }
}

export function savePreferences(prefs: TravelPreferences) {
  try { localStorage.setItem(PREFIX + scope(), JSON.stringify(prefs)) } catch { /* ignore */ }
  const session = getSession()
  if (session && session.user.memory_enabled) {
    db().prefs[String(session.user.id)] = {
      rhythm: prefs.rhythm,
      diet: [...prefs.diet],
      at: Date.now()
    }
    persist()
  }
}

export function clearPreferences() {
  try { localStorage.removeItem(PREFIX + scope()) } catch { /* ignore */ }
  const session = getSession()
  if (session) delete db().prefs[String(session.user.id)]
  persist()
}

/* 首次登录迁移：device.<id> 偏好合并到 user.<id>（账号已有值不覆盖），只做一次；不清除设备数据 */
export function migrateDevicePreferences(userId: number | string, locale: Locale): boolean {
  try {
    const flagKey = MIGRATED_PREFIX + userId
    if (localStorage.getItem(flagKey)) return false
    localStorage.setItem(flagKey, '1')
    const deviceRaw = localStorage.getItem(`${PREFIX}device.${deviceId()}`)
    if (!deviceRaw) return false
    const devicePrefs = JSON.parse(deviceRaw) as Partial<TravelPreferences>
    const userRaw = localStorage.getItem(`${PREFIX}user.${userId}`)
    const userPrefs = userRaw ? JSON.parse(userRaw) as Partial<TravelPreferences> : {}
    /* 账号已有值优先，device 值只填空缺；locale 一律跟随账号当前语言 */
    const merged = { ...devicePrefs, ...userPrefs, locale }
    let mergedAny = false
    for (const key of Object.keys(devicePrefs) as Array<keyof TravelPreferences>) {
      if (userPrefs[key] === undefined) mergedAny = true
    }
    if (!mergedAny) return false
    localStorage.setItem(`${PREFIX}user.${userId}`, JSON.stringify(merged))
    return true
  } catch {
    return false
  }
}

/* 把已保存偏好映射为会话槽位（创建会话时调用一次，对话中口头修改会覆盖预置）：
   rhythm→slots.rhythm、diet→slots.diet、companions→party.elders/children、
   budget→budget_cny（每人每天 × 天数 × 人数，锚点记入 budget_per_day_cny）、strength:'weak'→步行上限系数 */
export function injectPreferences(slots: Slots): Slots {
  const session = getSession()
  if (session && !session.user.memory_enabled) return slots
  const saved = loadPreferences(slots.locale)
  slots.rhythm = saved.rhythm
  const diet = (saved.diet as string[]).filter(item => item !== 'none')
  if (diet.length) slots.diet = diet
  if (saved.companions.includes('elders')) slots.party.elders = Math.max(1, slots.party.elders)
  if (saved.companions.includes('children')) slots.party.children = Math.max(1, slots.party.children)
  const perDay = BUDGET_PER_DAY_CNY[saved.budget]
  if (perDay != null) {
    const heads = slots.party.adults + slots.party.elders + slots.party.children
    slots.budget_per_day_cny = perDay
    slots.budget_cny = perDay * slots.days * heads
  }
  if (saved.strength === 'weak') slots.strength = 'weak'
  return slots
}

export function clearAccountMemory() {
  clearMemory()
  for (const storage of [localStorage, sessionStorage]) {
    const keys: string[] = []
    for (let i = 0; i < storage.length; i += 1) keys.push(storage.key(i) ?? '')
    for (const item of keys) {
      if (/zhiyou\.v1\.(summary|memory)/.test(item)) storage.removeItem(item)
    }
  }
}
