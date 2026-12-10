<script setup lang="ts">
import { useRoute, useRouter } from 'vue-router'
import AuthLayout from '@/components/auth/AuthLayout.vue'
import Icon from '@/components/Icon.vue'
import { markWelcomeSeen } from '@/utils/firstVisit'
import { safeNext } from '@/utils/safeNext'

/* 首次进入的登录页（移动端）：
   - 顶部品牌区 + 同屏登录表单，减少一次跳转；
   - 「先随便逛逛」写入已访问标记后进首页，不影响游客演示；
   - 已登录用户不会进入本页（路由守卫拦截）。 */
const route = useRoute()
const router = useRouter()

/* 先逛逛：标记已访问并放行，保留游客模式 */
function skip() {
  markWelcomeSeen()
  router.replace(safeNext(route.query.next))
}
</script>

<template>
  <AuthLayout
    mode="login"
    title-key="app.name"
    tagline-key="app.tagline"
    card-title-key="welcome.title"
    desc-key="welcome.desc"
    submit-key="welcome.signIn"
    switch-key="auth.switchToRegister"
    switch-to="/register"
  >
    <template #footer>
      <button type="button" class="skip" @click="skip">
        {{ $t('welcome.skip') }}
        <Icon name="chevron" :size="14" />
      </button>
    </template>
    <template #hint>
      <p class="hint">{{ $t('home.guestHint') }}</p>
    </template>
  </AuthLayout>
</template>

<style scoped>
.skip {
  display: flex; align-items: center; justify-content: center; gap: 4px;
  width: 100%; min-height: 48px;
  border: none; background: none; color: var(--text-3);
  font-size: 13.5px; font-weight: 600; cursor: pointer;
}
.skip:active { color: var(--jade-700); }
.hint { margin-top: 2px; text-align: center; font-size: 11.5px; color: var(--text-3); line-height: 1.6; }
</style>
