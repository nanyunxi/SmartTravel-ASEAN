import type { Locale } from '../../api/types'

export type ScenicIntroLocale = 'en' | 'vi' | 'th'

type IntroFile = {
  machineTranslated: boolean
  generatedAt: string
  items: Record<string, string>
}

const loaders: Record<ScenicIntroLocale, () => Promise<{ default: IntroFile }>> = {
  en: () => import('./en.json'),
  vi: () => import('./vi.json'),
  th: () => import('./th.json')
}

const cache = new Map<ScenicIntroLocale, Promise<Record<string, string>>>()

function load(locale: ScenicIntroLocale): Promise<Record<string, string>> {
  const cached = cache.get(locale)
  if (cached) return cached
  const task = loaders[locale]().then(module => module.default.items).catch(() => ({}))
  cache.set(locale, task)
  return task
}

export function introLocaleOf(locale: Locale): ScenicIntroLocale | null {
  if (locale === 'en') return 'en'
  if (locale === 'vi-VN') return 'vi'
  if (locale === 'th-TH') return 'th'
  return null
}

export async function getScenicIntro(locale: ScenicIntroLocale, id: string): Promise<string> {
  const items = await load(locale)
  return items[id] ?? ''
}

/** 预热：切换语言时提前拉取，避免详情页出现空白 */
export function preloadScenicIntros(locale: ScenicIntroLocale): void {
  void load(locale)
}
