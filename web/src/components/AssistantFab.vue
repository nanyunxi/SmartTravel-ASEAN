<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()

/* 全站常显；聊天页本身就是完整对话界面，不重复提供。
   鉴权页（首访引导 / 登录 / 注册）同样不提供：悬浮球会压在主 CTA 与底部入口上，
   把用户带离正在填的表单。 */
const AUTH_PATHS = ['/welcome', '/login', '/register']
const fabVisible = computed(() => !route.path.startsWith('/chat') && !route.path.startsWith('/admin') && !AUTH_PATHS.includes(route.path))

/* 悬浮球与「开始规划」等入口统一：直接进入独立 AI 对话页，不再原地展开覆盖面板。 */
function openChat() {
  void router.push('/chat/new')
}
</script>

<template>
  <!-- 悬浮入口：沿用原底部导航中间的 AI 球外观，右下角常显 -->
  <button
    v-show="fabVisible"
    type="button"
    class="assistant-fab"
    :aria-label="t('assistant.title')"
    @click="openChat"
  >
    <span class="assistant-fab__ball" aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 4h16v12H9l-5 4V4Zm4 4h8M8 12h5" /></svg>
    </span>
  </button>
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
</style>
