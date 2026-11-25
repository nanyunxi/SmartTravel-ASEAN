import { defineStore } from 'pinia'
import { ref } from 'vue'
import { showToast, showConfirmDialog } from 'vant'
import { i18n } from '@/i18n'

export const useUiStore = defineStore('ui', () => {
  const online = ref(navigator.onLine)
  window.addEventListener('online', () => { online.value = true })
  window.addEventListener('offline', () => { online.value = false })

  function toast(msg: string, type: 'success' | 'fail' | 'text' = 'text') {
    showToast({ message: msg, type: type === 'text' ? undefined : type, duration: 2200 })
  }
  function toastKey(key: string, type: 'success' | 'fail' | 'text' = 'text') {
    toast(i18n.global.t(key), type)
  }
  async function confirm(title: string, message: string): Promise<boolean> {
    try {
      await showConfirmDialog({ title, message, confirmButtonText: i18n.global.t('common.confirm'), cancelButtonText: i18n.global.t('common.cancel') })
      return true
    } catch { return false }
  }
  function errToast(e: unknown) {
    const code = (e as { code?: string })?.code
    const msg = code ? i18n.global.t(`errors.${code}`) : ''
    toast(msg && !msg.startsWith('errors.') ? msg : i18n.global.t('errors.generic'), 'fail')
  }

  return { online, toast, toastKey, confirm, errToast }
})