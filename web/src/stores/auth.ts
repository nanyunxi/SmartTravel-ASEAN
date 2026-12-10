import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { Locale, User } from '@/api/types'
import { api, deviceId, getSession } from '@/api/client'
import { migrateDevicePreferences } from '@/api/mock/preferences'
import { i18n, setLocale as applyLocale } from '@/i18n'
import { useUiStore } from './ui'

export const useAuthStore = defineStore('auth', () => {
  const session = getSession()
  const user = ref<User | null>(session?.user ?? null)
  const token = ref<string | null>(session?.access_token ?? null)
  const locale = ref<Locale>(i18n.global.locale.value as Locale)

  const isLoggedIn = computed(() => !!user.value)
  const isAdmin = computed(() => user.value?.role === 'admin')
  const guestId = computed(() => deviceId())
  const isTh = computed(() => locale.value === 'th-TH')
  const isZh = computed(() => locale.value === 'zh-CN')
  /** 内容层语言：th 的内容回退 en（设计文档 §10.1） */
  const contentLocale = computed<Locale>(() => (locale.value === 'th-TH' ? 'en' : locale.value))

  function set(l: Locale) {
    locale.value = l
    applyLocale(l)
    if (getSession()) {
      void api.patchMe({ locale: l }).catch(() => { /* 游客态忽略 */ })
    }
  }

  async function login(email: string, password: string, remember = false) {
    const s = await api.login(email, password, remember)
    user.value = s.user
    token.value = s.access_token
    set(s.user.locale)
    /* 首次登录：device 偏好合并到账号（已有值不覆盖），只做一次并提示 */
    if (migrateDevicePreferences(s.user.id, s.user.locale)) {
      useUiStore().toastKey('me.pref.migrated', 'success')
    }
    return s.user
  }
  async function register(email: string, password: string, loc: Locale, displayName: string, remember = false) {
    const s = await api.register(email, password, loc, displayName, remember)
    user.value = s.user
    token.value = s.access_token
    set(loc)
    return s.user
  }
  function logout() {
    api.logout()
    user.value = null
    token.value = null
  }
  function refresh() {
    const s = getSession()
    user.value = s?.user ?? null
    token.value = s?.access_token ?? null
  }
  async function patch(p: Partial<Pick<User, 'locale' | 'display_name' | 'memory_enabled'>>) {
    user.value = await api.patchMe(p)
  }

  return { user, token, locale, isLoggedIn, isAdmin, guestId, isTh, isZh, contentLocale, set, login, register, logout, refresh, patch }
})