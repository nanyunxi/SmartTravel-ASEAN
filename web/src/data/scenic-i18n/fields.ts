import type { Locale } from '../../api/types'
import namesFile from './names.json'
import addressesFile from './addresses.json'
import factsFile from './facts.json'
import sourcesFile from './sources.json'
import districtsFile from './districts.json'

type Tri = { en: string; vi: string; th: string }
type FieldLocale = keyof Tri

type FactEntry = {
  openHours?: Tri
  ticket?: Tri
}

const names = namesFile.items as Record<string, Tri>
const addresses = addressesFile.items as Record<string, Tri>
const facts = factsFile.items as Record<string, FactEntry>
const sources = sourcesFile.items as Record<string, Tri>
const districts = districtsFile.items as Record<string, Tri>

function fieldLocale(locale: Locale): FieldLocale | null {
  if (locale === 'en') return 'en'
  if (locale === 'vi-VN') return 'vi'
  if (locale === 'th-TH') return 'th'
  return null
}

function pick(map: Record<string, Tri>, key: string, locale: Locale, fallback: string): string {
  const target = fieldLocale(locale)
  if (!target) return fallback
  return map[key]?.[target] || fallback
}

export function scenicName(id: string, locale: Locale, fallback: string): string {
  return pick(names, id, locale, fallback)
}

export function scenicAddress(id: string, locale: Locale, fallback: string): string {
  return pick(addresses, id, locale, fallback)
}

export function scenicOpenHours(id: string, locale: Locale, fallback: string): string {
  const target = fieldLocale(locale)
  if (!target) return fallback
  return facts[id]?.openHours?.[target] || fallback
}

export function scenicTicket(id: string, locale: Locale, fallback: string): string {
  const target = fieldLocale(locale)
  if (!target) return fallback
  return facts[id]?.ticket?.[target] || fallback
}

/** 官方来源名：无译文时保留中文原名，避免引用失真 */
export function sourceLabel(zh: string, locale: Locale): string {
  return pick(sources, zh, locale, zh)
}

export function districtLabel(locale: Locale, cityKey: string, zh: string, fallback?: string): string {
  // 中文环境的正确译名就是 zh 本身；fallback（数据里的 en 字段）只用于非中文语言缺词时兜底
  if (locale === 'zh-CN') return zh
  return pick(districts, `${cityKey}|${zh}`, locale, fallback ?? zh)
}
