import type { Itinerary, Stop } from '../types'
import { deviceId, getSession } from '../client'
import { db, persist } from './db'
import { GUANGXI_CITIES, GUANGXI_CITY_MAP } from '@/data/guangxi-map'
import { scenicByCity } from '@/data/scenic'

export interface CityVisit {
  cityId: string
  cityName: string
  visits: number
  lastVisitAt: string
}

export interface SpotVisit {
  spotId: string
  cityId: string
  district: string
  name: string
  visits: number
  lastVisitAt: string
}

export interface FootprintData {
  cityVisits: CityVisit[]
  spotVisits: SpotVisit[]
}

const PREFIX = 'zhiyou.v1.footprints.'
const EMPTY: FootprintData = { cityVisits: [], spotVisits: [] }

function scope() {
  const session = getSession()
  return session ? `user.${session.user.id}` : `device.${deviceId()}`
}

function key() {
  return PREFIX + scope()
}

function spotId(cityId: string, district: string, name: string) {
  return `spot:${cityId}:${district}:${name}`
}

function seedFootprints(): FootprintData {
  const cityVisits: CityVisit[] = [
    { cityId: 'nanning', cityName: '南宁', visits: 2, lastVisitAt: '2026-10-12' },
    { cityId: 'guilin', cityName: '桂林', visits: 3, lastVisitAt: '2026-11-18' },
    { cityId: 'liuzhou', cityName: '柳州', visits: 1, lastVisitAt: '2026-09-03' },
    { cityId: 'beihai', cityName: '北海', visits: 1, lastVisitAt: '2026-08-16' }
  ]
  const rows: Array<[string, string, string, number, string]> = [
    ['nanning', '青秀区', '广西壮族自治区南宁市青秀区南宁青秀山风景旅游区', 2, '2026-10-12'],
    ['nanning', '宾阳县', '广西壮族自治区南宁市宾阳县古辣稻花香里旅游区', 1, '2026-10-12'],
    ['nanning', '横州市', '九龙瀑布群景区', 1, '2026-09-20'],
    ['nanning', '江南区', '南宁市江南公园', 1, '2026-09-20'],
    ['guilin', '阳朔县', '桂林漓江景区', 2, '2026-11-18'],
    ['guilin', '阳朔县', '诗画遇龙景区', 2, '2026-11-18'],
    ['guilin', '阳朔县', '广西壮族自治区桂林市阳朔县世外桃源旅游区', 1, '2026-11-18'],
    ['guilin', '阳朔县', '广西壮族自治区桂林市阳朔县蝴蝶泉旅游景区', 1, '2026-11-18'],
    ['guilin', '阳朔县', '阳朔三千漓中国山水人文度假区', 1, '2026-11-18'],
    ['guilin', '阳朔县', '山水遇农园景区', 1, '2026-11-18'],
    ['liuzhou', '城中区', '广西壮族自治区柳州市城中区百里柳江旅游景区', 1, '2026-09-03'],
    ['liuzhou', '鱼峰区', '白莲洞洞穴科学博物馆', 1, '2026-09-03'],
    ['beihai', '海城区', '北海老城景区', 1, '2026-08-16']
  ]
  return {
    cityVisits,
    spotVisits: rows.map(([cityId, district, name, visits, lastVisitAt]) => ({ spotId: spotId(cityId, district, name), cityId, district, name, visits, lastVisitAt }))
  }
}

export function loadFootprints(): FootprintData {
  if (!getSession()) return { cityVisits: [], spotVisits: [] }
  try {
    const raw = localStorage.getItem(key())
    if (localStorage.getItem(`${key()}.cleared`)) return { cityVisits: [], spotVisits: [] }
    if (!raw) {
      const seeded = seedFootprints()
      saveFootprints(seeded)
      return seeded
    }
    const parsed = JSON.parse(raw) as FootprintData
    return { cityVisits: parsed.cityVisits ?? [], spotVisits: parsed.spotVisits ?? [] }
  } catch {
    return { cityVisits: [], spotVisits: [] }
  }
}

export function saveFootprints(data: FootprintData) {
  if (!getSession()) return
  try {
    localStorage.setItem(key(), JSON.stringify(data))
    localStorage.removeItem(`${key()}.cleared`)
  } catch { /* 内存态仍可用于本次页面 */ }
}

