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

/* 景区名的机翻译文常把行政区划前缀（"广西壮族自治区××市××县"）逐字带上，
   导致名称过长、列表两行被撑满、详情标题被裁。显示层按「自治区 → 城市 → 区县」
   逐段精确裁除，只保留景区名本身；任何一段裁不动就保留原文，不猜、不截断。 */
const REGION_PREFIX: Record<FieldLocale, string> = {
  en: 'Guangxi Zhuang Autonomous Region',
  vi: 'Khu tự trị dân tộc Choang Quảng Tây',
  th: 'เขตปกครองตนเองกว่างซีจ้วง',
}

const districtTranslations: Record<FieldLocale, string[]> = {
  en: Object.values(districts).map(item => item.en),
  vi: Object.values(districts).map(item => item.vi),
  th: Object.values(districts).map(item => item.th),
}

function stripAdminPrefix(text: string, target: FieldLocale): string {
  let rest = text
  const region = REGION_PREFIX[target]
  const hadRegion = Boolean(region && rest.startsWith(region))
  if (hadRegion) {
    rest = rest.slice(region!.length).replace(/^[\s,，]+/, '')
    // 自治区后紧跟城市名（行政前缀，机翻格式稳定），直接裁掉；兼容"自治区, 城市, 区县"的逗号变体
    const cityEnd = rest.indexOf(' ')
    if (cityEnd > 0) rest = rest.slice(cityEnd + 1).replace(/^[\s,，]+/, '')
  }
  const districtsOf = districtTranslations[target]
  const longestPrefix = (candidate: string) => candidate && rest.startsWith(candidate)
  let best = districtsOf.filter(longestPrefix).sort((a, b) => b.length - a.length)[0] ?? ''
  if (best) {
    rest = rest.slice(best.length).replace(/^[\s,，]+/, '')
  } else if (!hadRegion) {
    // 无自治区前缀时，尝试「城市 + 区县」形态；匹配不到就不动，避免误伤名称
    const cityEnd = rest.indexOf(' ')
    if (cityEnd > 0) {
      const afterCity = rest.slice(cityEnd + 1).replace(/^[\s,，]+/, '')
      const best2 = districtsOf.filter(c => c && afterCity.startsWith(c)).sort((a, b) => b.length - a.length)[0] ?? ''
      if (best2) rest = afterCity.slice(best2.length).replace(/^[\s,，]+/, '')
    }
  }
  return rest.trim() || text
}

export function scenicName(id: string, locale: Locale, fallback: string): string {
  const target = fieldLocale(locale)
  if (!target) return fallback
  const translated = names[id]?.[target]
  if (!translated) return fallback
  return stripAdminPrefix(translated, target)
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
