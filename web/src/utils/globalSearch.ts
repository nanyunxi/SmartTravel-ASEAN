import zhLocale from '@/locales/zh-CN'
import viLocale from '@/locales/vi-VN'
import { destinations as cityDestinations, type Destination } from '@/data/destinations'
import { allScenicRecords, dedupeScenicRecords, getScenicDistrictSlug, getScenicId, type ScenicLevel } from '@/data/scenic'
import namesTr from '@/data/scenic-i18n/names.json'
import pinyinMap from '@/data/scenic-pinyin.json'

/* 全局搜索（C3）：城市 + 区县 + 景区分组结果。
   - haystack 与界面语言无关：城市/区县用 zh + en(区县) + vi + slug（slug 即城市拼音），
     景区用台账中文名 + scenic-i18n en/vi 名 + 离线生成的拼音全拼（scenic-pinyin.json，
     由 tools/scenic-pinyin-gen.mjs 生成，scenicId 算法与 data/scenic 一致）；
   - 归一化沿用首页思路：NFD 去声调 + 小写（数字不参与翻译，拼音只做检索不展示）；
   - 目的地页自己的搜索保持现状，不受影响。 */

export interface GlobalSearchHit {
  kind: 'city' | 'district' | 'scenic'
  cityKey: string
  districtSlug?: string
  scenicId?: string
  /** 展示标题：中文名（结果恒显示中文，出处口径一致） */
  title: string
  /** 副行：城市的 vi/en 名 / 景区的等级 · 类型 */
  sub?: string
  level?: ScenicLevel
}

export interface GlobalSearchGroups {
  cities: GlobalSearchHit[]
  districts: GlobalSearchHit[]
  scenics: GlobalSearchHit[]
  totals: { cities: number; districts: number; scenics: number }
  empty: boolean
}

type Tri = { en?: string; vi?: string; th?: string }
const nameItems = (namesTr as { items: Record<string, Tri> }).items

function normalize(value: string): string {
  return value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase().trim()
}

const zhCityNames = zhLocale.dest as unknown as Record<string, { name: string }>
const viCityNames = viLocale.dest as unknown as Record<string, { name: string }>

/* 城市命中：slug 本身即拼音全拼（guilin / yangshuo...），zh / vi 名一并进 haystack */
function cityHaystack(d: Destination): string {
  return normalize([
    d.key,
    zhCityNames[d.key]?.name ?? '',
    viCityNames[d.key]?.name ?? ''
  ].join('\u0000'))
}

function scenicHit(record: ReturnType<typeof dedupeScenicRecords>[number]): GlobalSearchHit {
  const cityKey = getScenicId(record).split('-')[0]
  return {
    kind: 'scenic',
    cityKey,
    districtSlug: getScenicDistrictSlug(record),
    scenicId: getScenicId(record),
    title: record.name,
    sub: record.level,
    level: record.level
  }
}

function scenicHaystack(record: ReturnType<typeof dedupeScenicRecords>[number]): string {
  const id = getScenicId(record)
  const tri = nameItems[id]
  return normalize([record.name, tri?.en ?? '', tri?.vi ?? '', pinyinMap[id as keyof typeof pinyinMap] ?? ''].join('\u0000'))
}

const allScenic = dedupeScenicRecords(allScenicRecords)

export function searchGlobal(rawQuery: string, limitPerGroup = 5): GlobalSearchGroups {
  const query = normalize(rawQuery)
  if (!query) {
    return { cities: [], districts: [], scenics: [], totals: { cities: 0, districts: 0, scenics: 0 }, empty: true }
  }

  const cities: GlobalSearchHit[] = []
  const districts: GlobalSearchHit[] = []
  for (const d of cityDestinations) {
    if (cityHaystack(d).includes(query)) {
      cities.push({ kind: 'city', cityKey: d.key, title: zhCityNames[d.key]?.name ?? d.key, sub: viCityNames[d.key]?.name })
    }
    for (const district of d.districts) {
      const hay = normalize([district.slug, district.zh, district.en ?? ''].join('\u0000'))
      if (hay.includes(query)) {
        districts.push({ kind: 'district', cityKey: d.key, districtSlug: district.slug, title: district.zh, sub: zhCityNames[d.key]?.name })
      }
    }
  }

  const scenicHits: GlobalSearchHit[] = []
  for (const record of allScenic) {
    if (scenicHaystack(record).includes(query)) scenicHits.push(scenicHit(record))
  }

  return {
    cities: cities.slice(0, limitPerGroup),
    districts: districts.slice(0, limitPerGroup),
    scenics: scenicHits.slice(0, limitPerGroup),
    totals: { cities: cities.length, districts: districts.length, scenics: scenicHits.length },
    empty: !cities.length && !districts.length && !scenicHits.length
  }
}

export function hitPath(hit: GlobalSearchHit): string {
  if (hit.kind === 'city') return `/destinations/${hit.cityKey}`
  if (hit.kind === 'district') return `/destinations/${hit.cityKey}/${hit.districtSlug}`
  return `/destinations/${hit.cityKey}/${hit.districtSlug}/${hit.scenicId}`
}