export function recordCityVisit(cityId: string, cityName: string, date = new Date().toISOString().slice(0, 10)) {
  if (!getSession()) return false
  const data = loadFootprints()
  const found = data.cityVisits.find(item => item.cityId === cityId)
  if (found) {
    found.visits += 1
    found.lastVisitAt = date
  } else {
    data.cityVisits.push({ cityId, cityName, visits: 1, lastVisitAt: date })
  }
  saveFootprints(data)
  return true
}

export function recordSpotVisit(input: { spotId?: string; cityId: string; district: string; name: string; date?: string }) {
  if (!getSession()) return false
  const data = loadFootprints()
  const id = input.spotId ?? spotId(input.cityId, input.district, input.name)
  const date = input.date ?? new Date().toISOString().slice(0, 10)
  const found = data.spotVisits.find(item => item.spotId === id)
  if (found) {
    found.visits += 1
    found.lastVisitAt = date
  } else {
    data.spotVisits.push({ spotId: id, cityId: input.cityId, district: input.district, name: input.name, visits: 1, lastVisitAt: date })
  }
  recordCityVisit(input.cityId, GUANGXI_CITY_MAP[input.cityId]?.name ?? input.cityId, date)
  const refreshed = loadFootprints()
  const spot = refreshed.spotVisits.find(item => item.spotId === id)
  if (spot) {
    spot.visits = (found?.visits ?? 0) + 1
    spot.lastVisitAt = date
  }
  saveFootprints(refreshed)
  return true
}

export function recordVisit(input: { cityId: string; cityName?: string; district?: string; name?: string; date?: string }) {
  if (input.name && input.district) {
    return recordSpotVisit({ cityId: input.cityId, district: input.district, name: input.name, date: input.date })
  }
  return recordCityVisit(input.cityId, input.cityName ?? GUANGXI_CITY_MAP[input.cityId]?.name ?? input.cityId, input.date)
}

function locateStop(stop: Stop) {
  const text = `${stop.name_zh} ${stop.address_zh}`
  const city = GUANGXI_CITIES.find(item => text.includes(item.name))
  const cityId = city?.key ?? 'guilin'
  const records = scenicByCity[cityId] ?? []
  const district = records.find(record => text.includes(record.district))?.district
    ?? (cityId === 'guilin' && text.includes('阳朔') ? '阳朔县' : '')
  return { cityId, district }
}

export function recordItineraryVisit(itinerary: Itinerary, date?: string) {
  if (!getSession()) return false
  const visitDate = date ?? itinerary.plan_json.days.at(-1)?.date ?? new Date().toISOString().slice(0, 10)
  const stops = itinerary.plan_json.days.flatMap(day => day.stops).filter(stop => stop.category === 'scenic')
  const data = loadFootprints()
  const cityIds = new Set<string>()
  for (const stop of stops) {
    const located = locateStop(stop)
    if (!located.district) continue
    cityIds.add(located.cityId)
    const id = spotId(located.cityId, located.district, stop.name_zh)
    const found = data.spotVisits.find(item => item.spotId === id)
    if (found) {
      found.visits += 1
      found.lastVisitAt = visitDate
    } else {
      data.spotVisits.push({ spotId: id, cityId: located.cityId, district: located.district, name: stop.name_zh, visits: 1, lastVisitAt: visitDate })
    }
  }
  for (const cityId of cityIds) {
    const city = data.cityVisits.find(item => item.cityId === cityId)
    if (city) {
      city.visits += 1
      city.lastVisitAt = visitDate
    } else {
      data.cityVisits.push({ cityId, cityName: GUANGXI_CITY_MAP[cityId]?.name ?? cityId, visits: 1, lastVisitAt: visitDate })
    }
  }
  saveFootprints(data)
  return cityIds.size > 0
}

export function clearFootprint() {
  try {
    localStorage.removeItem(key())
    localStorage.setItem(`${key()}.cleared`, '1')
  } catch { /* ignore */ }
}

export function footprintSummary(data: FootprintData) {
  return { cities: data.cityVisits.length, spots: data.spotVisits.length }
}

export function clearMemory() {
  const session = getSession()
  if (session) delete db().prefs[String(session.user.id)]
  persist()
  for (const storage of [localStorage, sessionStorage]) {
    const keys: string[] = []
    for (let i = 0; i < storage.length; i += 1) keys.push(storage.key(i) ?? '')
    for (const item of keys) {
      if (/zhiyou\.v1\.(summary|memory)/.test(item)) storage.removeItem(item)
    }
  }
}
