import { defineStore } from 'pinia'
import { ref } from 'vue'
import { showToast, showConfirmDialog } from 'vant'
import { i18n } from '@/i18n'
import { api, errCode } from '@/api/client'
import router from '@/router'

export const useUiStore = defineStore('ui', () => {
  const online = ref(navigator.onLine)
  window.addEventListener('online', () => { online.value = true })
  window.addEventListener('offline', () => { online.value = false })

  function toast(msg: string, type: 'success' | 'fail' | 'text' = 'text', duration = 2200) {
    showToast({ message: msg, type: type === 'text' ? undefined : type, duration })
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
    const code = errCode(e)
    const msg = code ? i18n.global.t(`errors.${code}`) : ''
    toast(msg && !msg.startsWith('errors.') ? msg : i18n.global.t('errors.generic'), 'fail')
  }

  /* 错误码中枢（设计文档 §7.2）：按 code 映射行为，而不是按 HTTP 状态抛异常 */
  function handleApiError(e: unknown) {
    const code = errCode(e)
    const next = router.currentRoute.value.fullPath
    switch (code) {
      case 'AUTH_INVALID':
        toastKey('errors.AUTH_INVALID', 'fail')
        router.push({ path: '/login', query: { next } })
        return
      case 'GUEST_INVALID':
        // 重取游客令牌，用户重试即可继续
        void api.guestSession().catch(() => {})
        toastKey('errors.GUEST_INVALID', 'text')
        return
      case 'ANON_QUOTA_EXCEEDED':
      case 'ANON_BUDGET_EXHAUSTED':
        showConfirmDialog({
          title: i18n.global.t('errors.loginGuideTitle'),
          message: i18n.global.t(`errors.${code}`),
          confirmButtonText: i18n.global.t('auth.login'),
          cancelButtonText: i18n.global.t('common.cancel')
        }).then(() => {
          router.push({ path: '/login', query: { next } })
        }).catch(() => { /* 用户取消 */ })
        return
      case 'LLM_TIMEOUT':
      case 'LLM_UNAVAILABLE':
        // 保留行程，仅解释不可用
        toastKey('chat.llmTimeout', 'text')
        return
      case 'SOLVER_INFEASIBLE':
      case 'SOLVER_TIMEOUT':
      case 'FACT_EXPIRED':
        // 200 业务态：提示而非异常
        toastKey(`errors.${code}`, 'text')
        return
      default:
        errToast(e)
    }
  }

  return { online, toast, toastKey, confirm, errToast, handleApiError }
})