<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useNavigationStore, type TabKey } from '@/stores/navigation'

const route = useRoute()
const router = useRouter()
const navigation = useNavigationStore()
const { t } = useI18n()

const tabs = computed(() => [
  { key: 'home', path: '/', icon: 'home', label: t('nav.home') },
  { key: 'destinations', path: '/destinations', icon: 'destination', label: t('nav.destinations') },
  // plan 标签固定回行程主页 /trips：不再用 lastPath 跳到最近浏览的 /itinerary/:id
  //（旧逻辑让"点行程"直接落进最近生成的行程表，行程主页反而进不去，返回栈也乱）
  { key: 'plan', path: '/trips', icon: 'plan', label: t('nav.plan'), alwaysRoot: true },
  { key: 'me', path: '/me', icon: 'me', label: t('nav.me') }
])
const active = computed(() => {
  const path = route.path
  if (path.startsWith('/destinations')) return 'destinations'
  if (path === '/') return 'home'
  if (path.startsWith('/itinerary') || path.startsWith('/share') || path.startsWith('/offline') || path.startsWith('/trips')) return 'plan'
  if (path.startsWith('/me')) return 'me'
  return ''
})
const iconPaths: Record<string, string> = {
  home: 'M3 11.5 12 4l9 7.5M5.5 10v10h13V10M9.5 20v-6h5v6',
  destination: 'M12 21s6-5.2 6-11a6 6 0 1 0-12 0c0 5.8 6 11 6 11Zm0-8.5a2.5 2.5 0 1 1 0-5 2.5 2.5 0 0 1 0 5Z',
  plan: 'M6 3h9l4 4v14H6V3Zm9 0v5h4M9 12h7M9 16h7',
  me: 'M12 4a4 4 0 1 1 0 8 4 4 0 0 1 0-8Zm0 10c4.4 0 8 2.2 8 5v1H4v-1c0-2.8 3.6-5 8-5Z'
}

function openTab(tab: { key: string; path: string; alwaysRoot?: boolean }) {
  const key = tab.key as TabKey
  // alwaysRoot 的标签（行程）一律回标签根；其余标签保留"从哪离开回哪去"的记忆行为
  // （home 标签的 lastPath 让「首页」可回到上次对话，见 router 内注释）。
  const target = tab.alwaysRoot || active.value === key ? tab.path : navigation.lastPath(key)
  void router.push(target)
}
</script>

<template>
  <nav class="tabbar float-capsule" :aria-label="t('nav.label')">
    <div class="tabbar__tabs">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        type="button"
        class="tabbar__item"
        :class="{ 'tabbar__item--on': active === tab.key }"
        :aria-label="tab.label"
        :aria-current="active === tab.key ? 'page' : undefined"
        @click="openTab(tab)"
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="iconPaths[tab.icon]" /></svg>
        <span>{{ tab.label }}</span>
      </button>
    </div>
  </nav>
</template>

<style scoped>
/* 形状与材质来自全局 .float-capsule（悬浮胶囊 + 毛玻璃 + 降级链） */
.tabbar__tabs {
  display: flex;
  align-items: stretch;
  width: 100%;
  height: 64px;
}
.tabbar__item {
  flex: 1; min-width: 48px; min-height: 48px; max-width: 25%;
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px;
  padding: 2px 4px;
  border: 0; border-radius: 32px; background: transparent;
  color: var(--mini-text-2);
  font-size: 11px; font-weight: 600; line-height: 1.2;
  white-space: nowrap; cursor: pointer;
  transition: transform var(--mini-dur-fast) var(--mini-ease-out), background var(--mini-dur-fast), color var(--mini-dur-fast);
}
.tabbar__item svg { width: 22px; height: 22px; flex: none; }
.tabbar__item span { max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
.tabbar__item--on { color: var(--mini-primary-deep); }
.tabbar__item:focus-visible { outline: 2px solid var(--mini-primary-deep); outline-offset: 2px; }
@media (hover: hover) and (pointer: fine) {
  .tabbar__item:hover { background: var(--mini-primary-soft); color: var(--mini-primary-deep); }
}
.tabbar__item:active { background: var(--mini-primary-soft); }
</style>
