<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useAssistantStore } from '@/stores/assistant'
import { useChatStore } from '@/stores/chat'
import ChatWindow from './ChatWindow.vue'
import Icon from './Icon.vue'

const route = useRoute()
const { t } = useI18n()
const assistant = useAssistantStore()
const chat = useChatStore()

const fabEl = ref<HTMLElement | null>(null)
const panelEl = ref<HTMLElement | null>(null)
const cwRef = ref<InstanceType<typeof ChatWindow> | null>(null)

/* 拉伸动画的展开标记：跟随 store 的 phase 状态机，任何入口打开都走同一段动画 */
const expanded = ref(false)
let openTimer: ReturnType<typeof setTimeout> | null = null
let closeTimer: ReturnType<typeof setTimeout> | null = null

const OPEN_MS = 600
const CLOSE_MS = 400

/* 全站常显；聊天页本身就是完整对话界面，不重复提供 */
const fabVisible = computed(() => !route.path.startsWith('/chat') && !route.path.startsWith('/admin'))

function toggleFab() {
  const el = fabEl.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  assistant.open(rect.left + rect.width / 2, rect.top + rect.height / 2)
}

function closePanel() {
  assistant.close()
}

/* 动画时序全部挂在 phase 状态机上：打开（600ms 扩散）/ 关闭（400ms 缩回） */
watch(() => assistant.phase, phase => {
  if (phase === 'opening') {
    expanded.value = false
    /* 双 rAF：确保初始 clip-path(circle 0) 先渲染，再过渡到 150% */
    requestAnimationFrame(() => requestAnimationFrame(() => { expanded.value = true }))
    if (openTimer) clearTimeout(openTimer)
    openTimer = setTimeout(() => assistant.markOpened(), OPEN_MS)
    nextTick(() => panelEl.value?.focus())
  }
  if (phase === 'closing') {
    expanded.value = false
    if (closeTimer) clearTimeout(closeTimer)
    closeTimer = setTimeout(() => {
      assistant.markClosed()
      /* 焦点回到触发按钮 */
      fabEl.value?.focus()
    }, CLOSE_MS)
  }
})

/* 面板打开时锁背景滚动（fixed 面板不影响页面滚动位置，关闭后原位保持） */
watch(() => assistant.phase, phase => {
  document.body.style.overflow = phase !== 'closed' ? 'hidden' : ''
})

/* 预置输入（分类 prompt / 搜索词）在展开完成后作为首条用户消息发出 */
watch(() => assistant.phase, phase => {
  if (phase === 'open' && assistant.pendingText) {
    const text = assistant.pendingText
    assistant.pendingText = ''
    void chat.sendText(text).then(() => cwRef.value?.scrollBottom())
  }
})

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && assistant.phase !== 'closed') closePanel()
}

defineExpose({ openFromEvent: (event?: MouseEvent, opts?: { presetText?: string; presetRhythm?: 'relaxed' | 'intensive' }) => assistant.openFromEvent(event, opts ?? {}) })

onMounted(() => window.addEventListener('keydown', onKeydown))
onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown)
  document.body.style.overflow = ''
  if (openTimer) clearTimeout(openTimer)
  if (closeTimer) clearTimeout(closeTimer)
})

const quickAsks = computed(() => [t('assistant.q1'), t('assistant.q2'), t('assistant.q3'), t('assistant.q4')])
const overlayStyle = computed(() => ({ '--assistant-ox': `${assistant.origin.x}px`, '--assistant-oy': `${assistant.origin.y}px` }))
</script>

<template>
  <!-- 悬浮入口：沿用原底部导航中间的 AI 球外观，右下角常显 -->
  <button
    v-show="fabVisible"
    ref="fabEl"
    type="button"
    class="assistant-fab"
    :class="{ 'assistant-fab--hidden': assistant.phase !== 'closed' }"
    :aria-label="t('assistant.title')"
    :aria-expanded="assistant.phase !== 'closed'"
    @click="toggleFab"
  >
    <span class="assistant-fab__ball" aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 4h16v12H9l-5 4V4Zm4 4h8M8 12h5" /></svg>
    </span>
  </button>

  <!-- 全屏对话面板：clip-path 圆形扩散 -->
  <div
    v-if="assistant.phase !== 'closed'"
    ref="panelEl"
    class="assistant-panel"
    :class="{ 'assistant-panel--expanded': expanded, 'assistant-panel--closing': assistant.phase === 'closing' }"
    :style="overlayStyle"
    role="dialog"
    aria-modal="true"
    tabindex="-1"
    :aria-label="t('assistant.title')"
  >
    <div class="assistant-panel__content">
      <header class="assistant-panel__head">
        <h2 class="assistant-panel__title">{{ t('assistant.title') }}</h2>
        <button type="button" class="assistant-panel__new" @click="assistant.startNew()">
          <Icon name="plus" :size="15" /> {{ t('chat.newConv') }}
        </button>
        <button type="button" class="assistant-panel__close" :aria-label="t('assistant.close')" @click="closePanel">
          <Icon name="close" :size="16" />
        </button>
      </header>
      <div class="assistant-panel__body">
        <ChatWindow ref="cwRef" mode="fullscreen" :greeting="t('assistant.greeting')" :quick-asks="quickAsks" />
      </div>
    </div>
  </div>
