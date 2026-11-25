<script setup lang="ts">
import { ref, computed } from 'vue'
import { useRouter } from 'vue-router'
import { Switch as VanSwitch } from 'vant'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useLocaleStore } from '@/stores/locale'
import { useUiStore } from '@/stores/ui'
import LangSwitch from '@/components/LangSwitch.vue'
import Icon from '@/components/Icon.vue'

const router = useRouter()
const auth = useAuthStore()
const localeStore = useLocaleStore()
const ui = useUiStore()

const flags = ref(api.demoFlags())
const name = ref(auth.user?.display_name ?? '')
const quotaUsed = computed(() => api.anonQuotaUsed())

function setFlag(key: 'mapQuotaExhausted' | 'llmTimeout', v: boolean) {
  api.setDemoFlag(key, v)
  flags.value = api.demoFlags()
}
function saveName() {
  if (!auth.isLoggedIn) return
  auth.patch({ display_name: name.value.trim() || auth.user!.display_name })
  ui.toastKey('me.saved', 'success')
}
function toggleMemory(v: boolean) {
  if (!auth.isLoggedIn) return
  auth.patch({ memory_enabled: v })
}
async function reset() {
  const ok = await ui.confirm('', resetText())
  if (!ok) return
  api.resetDemo()
  auth.refresh()
  flags.value = api.demoFlags()
  ui.toastKey('me.saved', 'success')
  router.push('/')
}
function resetText() {
  return localeStore.locale === 'zh-CN' ? '清空本地所有演示数据并恢复种子？'
    : localeStore.locale === 'vi-VN' ? 'Xóa toàn bộ dữ liệu demo cục bộ và khôi phục hạt giống?'
      : localeStore.locale === 'th-TH' ? 'ล้างข้อมูลสาธิตในเครื่องทั้งหมดและคืนค่าเริ่มต้น?'
        : 'Clear all local demo data and restore seeds?'
}
function logout() {
  auth.logout()
  router.push('/')
}
</script>

<template>
  <div class="me">
    <header class="topbar"><div class="topbar__title">{{ $t('me.title') }}</div></header>
    <div class="me__body">
      <!-- 身份卡 -->
      <section class="me__id card">
        <span class="seal seal--lg">{{ auth.isLoggedIn ? (auth.user?.display_name ?? 'U').slice(0, 1).toUpperCase() : '客' }}</span>
        <div class="me__idtext">
          <b>{{ auth.isLoggedIn ? auth.user?.display_name : $t('me.guest') }}</b>
          <span>{{ auth.isLoggedIn ? auth.user?.email : $t('home.guestHint') }}</span>
        </div>
        <button v-if="!auth.isLoggedIn" class="btn btn--primary btn--sm" @click="router.push('/login')">{{ $t('auth.login') }}</button>
        <span v-else class="tag" :class="auth.isAdmin ? 'tag--danger' : 'tag--jade'">{{ auth.user?.role }}</span>
      </section>

      <!-- 语言 -->
      <section class="me__sec card">
        <div class="me__sectitle"><Icon name="globe" :size="15" /> {{ $t('me.language') }}</div>
        <LangSwitch />
        <p v-if="localeStore.isTh" class="me__notice">{{ $t('lang.thNotice') }}</p>
      </section>

      <!-- 偏好 -->
      <section v-if="auth.isLoggedIn" class="me__sec card">
        <div class="me__sectitle"><Icon name="user" :size="15" /> {{ $t('me.displayName') }}</div>
        <div class="me__namerow">
          <input v-model="name" class="field" />
          <button class="btn btn--ghost btn--sm" @click="saveName">{{ $t('me.save') }}</button>
        </div>
        <div class="me__memrow">
          <div>
            <b>{{ $t('me.memory') }}</b>
            <p>{{ $t('me.memoryDesc') }}</p>
          </div>
          <van-switch :model-value="auth.user?.memory_enabled ?? true" size="22px" @update:model-value="toggleMemory" />
        </div>
      </section>

      <!-- 演示开关 -->
      <section class="me__sec card">
        <div class="me__sectitle"><Icon name="spark" :size="15" /> {{ $t('me.demoTools') }}</div>
        <div class="me__flag">
          <div><b>{{ $t('me.mapQuota') }}</b><p>{{ $t('me.mapQuotaDesc') }}</p></div>
          <van-switch :model-value="flags.mapQuotaExhausted" size="22px" @update:model-value="v => setFlag('mapQuotaExhausted', v)" />
        </div>
        <div class="me__flag">
          <div><b>{{ $t('me.llmTimeout') }}</b><p>{{ $t('me.llmTimeoutDesc') }}</p></div>
          <van-switch :model-value="flags.llmTimeout" size="22px" @update:model-value="v => setFlag('llmTimeout', v)" />
        </div>
        <div class="me__quota">{{ $t('me.quotaUsed', { n: quotaUsed }) }}</div>
        <button class="btn btn--danger-ghost btn--sm me__reset" @click="reset"><Icon name="refresh" :size="14" /> {{ $t('me.resetDemo') }}</button>
      </section>

      <!-- 关于与入口 -->
      <section class="me__sec card">
        <div class="me__sectitle"><Icon name="doc" :size="15" /> {{ $t('me.about') }}</div>
        <p class="me__about">{{ $t('me.aboutText') }}</p>
        <div class="me__links">
          <button v-if="auth.isAdmin" class="btn btn--ink btn--sm" @click="router.push('/admin/facts')"><Icon name="admin" :size="14" /> {{ $t('me.adminEntry') }}</button>
          <button class="btn btn--ghost btn--sm" @click="router.push('/offline')"><Icon name="offline" :size="14" /> {{ $t('offline.title') }}</button>
          <button v-if="auth.isLoggedIn" class="btn btn--ghost btn--sm" @click="logout"><Icon name="back" :size="14" /> {{ $t('me.logout') }}</button>
        </div>
      </section>
      <p class="demo-note">{{ $t('app.demoNote') }}</p>
    </div>
  </div>
</template>

<style scoped>
.me__body { max-width: var(--app-max); margin: 0 auto; padding: 14px 14px 90px; display: flex; flex-direction: column; gap: 12px; }
.me__id { display: flex; align-items: center; gap: 13px; padding: 15px 16px; background: linear-gradient(150deg, var(--ink-800), var(--ink-950)); border: none; color: var(--text-inverse); }
.me__idtext { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.me__idtext b { font-size: 16px; font-family: var(--font-display); font-weight: 900; }
.me__idtext span { font-size: 11.5px; opacity: 0.75; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.me__sec { padding: 14px 16px; }
.me__sectitle { display: flex; align-items: center; gap: 7px; font-size: 13.5px; font-weight: 800; color: var(--ink-800); margin-bottom: 11px; }
.me__notice { font-size: 11.5px; color: var(--amber-deep); margin-top: 9px; }
.me__namerow { display: flex; gap: 8px; }
.me__memrow { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 14px; padding-top: 12px; border-top: 1px dashed var(--line-soft); }
.me__memrow b, .me__flag b { font-size: 13px; color: var(--text); display: block; }
.me__memrow p, .me__flag p { font-size: 11px; color: var(--text-3); margin-top: 1px; }
.me__flag { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 9px 0; border-bottom: 1px dashed var(--line-soft); }
.me__quota { font-size: 11.5px; color: var(--text-3); margin-top: 10px; }
.me__reset { margin-top: 10px; }
.me__about { font-size: 12.5px; color: var(--text-2); line-height: 1.7; margin-bottom: 12px; }
.me__links { display: flex; gap: 8px; flex-wrap: wrap; }
</style>