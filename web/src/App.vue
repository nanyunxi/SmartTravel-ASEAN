<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { useUiStore } from '@/stores/ui'
import { useAuthStore } from '@/stores/auth'
import { useNavigationStore } from '@/stores/navigation'
import TabBar from '@/components/TabBar.vue'
import AssistantFab from '@/components/AssistantFab.vue'

const route = useRoute()
const ui = useUiStore()
const auth = useAuthStore()
const navigation = useNavigationStore()
const showTabbar = computed(() => ['/', '/news', '/trips', '/me'].includes(route.path) || route.path.startsWith('/destinations'))
const showThNotice = computed(() => auth.isTh && !route.path.startsWith('/admin') && route.path !== '/me')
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
    <div v-if="!ui.online && !route.path.startsWith('/offline')" class="offline-banner">{{ $t('app.offlineBanner') }}</div>
    <div v-if="showThNotice" class="th-notice">{{ $t('lang.thNotice') }}</div>
    <router-view v-slot="{ Component }">
      <transition name="page" mode="out-in" @enter="restoreScroll">
        <component :is="Component" />
      </transition>
    </router-view>
    <TabBar v-if="showTabbar" />
    <AssistantFab />
  </div>
</template>

<style scoped>
.th-notice {
  background: var(--amber-soft);
  color: var(--amber-deep);
  font-size: 12px; font-weight: 600;
  text-align: center;
  padding: 6px 12px;
  border-bottom: 1px solid var(--amber);
}
</style>