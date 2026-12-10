import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { errCode } from '@/api/client'
import { markWelcomeSeen } from '@/utils/firstVisit'
import { safeNext } from '@/utils/safeNext'

export type AuthMode = 'login' | 'register'

export type AuthField = 'email' | 'password'

/* 限流 / 传输层 / 服务端故障与「凭据或输入有问题」是两类错误：前者四语都已有 errors.* 文案，直接沿用；
   后者按场景给专用文案，避免登录页显示「会话已过期」这种误导（登录密码错误同样返回 AUTH_INVALID，
   注册「邮箱已注册」在常规路径返回 VALIDATION_ERROR，见 server/app/api/v1/auth.py:75 / :96）。 */
const PASS_THROUGH = new Set(['RATE_LIMITED', 'NETWORK_UNAVAILABLE', 'BACKEND_UNAVAILABLE', 'STREAM_INTERRUPTED', 'INTERNAL'])

function errorKeyFor(mode: AuthMode, code: string | undefined): string {
  if (code && PASS_THROUGH.has(code)) return `errors.${code}`
  if (mode === 'login') {
    if (code === 'AUTH_INVALID' || code === 'VALIDATION_ERROR') return 'auth.invalidCredentials'
    return 'errors.generic'
  }
  if (code === 'EMAIL_TAKEN') return 'errors.EMAIL_TAKEN'
  if (code === 'VALIDATION_ERROR') return 'auth.registerValidation'
  return 'errors.generic'
}

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

/**
 * 登录 / 注册表单的公共逻辑：三页（Login / Register / Welcome）共用一份。
 * - 错误只保留一条内联通道：`errorKey` 存 i18n key 而不是服务端 message，切语言即变；不再叠 toast。
 * - 空表单可提交：提交时做字段级校验并聚焦第一个出错字段。
 * - 改输入即清掉该字段的校验错误与整条提交错误。
 */
export function useAuthForm(mode: AuthMode) {
  const route = useRoute()
  const router = useRouter()
  const auth = useAuthStore()
  const ui = useUiStore()
  const { t } = useI18n()

  const email = ref('')
  const password = ref('')
  const displayName = ref('')
  /* 「记住我」默认不勾（决策 D7：安全默认）。
     不勾 → 会话存 sessionStorage，关标签页即失效；勾选 → localStorage，保持 30 天。 */
  const remember = ref(false)
  const busy = ref(false)
  const errorKey = ref('')
  const fieldErrors = ref<Partial<Record<AuthField, string>>>({})
  const showPassword = ref(false)
  const capsOn = ref(false)

  const nextPath = computed(() => safeNext(route.query.next))
  const errorText = computed(() => (errorKey.value ? t(errorKey.value) : ''))

  function validate(): boolean {
    const errors: Partial<Record<AuthField, string>> = {}
    const mail = email.value.trim()
    if (!mail) errors.email = 'auth.errorEmailRequired'
    else if (!EMAIL_RE.test(mail)) errors.email = 'auth.errorEmailFormat'
    if (!password.value) errors.password = 'auth.errorPasswordRequired'
    else if (mode === 'register' && password.value.length < 6) errors.password = 'auth.errorPasswordMin'
    fieldErrors.value = errors
    return Object.keys(errors).length === 0
  }

  function clearFieldError(field: AuthField) {
    if (fieldErrors.value[field]) {
      const next = { ...fieldErrors.value }
      delete next[field]
      fieldErrors.value = next
    }
    /* 用户已经在改了：整条提交错误也一并清掉，避免「改了还是红的」 */
    errorKey.value = ''
  }

  function onPasswordKey(e: KeyboardEvent) {
    capsOn.value = e.getModifierState?.('CapsLock') === true
  }

  function focusFirstError() {
    const id = fieldErrors.value.email ? 'auth-email' : fieldErrors.value.password ? 'auth-password' : ''
    if (!id) return
    ;(document.getElementById(id) as HTMLInputElement | null)?.focus()
  }

  async function submit() {
    if (busy.value) return
    errorKey.value = ''
    if (!validate()) {
      focusFirstError()
      return
    }
    busy.value = true
    try {
      if (mode === 'register') {
        await auth.register(email.value.trim(), password.value, auth.locale, displayName.value.trim(), remember.value)
      } else {
        await auth.login(email.value.trim(), password.value, remember.value)
      }
      /* 登录 / 注册成功即视为走过首次欢迎流程，否则路由守卫会把已登录用户弹回 /welcome */
      markWelcomeSeen()
      ui.toastKey('auth.welcome', 'success')
      await router.replace(nextPath.value)
    } catch (e) {
      errorKey.value = errorKeyFor(mode, errCode(e))
    } finally {
      busy.value = false
    }
  }

  return {
    email, password, displayName, remember, busy, errorText, fieldErrors, showPassword, capsOn, nextPath,
    validate, clearFieldError, onPasswordKey, submit
  }
}
