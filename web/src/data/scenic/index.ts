import guilin from './guilin.json'
import nanning from './nanning.json'
import liuzhou from './liuzhou.json'
import wuzhou from './wuzhou.json'
import beihai from './beihai.json'
import fangchenggang from './fangchenggang.json'
import qinzhou from './qinzhou.json'
import guigang from './guigang.json'
import yulin from './yulin.json'
import baise from './baise.json'
import hezhou from './hezhou.json'
import hechi from './hechi.json'
import laibin from './laibin.json'
import chongzuo from './chongzuo.json'
import { findDestination } from '../destinations'

export type ScenicLevel = '5A' | '4A' | '3A' | '2A' | '未评级' | '未知'
export type ScenicRecord = {
  city: string
  district: string
  name: string
  level: ScenicLevel
  category: string
  address: string
  open_hours: string
  ticket: string
  source_name: string
  source_url: string
  confidence: string
  note: string
}

export const scenicByCity: Record<string, ScenicRecord[]> = {
  guilin: guilin as ScenicRecord[],
  nanning: nanning as ScenicRecord[],
  liuzhou: liuzhou as ScenicRecord[],
  wuzhou: wuzhou as ScenicRecord[],
  beihai: beihai as ScenicRecord[],
  fangchenggang: fangchenggang as ScenicRecord[],
  qinzhou: qinzhou as ScenicRecord[],
  guigang: guigang as ScenicRecord[],
  yulin: yulin as ScenicRecord[],
  baise: baise as ScenicRecord[],
  hezhou: hezhou as ScenicRecord[],
  hechi: hechi as ScenicRecord[],
  laibin: laibin as ScenicRecord[],
  chongzuo: chongzuo as ScenicRecord[]
}

export const allScenicRecords = Object.values(scenicByCity).flat()

// 同一景区跨区重复时保留台账首次出现记录，其 district 即主属区。
export function dedupeScenicRecords(records: ScenicRecord[]) {
  const seen = new Set<string>()
  return records.filter(record => {
    const normalizedName = record.name.trim().replace(/\s+/g, '').replace(/[·・]/g, '')
    const key = `${record.city}\u0000${normalizedName}`
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

const cityKeyByChinese: Record<string, string> = {
  桂林市: 'guilin', 南宁市: 'nanning', 柳州市: 'liuzhou', 梧州市: 'wuzhou', 北海市: 'beihai',
  防城港市: 'fangchenggang', 钦州市: 'qinzhou', 贵港市: 'guigang', 玉林市: 'yulin', 百色市: 'baise',
  贺州市: 'hezhou', 河池市: 'hechi', 来宾市: 'laibin', 崇左市: 'chongzuo'
}

function hash8(value: string) {
  let hash = 2166136261
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index)
    hash = Math.imul(hash, 16777619)
  }
  return (hash >>> 0).toString(36).padStart(7, '0').slice(-7)
}

export function getScenicDistrictSlug(record: ScenicRecord) {
  return findDestination(cityKeyByChinese[record.city])?.districts.find(district => district.zh === record.district)?.slug
    ?? `d-${hash8(record.district)}`
}

export function getScenicId(record: ScenicRecord) {
  return `${cityKeyByChinese[record.city] ?? 'unknown'}-${getScenicDistrictSlug(record)}-${hash8(record.name)}`
}

export function findScenicRecord(cityKey: string, districtSlug: string, scenicId: string) {
  return (scenicByCity[cityKey] ?? []).find(record => getScenicDistrictSlug(record) === districtSlug && getScenicId(record) === scenicId)
}

export type ScenicCategory = '自然山水' | '历史人文' | '主题乐园' | '红色' | '工业' | '乡村' | '其他'
export type ScenicCategoryFilter = ScenicCategory | 'all'
export type ScenicLevelFilter = 'all' | '5A' | '4A' | '3A' | '2A' | '未评级'

export const scenicCategories: ScenicCategory[] = ['自然山水', '历史人文', '主题乐园', '红色', '工业', '乡村', '其他']
export const scenicFilterLevels: Exclude<ScenicLevelFilter, 'all'>[] = ['5A', '4A', '3A', '2A', '未评级']

export const scenicCategoryQuery: Record<ScenicCategory, string> = {
  自然山水: 'nature',
  历史人文: 'history',
  主题乐园: 'theme',
  红色: 'red',
  工业: 'industry',
  乡村: 'rural',
  其他: 'other'
}

export const scenicLevelQuery: Record<Exclude<ScenicLevelFilter, 'all'>, string> = {
  '5A': '5A',
  '4A': '4A',
  '3A': '3A',
  '2A': '2A',
  未评级: 'unrated'
}

const categoryByQuery = Object.fromEntries(
  Object.entries(scenicCategoryQuery).map(([category, query]) => [query, category])
) as Record<string, ScenicCategory>

const levelByQuery = Object.fromEntries(
  Object.entries(scenicLevelQuery).map(([level, query]) => [query, level])
) as Record<string, Exclude<ScenicLevelFilter, 'all'>>

export function parseScenicCategoryFilter(value: unknown): ScenicCategoryFilter {
  const query = Array.isArray(value) ? value[0] : value
  return typeof query === 'string' ? categoryByQuery[query] ?? 'all' : 'all'
}

export function parseScenicLevelFilter(value: unknown): ScenicLevelFilter {
  const query = Array.isArray(value) ? value[0] : value
  return typeof query === 'string' ? levelByQuery[query] ?? 'all' : 'all'
}

export function filterScenicRecords(
  records: ScenicRecord[],
  category: ScenicCategoryFilter = 'all',
  level: ScenicLevelFilter = 'all'
) {
  return records.filter(record => (category === 'all' || record.category === category)
    && (level === 'all' || record.level === level))
}

/** 多选筛选：维度间「与」，维度内多选「或」；空数组表示该维度不过滤 */
export function filterScenicRecordsMulti(
  records: ScenicRecord[],
  levels: ScenicLevel[] = [],
  categories: ScenicCategory[] = []
) {
  const levelSet = new Set<string>(levels)
  const categorySet = new Set<string>(categories)
  return records.filter(record => (!levelSet.size || levelSet.has(record.level))
    && (!categorySet.size || categorySet.has(record.category)))
}

const levelOrder: ScenicLevel[] = ['5A', '4A', '3A', '2A', '未评级', '未知']
const categoryOrder = ['自然山水', '历史人文', '主题乐园', '红色', '工业', '乡村', '其他']

export function summarizeScenic(records: ScenicRecord[]) {
  if (!records.length) return { level: '未知' as ScenicLevel, category: '其他' }
  const level = levelOrder.find(item => records.some(record => record.level === item)) ?? '未知'
  const counts = new Map<string, number>()
  for (const record of records) counts.set(record.category, (counts.get(record.category) ?? 0) + 1)
  const category = categoryOrder
    .map(item => ({ item, count: counts.get(item) ?? 0 }))
    .sort((a, b) => b.count - a.count || categoryOrder.indexOf(a.item) - categoryOrder.indexOf(b.item))[0].item
  return { level, category }
}
