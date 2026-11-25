import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { Locale } from '@/api/types'
import { i18n, setLocale as applyLocale } from '@/i18n'
import { api, getSession } from '@/api/client'

export const useLocaleStore = defineStore('locale', () => {
  const locale = ref<Locale>(i18n.global.locale.value as Locale)
  const isTh = computed(() => locale.value === 'th-TH')
  const isZh = computed(() => locale.value === 'zh-CN')

  function set(l: Locale) {
    locale.value = l
    applyLocale(l)
    const s = getSession()
    if (s) {
      try { api.patchMe({ locale: l }) } catch { /* 游客态忽略 */ }
    }
  }

  /** 内容层语言：th 的内容回退 en（§10.1） */
  const contentLocale = computed<Locale>(() => (locale.value === 'th-TH' ? 'en' : locale.value))

  return { locale, isTh, isZh, set, contentLocale }
})