import { createI18n } from 'vue-i18n'
import type { Locale } from '@/api/types'
import zhCN from '@/locales/zh-CN'
import en from '@/locales/en'
import viVN from '@/locales/vi-VN'
import thTH from '@/locales/th-TH'

const LOCALE_KEY = 'zhiyou.v1.locale'

export function initialLocale(): Locale {
  const saved = localStorage.getItem(LOCALE_KEY) as Locale | null
  if (saved && ['zh-CN', 'en', 'vi-VN', 'th-TH'].includes(saved)) return saved
  return 'vi-VN'
}

export const i18n = createI18n({
  legacy: false,
  locale: initialLocale(),
  fallbackLocale: 'en',
  silentFallbackWarn: true,
  messages: {
    'zh-CN': zhCN,
    en,
    'vi-VN': viVN,
    'th-TH': thTH
  }
})

export function setLocale(locale: Locale) {
  i18n.global.locale.value = locale
  localStorage.setItem(LOCALE_KEY, locale)
  document.documentElement.lang = locale
}

setLocale(initialLocale())