<script setup lang="ts">
import { onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { i18n } from '@/i18n'
import type { Locale } from '@/api/types'
import Icon from '@/components/Icon.vue'

const route = useRoute()
const router = useRouter()
let saved: Locale | null = null

/* 管理端按设计文档使用中文（开发文档 §3.1），离开时恢复用户语言 */
onMounted(() => {
  saved = i18n.global.locale.value as Locale
  if (saved !== 'zh-CN') i18n.global.locale.value = 'zh-CN'
})
onUnmounted(() => {
  if (saved && saved !== 'zh-CN') i18n.global.locale.value = saved
})

const tabs = [
  { path: '/admin/facts', key: 'admin.facts', icon: 'doc' },
  { path: '/admin/imports', key: 'admin.imports', icon: 'download' },
  { path: '/admin/feedback', key: 'admin.feedback', icon: 'flag' },
  { path: '/admin/eval', key: 'admin.eval', icon: 'spark' }
]
</script>

<template>
  <div class="adm">
    <header class="adm__top">
      <div class="adm__brand">
        <span class="seal">管</span>
        <b>{{ $t('admin.title') }}</b>
        <span class="adm__sub">智游东盟 · 台账与评测</span>
      </div>
      <button class="btn btn--ghost btn--sm" @click="router.push('/')"><Icon name="back" :size="14" /> {{ $t('admin.back') }}</button>
    </header>
    <nav class="adm__nav">
      <button
        v-for="t in tabs" :key="t.path"
        class="adm__tab"
        :class="{ 'adm__tab--on': route.path === t.path }"
        @click="router.push(t.path)"
      >
        <Icon :name="t.icon" :size="15" /> {{ $t(t.key) }}
      </button>
    </nav>
    <main class="adm__main">
      <router-view />
    </main>
  </div>
</template>

<style scoped>
.adm { min-height: 100vh; background: var(--paper); }
.adm__top {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 14px 20px;
  background: linear-gradient(150deg, var(--ink-800), var(--ink-950));
  color: var(--text-inverse);
  position: sticky; top: 0; z-index: 50;
}
.adm__brand { display: flex; align-items: center; gap: 10px; }
.adm__brand b { font-family: var(--font-display); font-size: 17px; font-weight: 900; }
.adm__sub { font-size: 11px; opacity: 0.65; }
.adm__top .btn--ghost { background: rgba(255,255,255,0.08); border-color: rgba(255,255,255,0.22); color: var(--text-inverse); }
.adm__nav {
  display: flex; gap: 4px; padding: 10px 16px;
  background: var(--surface); border-bottom: 1px solid var(--line-soft);
  position: sticky; top: 58px; z-index: 49;
  overflow-x: auto;
}
.adm__tab {
  display: inline-flex; align-items: center; gap: 6px;
  border: 1.5px solid transparent; background: none;
  border-radius: 999px; padding: 7px 15px;
  font-size: 13px; font-weight: 700; color: var(--text-2);
  cursor: pointer; white-space: nowrap;
  transition: all var(--dur-fast);
}
.adm__tab:hover { background: var(--jade-050); color: var(--jade-700); }
.adm__tab--on { background: var(--ink-800); color: var(--text-inverse); }
.adm__main { max-width: 1200px; margin: 0 auto; padding: 18px 16px 60px; }
</style>