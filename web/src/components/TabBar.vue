<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import Icon from './Icon.vue'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const tabs = computed(() => {
  const base = [
    { key: 'home', path: '/', icon: 'home', label: 'nav.home' },
    { key: 'chat', path: '/chat', icon: 'chat', label: 'nav.chat' },
    { key: 'plan', path: '/trips', icon: 'doc', label: 'nav.plan' },
    { key: 'me', path: '/me', icon: 'user', label: 'nav.me' }
  ]
  if (auth.isAdmin) base.push({ key: 'admin', path: '/admin/facts', icon: 'admin', label: 'nav.admin' })
  return base
})
const active = computed(() => {
  const p = route.path
  if (p === '/') return 'home'
  if (p.startsWith('/chat')) return 'chat'
  if (p.startsWith('/itinerary') || p.startsWith('/share') || p.startsWith('/offline') || p.startsWith('/trips')) return 'plan'
  if (p.startsWith('/me')) return 'me'
  if (p.startsWith('/admin')) return 'admin'
  return ''
})
function go(path: string) {
  if (path === '/chat') {
    router.push('/chat/new')
  } else router.push(path)
}
</script>

<template>
  <nav class="tabbar">
    <button
      v-for="t in tabs" :key="t.key"
      class="tabbar__item"
      :class="{ 'tabbar__item--on': active === t.key }"
      @click="go(t.path)"
    >
      <Icon :name="t.icon" :size="19" />
      <span>{{ $t(t.label) }}</span>
    </button>
  </nav>
</template>

<style scoped>
.tabbar {
  position: fixed; bottom: 0; left: 50%; transform: translateX(-50%);
  width: 100%; max-width: var(--app-max);
  height: var(--tabbar-h);
  display: flex;
  background: color-mix(in srgb, var(--surface) 92%, transparent);
  backdrop-filter: blur(14px);
  border-top: 1px solid var(--line-soft);
  z-index: 60;
  padding-bottom: env(safe-area-inset-bottom);
}
.tabbar__item {
  flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 2px;
  border: none; background: none; cursor: pointer;
  color: var(--text-3); font-size: 10.5px; font-weight: 600;
  transition: color var(--dur-fast);
  position: relative;
}
.tabbar__item--on { color: var(--jade-700); }
.tabbar__item--on::before {
  content: ''; position: absolute; top: 0; left: 50%; transform: translateX(-50%);
  width: 26px; height: 3px; border-radius: 0 0 4px 4px;
  background: linear-gradient(90deg, var(--jade-400), var(--jade-600));
}
</style>