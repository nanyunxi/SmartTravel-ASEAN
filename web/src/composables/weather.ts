/* 出行天气（信息层，B3）：Open-Meteo 免费 API，客户端直连、无 key。
   - 固定取阳朔县城坐标（桂林—阳朔行程的活动范围）；
   - 请求失败 / 离线 / 行程日期超出预报窗口 → 返回 null，调用方静默隐藏模块，不阻塞行程渲染；
   - mock 引擎不伪造天气数据。 */

export interface DayForecast {
  date: string
  tMin: number
  tMax: number
  /** 降水概率 %（0-100），API 缺失时为 null */
  precipProb: number | null
}

export interface WeatherResult {
  /** 请求发起时间（ISO），展示时标注来源与请求时间 */
  fetchedAt: string
  days: DayForecast[]
}

const YANGSHUO = { lat: 24.776, lng: 110.494 }

export async function fetchForecast(dates: string[]): Promise<WeatherResult | null> {
  try {
    if (!navigator.onLine || !dates.length) return null
    const url = `https://api.open-meteo.com/v1/forecast?latitude=${YANGSHUO.lat}&longitude=${YANGSHUO.lng}`
      + '&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max'
      + '&timezone=Asia%2FShanghai&forecast_days=7'
    const ctrl = new AbortController()
    const timer = setTimeout(() => ctrl.abort(), 6000)
    const res = await fetch(url, { signal: ctrl.signal })
    clearTimeout(timer)
    if (!res.ok) return null
    const json = (await res.json()) as {
      daily?: { time?: string[]; temperature_2m_max?: number[]; temperature_2m_min?: number[]; precipitation_probability_max?: (number | null)[] }
    }
    const daily = json.daily
    if (!daily?.time?.length || !daily.temperature_2m_max || !daily.temperature_2m_min) return null
    const wanted = new Set(dates)
    const days: DayForecast[] = daily.time
      .map((d, i) => ({
        date: d,
        tMin: Math.round(daily.temperature_2m_min![i]),
        tMax: Math.round(daily.temperature_2m_max![i]),
        precipProb: daily.precipitation_probability_max?.[i] ?? null
      }))
      .filter(x => wanted.has(x.date))
    if (!days.length) return null
    return { fetchedAt: new Date().toISOString(), days }
  } catch {
    return null
  }
}
