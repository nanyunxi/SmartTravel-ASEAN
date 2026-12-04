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
  silentFallbackWarn: false,
  silentTranslationWarn: false,
  /* 缺 key 策略：开发环境直接报错；生产回退 en 并打 warning。
     th-TH 内容层仅 common/chat/errors（界面壳 app/nav/lang 保持泰语），其余回退 en 属预期（界面已标注）。
     注意 vue-i18n 隐式回退链 th-TH→th 会再次调用 missing，两种写法都放行。 */
  missing: (locale: string, key: string) => {
    if ((locale === 'th-TH' || locale === 'th') && !/^(common|chat|errors|lang|nav|app)\./.test(key)) return
    if (import.meta.env.DEV) {
      console.error(`[i18n] missing key: ${locale}.${key}`)
      throw new Error(`[i18n] missing key: ${locale}.${key}`)
    }
    console.warn(`[i18n] missing key: ${locale}.${key} — fallback en`)
  },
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