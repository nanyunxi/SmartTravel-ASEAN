import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { Locale, User } from '@/api/types'
import { api, deviceId, getSession } from '@/api/client'
import { useLocaleStore } from './locale'

export const useAuthStore = defineStore('auth', () => {
  const user = ref<User | null>(getSession()?.user ?? null)
  const isLoggedIn = computed(() => !!user.value)
  const isAdmin = computed(() => user.value?.role === 'admin')
  const guestId = computed(() => deviceId())

  function login(email: string, password: string) {
    const s = api.login(email, password)
    user.value = s.user
    useLocaleStore().set(s.user.locale)
    return s.user
  }
  function register(email: string, password: string, locale: Locale, displayName: string) {
    const s = api.register(email, password, locale, displayName)
    user.value = s.user
    return s.user
  }
  function logout() {
    api.logout()
    user.value = null
  }
  function refresh() {
    user.value = getSession()?.user ?? null
  }
  function patch(p: Partial<Pick<User, 'locale' | 'display_name' | 'memory_enabled'>>) {
    user.value = api.patchMe(p)
  }

  return { user, isLoggedIn, isAdmin, guestId, login, register, logout, refresh, patch }
})