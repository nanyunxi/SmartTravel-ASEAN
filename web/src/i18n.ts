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

const messages = {
  'zh-CN': zhCN,
  en,
  'vi-VN': viVN,
  'th-TH': thTH
}

export const i18n = createI18n({
  legacy: false,
  locale: initialLocale(),
  fallbackLocale: 'en',
  silentFallbackWarn: false,
  silentTranslationWarn: false,
  /* 缺 key 策略：任何环境都只记录日志，绝不 throw。
     历史教训（2026-12）：开发态曾在这里 throw，导致一个缺失的选型文案把
     AskCard 渲染打崩、整条行程规划链路卡死。文案缺失属于内容问题，不应
     升级为运行时异常。key 缺失由 npm run typecheck 的 check-i18n-keys 静态
     校验在提交前拦截，这里只做兜底告警。
     th-TH 内容层仅 common/chat/errors（界面壳 app/nav/lang 保持泰语），其余回退 en 属预期（界面已标注）。
     注意 vue-i18n 隐式回退链 th-TH→th 会再次调用 missing，两种写法都放行。 */
  missing: (locale: string, key: string) => {
    if ((locale === 'th-TH' || locale === 'th') && !/^(common|chat|errors|lang|nav|app)\./.test(key)) return
    const msg = `[i18n] missing key: ${locale}.${key}`
    if (import.meta.env.DEV) console.error(msg)
    else console.warn(`${msg} — fallback en`)
    /* 返回 en 的对应文案，避免界面直接露出原始 key（如 ask.time.opt.1000）。
       th-TH 等部分语言包依赖这一回退。取不到时返回空串，让按钮留空也不要露出 key。 */
    const enTable = messages.en as Record<string, unknown>
    let node: unknown = enTable
    for (const part of key.split('.')) {
      if (node == null || typeof node !== 'object') { node = undefined; break }
      node = (node as Record<string, unknown>)[part]
    }
    return typeof node === 'string' ? node : ''
  },
  messages
})

export function setLocale(locale: Locale) {
  i18n.global.locale.value = locale
  localStorage.setItem(LOCALE_KEY, locale)
  document.documentElement.lang = locale
}

setLocale(initialLocale())