import { defineStore } from 'pinia'
import { ref } from 'vue'
import { useAuthStore } from './auth'
import { useChatStore } from './chat'
import { api } from '@/api/client'

/* 悬浮助手：单一状态机驱动「按钮 → 拉伸 → 全屏对话 → 缩回」，
   所有入口共用同一 phase / origin / 会话，避免各入口动画分裂 */
const LAST_CONV_KEY = 'zhiyou.v1.assistant.lastConv'

export type AssistantPhase = 'closed' | 'opening' | 'open' | 'closing'

export const useAssistantStore = defineStore('assistant', () => {
  const phase = ref<AssistantPhase>('closed')
  /* 扩散原点：触发按钮自身的中心（px，视口坐标） */
  const origin = ref({ x: 0, y: 0 })
  /* 入口带来的预置输入（分类 prompt / 搜索词），面板展开后作为首条用户消息发送 */
  const pendingText = ref('')
  const pendingRhythm = ref<'relaxed' | 'intensive' | null>(null)

  async function open(x: number, y: number, opts: { presetText?: string; presetRhythm?: 'relaxed' | 'intensive' } = {}) {
    if (phase.value !== 'closed') return
    const chat = useChatStore()
    /* 游客先取游客令牌，避免首条消息 GUEST_INVALID 回滚 */
    const auth = useAuthStore()
    if (!auth.isLoggedIn && !api.hasGuestToken()) {
      await api.guestSession().catch(() => { /* 失败由发送链路统一处理 */ })
    }
    pendingText.value = opts.presetText?.trim() ?? ''
    pendingRhythm.value = opts.presetRhythm ?? null
    /* 带预置输入的入口 → 开新会话（与旧行为一致）；纯入口（FAB 等）→ 接着上次对话 */
    if (pendingText.value || !chat.conv) {
      const savedId = Number(localStorage.getItem(LAST_CONV_KEY) ?? 0)
      await chat.open(pendingText.value ? undefined : (savedId || undefined))
    }
    if (chat.conv) {
      if (pendingRhythm.value) {
        chat.conv.slots.rhythm = pendingRhythm.value
        void Promise.resolve(api.saveConversation(chat.conv)).catch(() => { /* 槽位回写失败不打断打开 */ })
      }
      localStorage.setItem(LAST_CONV_KEY, String(chat.conv.id))
    }
    origin.value = { x, y }
    phase.value = 'opening'
  }

  function markOpened() {
    if (phase.value === 'opening') phase.value = 'open'
  }

  function close() {
    if (phase.value === 'opening' || phase.value === 'open') phase.value = 'closing'
  }

  function markClosed() {
    if (phase.value === 'closing') phase.value = 'closed'
  }

  /* 各入口统一入口：以触发按钮自身中心为扩散原点；无事件时回退悬浮球位置 */
  function openFromEvent(event: MouseEvent | undefined, opts: { presetText?: string; presetRhythm?: 'relaxed' | 'intensive' } = {}) {
    const target = (event?.currentTarget ?? null) as HTMLElement | null
    let x: number
    let y: number
    if (target) {
      const rect = target.getBoundingClientRect()
      x = rect.left + rect.width / 2
      y = rect.top + rect.height / 2
    } else {
      x = window.innerWidth - 44
      y = window.innerHeight - 108
    }
    open(x, y, opts)
  }

  /* 「开始新对话」入口：清空当前上下文，建新会话（内容保留在会话列表里） */
  function startNew() {
    const chat = useChatStore()
    void chat.open().then(c => { if (c) localStorage.setItem(LAST_CONV_KEY, String(c.id)) })
    pendingText.value = ''
    pendingRhythm.value = null
  }

  return { phase, origin, pendingText, pendingRhythm, open, openFromEvent, markOpened, close, markClosed, startNew }
})