</template>

<style scoped>
/* —— 悬浮球：沿用原 tabbar AI 球的材质与尺寸 —— */
.assistant-fab {
  position: fixed;
  right: 16px;
  /* 距底 16px + 导航高度（64px 悬浮胶囊，底偏移 8px 已含在内不重叠） */
  bottom: calc(env(safe-area-inset-bottom, 0px) + 80px);
  z-index: 70;
  width: 56px; height: 56px;
  padding: 0;
  display: grid; place-items: center;
  border: 0; background: transparent;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
  transition: opacity 300ms var(--ease-out);
}
.assistant-fab--hidden { opacity: 0; pointer-events: none; }
.assistant-fab__ball {
  width: 56px; height: 56px;
  display: grid; place-items: center;
  border: 4px solid var(--mini-bg);
  border-radius: 50%;
  background: var(--mini-primary);
  color: #ffffff;
  box-shadow: 0 6px 16px rgba(20, 103, 230, 0.24);
  transition: transform var(--dur-fast) var(--ease-out), background var(--dur-fast);
}
.assistant-fab__ball svg { width: 24px; height: 24px; }
.assistant-fab:active .assistant-fab__ball { background: var(--mini-primary-deep); transform: scale(0.96); }
.assistant-fab:focus-visible { outline: 2px solid var(--mini-primary-deep); outline-offset: 2px; border-radius: 50%; }
@media (hover: hover) and (pointer: fine) {
  .assistant-fab:hover .assistant-fab__ball { background: var(--mini-primary-deep); }
}

/* —— 全屏面板：clip-path 圆形扩散（不用 width/height 过渡，避免掉帧） —— */
.assistant-panel {
  position: fixed; inset: 0;
  z-index: 90;
  background: var(--paper);
  clip-path: circle(0px at var(--assistant-ox) var(--assistant-oy));
  outline: none;
  display: flex; flex-direction: column;
}
.assistant-panel--expanded {
  clip-path: circle(150% at var(--assistant-ox) var(--assistant-oy));
  transition: clip-path 600ms cubic-bezier(0.22, 1, 0.36, 1);
}
.assistant-panel--closing {
  clip-path: circle(0px at var(--assistant-ox) var(--assistant-oy));
  transition: clip-path 400ms cubic-bezier(0.22, 1, 0.36, 1);
}
/* 面板内容在动画进行到 40%（约 240ms）时开始淡入，不等扩散结束 */
.assistant-panel__content {
  flex: 1; min-height: 0;
  display: flex; flex-direction: column;
  opacity: 0;
}
.assistant-panel--expanded .assistant-panel__content {
  opacity: 1;
  transition: opacity 260ms ease 240ms;
}
.assistant-panel--closing .assistant-panel__content { transition: opacity 120ms ease; }

.assistant-panel__head {
  flex: none;
  display: flex; align-items: center; gap: 8px;
  padding: 10px 14px;
  background: var(--paper);
  border-bottom: 1px solid var(--line-soft);
}
.assistant-panel__title {
  flex: 1; min-width: 0;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  font-family: var(--font-display); font-weight: 800; font-size: 16px;
  color: var(--ink-900);
}
.assistant-panel__new, .assistant-panel__close {
  flex: none;
  display: inline-flex; align-items: center; gap: 5px;
  min-height: 44px; padding: 0 12px;
  border: 1px solid var(--line-strong); border-radius: 11px;
  background: var(--surface);
  color: var(--ink-800); font-size: 12px; font-weight: 700;
  cursor: pointer;
}
.assistant-panel__close { width: 44px; padding: 0; justify-content: center; }
.assistant-panel__new:hover, .assistant-panel__close:hover { background: var(--jade-050); border-color: var(--jade-300); }
.assistant-panel__body { flex: 1; min-height: 0; max-width: var(--app-max); width: 100%; margin: 0 auto; }

/* —— 降级：prefers-reduced-motion 时 200ms 淡入淡出，不做扩散 —— */
@media (prefers-reduced-motion: reduce) {
  .assistant-panel {
    clip-path: none !important;
    transition: opacity 200ms ease !important;
  }
  .assistant-panel--expanded, .assistant-panel--closing {
    transition-duration: 200ms !important;
  }
  .assistant-panel--closing { opacity: 0; }
  .assistant-panel__content, .assistant-panel--expanded .assistant-panel__content {
    opacity: 1 !important;
    transition: none !important;
  }
  .assistant-fab { transition-duration: 200ms; }
}
</style>
