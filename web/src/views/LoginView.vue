<script setup lang="ts">
import { ref } from 'vue'
import AuthLayout from '@/components/auth/AuthLayout.vue'
import { USE_HTTP } from '@/api/client'
import { demoAccounts, type DemoAccount } from '@/api/mock/demoAccounts'

/* 演示账号只在 mock 模式渲染（VITE_USE_MOCK 缺省 / true）；
   真实后端模式下这个区块不存在，登录页 chunk 里也没有 demo 凭据字面量。 */
const accounts: DemoAccount[] = USE_HTTP ? [] : demoAccounts()
const layout = ref<{ fill: (email: string, password: string) => void } | null>(null)
</script>

<template>
  <AuthLayout
    ref="layout"
    mode="login"
    title-key="app.name"
    tagline-key="app.tagline"
    card-title-key="auth.login"
    submit-key="auth.submitLogin"
    switch-key="auth.switchToRegister"
    switch-to="/register"
    guest-back
  >
    <!-- 辅助层级：无阴影、无卡片标题块，权重明显低于登录卡 -->
    <template #extra>
      <div v-if="!USE_HTTP" class="demo">
        <div class="demo__title">{{ $t('auth.demoAccounts') }}</div>
        <ul class="demo__list">
          <li v-for="a in accounts" :key="a.email">
            <button type="button" class="demo__acc" @click="layout?.fill(a.email, a.password)">
              <b>{{ $t(a.labelKey) }}</b>
              <span>{{ a.email }}</span>
            </button>
          </li>
        </ul>
      </div>
    </template>
  </AuthLayout>
</template>

<style scoped>
.demo { margin-top: 14px; padding: 12px 14px; background: var(--paper-2); border-radius: var(--r-md); }
.demo__title { font-size: 12.5px; font-weight: 700; color: var(--text-3); margin-bottom: 8px; }
.demo__list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.demo__acc {
  display: flex; justify-content: space-between; align-items: center; gap: 8px;
  width: 100%; min-height: 44px; padding: 6px 11px;
  border: 1px solid var(--line-strong); background: var(--surface);
  border-radius: var(--r-sm); text-align: left; cursor: pointer;
  transition: border-color var(--dur-fast), background var(--dur-fast);
}
.demo__acc:hover { border-color: var(--jade-400); background: var(--jade-050); }
.demo__acc b { font-size: 13px; color: var(--ink-800); }
.demo__acc span { font-size: 11.5px; color: var(--text-3); font-family: var(--font-mono); }
</style>
