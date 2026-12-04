<script setup lang="ts">
import { ref, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { markWelcomeSeen } from '@/utils/firstVisit'
import KarstScene from '@/components/KarstScene.vue'
import AseanBand from '@/components/AseanBand.vue'
import LangSwitch from '@/components/LangSwitch.vue'
import Icon from '@/components/Icon.vue'

/* 首次进入的登录页（移动端）：
   - 顶部品牌区 + 同屏登录表单，减少一次跳转；
   - 「先随便逛逛」写入已访问标记后进首页，不影响游客演示；
   - 已登录用户不会进入本页（路由守卫拦截）。 */
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const ui = useUiStore()

const email = ref('')
const password = ref('')
const busy = ref(false)
const error = ref('')
const showPassword = ref(false)

const canSubmit = computed(() => !!email.value.trim() && !!password.value)
const nextPath = computed(() => (route.query.next as string) || '/')

async function submit() {
  if (!canSubmit.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    await auth.login(email.value.trim(), password.value)
    markWelcomeSeen()
    ui.toastKey('auth.welcome', 'success')
    router.replace(nextPath.value)
  } catch (e) {
    error.value = (e as { error?: { message?: string } })?.error?.message ?? ''
    ui.errToast(e)
  } finally {
    busy.value = false
  }
}

/* 先逛逛：标记已访问并放行，保留游客模式 */
function skip() {
  markWelcomeSeen()
  router.replace(nextPath.value)
}

function goRegister() {
  router.push({ path: '/register', query: { next: nextPath.value } })
}
</script>

<template>
  <div class="welcome">
    <AseanBand />
    <header class="welcome__hero">
      <div class="welcome__herotext">
        <span class="seal seal--lg">智游</span>
        <h1>{{ $t('app.name') }}</h1>
        <p>{{ $t('app.tagline') }}</p>
      </div>
      <KarstScene band class="welcome__scene" />
    </header>

    <div class="welcome__body">
      <LangSwitch class="welcome__lang" />

      <section class="welcome__card card anim-fade-up">
        <h2 class="welcome__title">{{ $t('welcome.title') }}</h2>
        <p class="welcome__desc">{{ $t('welcome.desc') }}</p>

        <label class="welcome__label" for="welcome-email">{{ $t('auth.email') }}</label>
        <input
          id="welcome-email" v-model="email" class="field welcome__field"
          type="email" inputmode="email" autocomplete="username"
          autocapitalize="off" spellcheck="false"
          placeholder="you@example.com" enterkeyhint="next"
        />

        <label class="welcome__label" for="welcome-password">{{ $t('auth.password') }}</label>
        <div class="welcome__pw">
          <input
            id="welcome-password" v-model="password" class="field welcome__field"
            :type="showPassword ? 'text' : 'password'"
            autocomplete="current-password"
            :placeholder="$t('auth.passwordPlaceholder')" enterkeyhint="go"
            @keydown.enter="submit"
          />
          <button
            type="button" class="welcome__pwtoggle"
            :aria-label="showPassword ? $t('welcome.hidePassword') : $t('welcome.showPassword')"
            :aria-pressed="showPassword"
            @click="showPassword = !showPassword"
          >
            {{ showPassword ? $t('welcome.hidePassword') : $t('welcome.showPassword') }}
          </button>
        </div>

        <p v-if="error" class="welcome__error"><Icon name="warn" :size="13" /> {{ error }}</p>

        <button
          type="button" class="btn btn--primary btn--block welcome__submit"
          :disabled="busy || !canSubmit" @click="submit"
        >
          <Icon name="user" :size="15" />
          {{ busy ? $t('common.loading') : $t('welcome.signIn') }}
        </button>

        <button type="button" class="welcome__switch" @click="goRegister">
          {{ $t('auth.switchToRegister') }}
        </button>
      </section>

      <button type="button" class="welcome__skip" @click="skip">
        {{ $t('welcome.skip') }}
        <Icon name="chevron" :size="14" />
      </button>

      <p class="welcome__hint">{{ $t('home.guestHint') }}</p>
    </div>
  </div>
</template>

<style scoped>
.welcome { min-height: 100vh; display: flex; flex-direction: column; background: var(--paper); }
.welcome__hero { position: relative; overflow: hidden; background: var(--paper); }
.welcome__scene { display: block; width: 100%; height: 96px; }
.welcome__herotext { position: relative; z-index: 2; padding: 16px 20px 10px; display: flex; flex-direction: column; gap: 4px; color: var(--ink-900); }
.welcome__herotext h1 { font-size: 24px; font-weight: 800; margin-top: 6px; }
.welcome__herotext p { font-size: 13px; color: var(--text-2); }

.welcome__body {
  flex: 1;
  width: 100%;
  max-width: var(--app-max);
  margin: 0 auto;
  padding: 10px 16px calc(24px + env(safe-area-inset-bottom));
  display: flex; flex-direction: column;
}
.welcome__lang { margin-bottom: 12px; }
.welcome__card { padding: 18px 16px; }
.welcome__title { font-size: 18px; font-weight: 800; color: var(--ink-900); }
.welcome__desc { margin-top: 6px; font-size: 12.5px; color: var(--text-3); line-height: 1.6; }
.welcome__label { display: block; font-size: 12px; font-weight: 700; color: var(--text-2); margin: 14px 0 6px; }

/* 16px 输入字号：iOS 聚焦时不触发自动放大 */
.welcome__field { font-size: 16px; }
.welcome__pw { position: relative; }
.welcome__pw .welcome__field { padding-right: 64px; }
.welcome__pwtoggle {
  position: absolute; right: 6px; top: 50%; transform: translateY(-50%);
  min-width: 56px; min-height: 36px; padding: 0 6px;
  border: 0; background: transparent; color: var(--jade-700);
  font-size: 12px; font-weight: 700; cursor: pointer;
}
.welcome__error { display: flex; align-items: center; gap: 6px; margin-top: 10px; color: var(--cinnabar); font-size: 12.5px; }
.welcome__submit { margin-top: 18px; }
.welcome__switch {
  display: flex; align-items: center; justify-content: center;
  width: 100%; min-height: 44px; margin-top: 6px;
  border: none; background: none; color: var(--jade-700);
  font-size: 13px; font-weight: 600; cursor: pointer;
}
.welcome__skip {
  display: flex; align-items: center; justify-content: center; gap: 4px;
  width: 100%; min-height: 48px; margin-top: 14px;
  border: none; background: none; color: var(--text-3);
  font-size: 13.5px; font-weight: 600; cursor: pointer;
}
.welcome__skip:active { color: var(--jade-700); }
.welcome__hint { margin-top: 2px; text-align: center; font-size: 11.5px; color: var(--text-3); line-height: 1.6; }
</style>
