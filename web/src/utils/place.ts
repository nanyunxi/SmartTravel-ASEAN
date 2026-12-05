import type { Locale, Poi, Stop } from '@/api/types'
import { USE_HTTP, api } from '@/api/client'

/* 地址文案的「区县 · 街道」拆分：只按中文地址字符串切分，不做地理编码推断。
   例：桂林市阳朔县蟠桃路 → { district: '阳朔县', street: '蟠桃路' }；
      阳朔西街步行街（无区县前缀）→ { district: '', street: '阳朔西街步行街' } */
export function splitAddress(address: string): { district: string; street: string } {
  const a = (address ?? '').trim()
  if (!a) return { district: '', street: '' }
  const rest = a.replace(/^[\u4e00-\u9fa5]{2,4}市/, '')
  const m = rest.match(/^(.+?(?:自治县|县|区|镇))(.+)$/)
  if (m && m[2]) return { district: m[1], street: m[2] }
  return { district: '', street: rest }
}

export function placeLine(address: string): string {
  const { district, street } = splitAddress(address)
  return district ? `${district} · ${street}` : street
}

/* 广西 14 个地级市，用来从地址里读「当天在哪座城市」；读不出返回空串 */
export const GUANGXI_CITIES = ['桂林', '南宁', '柳州', '梧州', '北海', '防城港', '钦州', '贵港', '玉林', '百色', '贺州', '河池', '来宾', '崇左']
export function cityOf(address: string): string {
  const a = address ?? ''
  return GUANGXI_CITIES.find(c => a.startsWith(c)) ?? ''
}

export function poiName(p: { name_zh: string; name_vi: string; name_en: string; name_th: string }, locale: Locale): string {
  if (locale === 'zh-CN') return p.name_zh
  if (locale === 'vi-VN') return p.name_vi || p.name_en || p.name_zh
  if (locale === 'th-TH') return p.name_th || p.name_en || p.name_zh
  return p.name_en || p.name_zh
}

let poiIndex: Map<number, Poi> | null = null
let poiIndexSource: Poi[] | null = null
export function poiOf(poiId?: number): Poi | undefined {
  if (poiId == null) return undefined
  const list = api.listPois()
  /* mock 每次返回新数组但内容不变，仍只建一次索引；
     真实后端的 POI 镜像在加载完成 / 切换账号时整体替换，数组对象变了就重建 */
  if (USE_HTTP && poiIndex && poiIndexSource !== list) poiIndex = null
  if (!poiIndex) {
    poiIndex = new Map(list.map(p => [p.id, p]))
    poiIndexSource = list
  }
  return poiIndex.get(poiId)
}

/* 定位状态口径：点位在高德有 amap_id（即已落到真实 POI）算「已定位」，
   行程里只有街区级近似点或用户手填地址的，算「未定位」。 */
export function isLocated(poiId?: number): boolean {
  return !!poiOf(poiId)?.amap_id
}

export function stopLocated(stop: Stop): boolean {
  return isLocated(stop.poi_id)
}

/* 停留时长拆成小时/分钟，交给 i18n 拼「停留 X 小时 Y 分」 */
export function durationParts(minutes: number): { h: number; m: number } {
  const total = Math.max(0, Math.round(minutes))
  return { h: Math.floor(total / 60), m: total % 60 }
}
