/* 首次访问判定（面向移动端 H5）。
   目的：新用户第一次打开站点时先看到登录页，之后（或点「先逛逛」）不再拦截。
   - 只用 localStorage 标记，不依赖后端；
   - 隐私模式下 localStorage 不可用时退化为「本次会话内不再拦截」，不抛错。 */
const FIRST_VISIT_KEY = 'zhiyou.v1.welcomed'

function safeGet(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

function safeSet(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    /* 存储不可用：忽略，退化为会话内标记 */
  }
}

/* 会话内兜底标记：localStorage 写不进去时，至少本次会话不再反复拦截 */
let memoryWelcomed = false

/** 是否已走过首次欢迎流程（含跳过） */
export function hasSeenWelcome(): boolean {
  return memoryWelcomed || safeGet(FIRST_VISIT_KEY) === '1'
}

/** 标记已走过首次欢迎流程 */
export function markWelcomeSeen(): void {
  memoryWelcomed = true
  safeSet(FIRST_VISIT_KEY, '1')
}

/** 仅测试/调试用：清除标记，下次进入重新走欢迎流程 */
export function resetWelcomeSeen(): void {
  memoryWelcomed = false
  try {
    window.localStorage.removeItem(FIRST_VISIT_KEY)
  } catch {
    /* 忽略 */
  }
}
