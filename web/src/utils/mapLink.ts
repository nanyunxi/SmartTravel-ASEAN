/* 一键跳转第三方地图：只生成链接（target=_blank 打开），不嵌入任何地图 SDK。
   台账记录大多没有经纬度：有坐标走 marker（坐标点位），否则自动降级为关键字搜索，
   两种地图都查中文名称与中文地址（POI 在中国，中文检索命中率最高）。 */

export interface MapLinkTarget {
  /** 检索词主体：中文景点名 / 站点名 */
  name: string
  /** 中文地址，拼进 Google 检索词；高德 search 不用它 */
  address?: string
  lng?: number
  lat?: number
  /** 高德 search 的城市限定，如「桂林市」「阳朔县」 */
  city?: string
}

export function amapMapUri(t: MapLinkTarget): string {
  const keyword = encodeURIComponent(t.name)
  if (t.lng != null && t.lat != null) {
    return `https://uri.amap.com/marker?position=${t.lng},${t.lat}&name=${keyword}`
  }
  const city = t.city ? `&city=${encodeURIComponent(t.city)}` : ''
  return `https://uri.amap.com/search?keyword=${keyword}${city}`
}

export function googleMapsUri(t: MapLinkTarget): string {
  const query = [t.name, t.address].filter(Boolean).join(' ')
  return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(query)}`
}
