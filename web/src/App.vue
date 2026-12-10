<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { useUiStore } from '@/stores/ui'
import { useAuthStore } from '@/stores/auth'
import { useNavigationStore } from '@/stores/navigation'
import { USE_HTTP } from '@/api/client'
import { httpMirror } from '@/api/httpMirror'
import TabBar from '@/components/TabBar.vue'
import AssistantFab from '@/components/AssistantFab.vue'
import WaypointPlacementSheet from '@/components/WaypointPlacementSheet.vue'

const route = useRoute()
const ui = useUiStore()
const auth = useAuthStore()
const navigation = useNavigationStore()
const showTabbar = computed(() => ['/', '/news', '/trips', '/me'].includes(route.path) || route.path.startsWith('/destinations'))
/* 泰语内容回退提示：行程 / 分享 / 离线 / 对话这些内容层视图在各自内容区顶部用 ContentLocaleNotice
   （content.thFallbackNotice），这里不再重复；对照卡（/itinerary/:id/local-card）是中文卡片，不提示 */
const CONTENT_ROUTES = /^\/(itinerary|share|offline|chat)(\/|$)/
const showThNotice = computed(() => auth.isTh && !route.path.startsWith('/admin') && route.path !== '/me' && !CONTENT_ROUTES.test(route.path))
/* 后端不可用（仅真实后端模式）：任一请求遇到网络失败、网关错误页或非法响应即置位，之后有请求成功才清除。
   不自动回退到演示数据，提示里写明切回方法 */
const backendDown = computed(() => USE_HTTP && !httpMirror.backendAvailable)
/* out-in 转场：旧页移除到新页插入之间文档高度可能不塌陷，旧页滚动位置会漏进新页，
   router 的滚动还原又落在旧页上会被冲掉；等新页插入后统一按返回栈记录的位置还原
   （无记录即新页，显式回顶部），并连续两帧校准（图片/字体就位前文档偏矮会被钳制）。
   首屏与同组件换参（城市↔区县）不触发转场，仍由 router 的 scrollBehavior 处理 */
function restoreScroll() {
  const y = navigation.scrollFor(route.fullPath)
  window.scrollTo(0, y)
  if (y) requestAnimationFrame(() => requestAnimationFrame(() => window.scrollTo(0, y)))
}
</script>

<template>
  <div class="app-frame">
    <div v-if="backendDown" class="backend-banner" role="alert" data-testid="backend-banner">
      <b>{{ $t('app.backendUnavailable') }}</b>
      <span>{{ $t('app.backendUnavailableHint') }}</span>
    </div>
    <div v-if="!ui.online && !route.path.startsWith('/offline')" class="offline-banner">{{ $t('app.offlineBanner') }}</div>
    <div v-if="showThNotice" class="th-notice">{{ $t('lang.thNotice') }}</div>
    <router-view v-slot="{ Component }">
      <transition name="page" mode="out-in" @enter="restoreScroll">
        <component :is="Component" />
      </transition>
    </router-view>
    <TabBar v-if="showTabbar" />
    <AssistantFab />
    <!-- 途经点放置询问（AI 推荐哪一天/哪个时段）：由 waypoints store 的 pending 触发 -->
    <WaypointPlacementSheet />
  </div>
</template>

<style scoped>
.backend-banner {
  display: flex; flex-direction: column; gap: 2px;
  padding: 8px 12px;
  background: var(--cinnabar-soft);
  border-bottom: 1px solid var(--cinnabar);
  color: var(--cinnabar-deep);
  font-size: 12px; line-height: 1.55;
}
.backend-banner b { font-size: 12.5px; }
.th-notice {
  background: var(--amber-soft);
  color: var(--amber-deep);
  font-size: 12px; font-weight: 600;
  text-align: center;
  padding: 6px 12px;
  border-bottom: 1px solid var(--amber);
}
</style>