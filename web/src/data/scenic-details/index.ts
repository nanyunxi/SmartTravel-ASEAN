export type ScenicDetailImage = {
  webp: string
  jpg: string
  alt?: string
  source?: string
  copyright?: string
}

export type ScenicDetailSource = {
  name: string
  url: string
  capturedAt: string
}

export type ScenicDetail = {
  intro: string
  openHours: string
  ticket: string
  address: string
  images: ScenicDetailImage[]
  /** 简介来源 */
  source: ScenicDetailSource
  /** 开放时间与门票的来源，缺省时沿用 source */
  basicSource?: ScenicDetailSource
  rawQuote: string
}

const modules = import.meta.glob('./*.json', { eager: true, import: 'default' }) as Record<string, ScenicDetail>
const assets = import.meta.glob('@/assets/images/scenic-details/**/*.webp', { eager: true, import: 'default' }) as Record<string, string>

function resolveAsset(value: string) {
  const normalized = value.replace(/^\/?src\/assets\/images\//, '').replace(/^@\/assets\/images\//, '').replace(/^\//, '')
  const candidates = [normalized, normalized.replace(/\.jpg$/i, '.webp'), normalized.replace(/\.jpeg$/i, '.webp')]
  for (const candidate of candidates) {
    const key = Object.keys(assets).find(path => path.endsWith(candidate))
    if (key) return assets[key]
  }
  return value
}

export const scenicDetails: Record<string, ScenicDetail> = Object.fromEntries(
  Object.entries(modules)
    .filter(([, detail]) => detail && Array.isArray(detail.images))
    .map(([file, detail]) => [file.split('/').pop()?.replace(/\.json$/, '') ?? file, {
      ...detail,
      images: detail.images.map(image => ({ ...image, webp: resolveAsset(image.webp), jpg: resolveAsset(image.jpg) }))
    }])
)

export function getScenicDetail(scenicId: string) {
  return scenicDetails[scenicId]
}
