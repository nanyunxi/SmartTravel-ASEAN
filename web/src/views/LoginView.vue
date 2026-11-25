<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { useLocaleStore } from '@/stores/locale'
import { useUiStore } from '@/stores/ui'
import KarstScene from '@/components/KarstScene.vue'
import LangSwitch from '@/components/LangSwitch.vue'
import Icon from '@/components/Icon.vue'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const localeStore = useLocaleStore()
const ui = useUiStore()

const mode = ref<'login' | 'register'>('login')
const email = ref('')
const password = ref('')
const displayName = ref('')
const busy = ref(false)

const demoAccounts = [
  { email: 'admin@demo.zhiyou', key: 'auth.demoAdmin' },
  { email: 'user@demo.zhiyou', key: 'auth.demoUser' },
  { email: 'user_en@demo.zhiyou', key: 'auth.demoUserEn' }
]

function fillDemo(acc: string) {
  email.value = acc
  password.value = '123456'
  mode.value = 'login'
}

async function submit() {
  if (!email.value.trim() || !password.value) return
  busy.value = true
  try {
    if (mode.value === 'login') {
      auth.login(email.value.trim(), password.value)
    } else {
      auth.register(email.value.trim(), password.value, localeStore.locale, displayName.value.trim())
    }
    ui.toastKey('auth.welcome', 'success')
    const next = (route.query.next as string) || '/'
    router.replace(next)
  } catch (e) {
    ui.errToast(e)
  } finally { busy.value = false }
}
</script>

<template>
  <div class="login">
    <header class="login__hero">
      <KarstScene band class="login__scene" />
      <div class="login__herotext">
        <span class="seal seal--lg">智游</span>
        <h1>{{ $t('app.name') }}</h1>
        <p>{{ $t('app.tagline') }}</p>
      </div>
    </header>

    <div class="login__body">
      <LangSwitch class="login__lang" />
      <div class="login__card card anim-fade-up">
        <div class="login__tabs">
          <button :class="{ 'login__tab--on': mode === 'login' }" @click="mode = 'login'">{{ $t('auth.login') }}</button>
          <button :class="{ 'login__tab--on': mode === 'register' }" @click="mode = 'register'">{{ $t('auth.register') }}</button>
        </div>
        <label class="login__label">{{ $t('auth.email') }}</label>
        <input v-model="email" class="field" type="email" autocomplete="email" placeholder="you@example.com" @keydown.enter="submit" />
        <label class="login__label">{{ $t('auth.password') }}</label>
        <input v-model="password" class="field" type="password" autocomplete="current-password" placeholder="••••••" @keydown.enter="submit" />
        <template v-if="mode === 'register'">
          <label class="login__label">{{ $t('auth.displayName') }}</label>
          <input v-model="displayName" class="field" type="text" />
        </template>
        <button class="btn btn--primary btn--block login__submit" :disabled="busy || !email.trim() || !password" @click="submit">
          <Icon name="user" :size="15" />
          {{ mode === 'login' ? $t('auth.submitLogin') : $t('auth.submitRegister') }}
        </button>
        <button class="login__switch" @click="mode = mode === 'login' ? 'register' : 'login'">
          {{ mode === 'login' ? $t('auth.switchToRegister') : $t('auth.switchToLogin') }}
        </button>
      </div>

      <div class="login__demo card">
        <div class="login__demotitle">{{ $t('auth.demoAccounts') }}</div>
        <div class="login__demoaccs">
          <button v-for="a in demoAccounts" :key="a.email" class="login__demoacc" @click="fillDemo(a.email)">
            <b>{{ $t(a.key) }}</b>
            <span>{{ a.email }}</span>
          </button>
        </div>
      </div>
      <button class="login__guest" @click="router.push('/')">
        <Icon name="back" :size="14" /> {{ $t('home.anonBadge') }} · {{ $t('common.back') }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.login__hero { position: relative; height: 190px; overflow: hidden; background: var(--ink-900); }
.login__scene { position: absolute; inset: 0; }
.login__herotext { position: relative; z-index: 2; padding: 26px 20px; display: flex; flex-direction: column; gap: 6px; color: var(--text-inverse); }
.login__herotext h1 { font-size: 26px; font-weight: 900; margin-top: 8px; }
.login__herotext p { font-size: 12.5px; opacity: 0.8; }
.login__body { padding: 16px 16px 40px; max-width: var(--app-max); margin: 0 auto; }
.login__lang { margin-bottom: 14px; }
.login__card { padding: 18px 16px; }
.login__tabs { display: flex; gap: 4px; background: var(--paper-2); border-radius: 12px; padding: 4px; margin-bottom: 16px; }
.login__tabs button { flex: 1; border: none; background: transparent; border-radius: 9px; padding: 8px; font-size: 14px; font-weight: 700; color: var(--text-3); cursor: pointer; transition: all var(--dur-fast); }
.login__tab--on { background: var(--surface); color: var(--ink-900); box-shadow: var(--shadow-1); }
.login__label { display: block; font-size: 12px; font-weight: 700; color: var(--text-2); margin: 12px 0 5px; }
.login__submit { margin-top: 18px; }
.login__switch { display: block; margin: 12px auto 0; border: none; background: none; color: var(--jade-600); font-size: 12.5px; font-weight: 600; cursor: pointer; }
.login__demo { margin-top: 14px; padding: 13px 14px; }
.login__demotitle { font-size: 12px; font-weight: 700; color: var(--text-3); margin-bottom: 9px; }
.login__demoaccs { display: flex; flex-direction: column; gap: 7px; }
.login__demoacc { display: flex; justify-content: space-between; align-items: center; gap: 8px; border: 1px solid var(--line-soft); background: var(--paper); border-radius: 10px; padding: 8px 11px; cursor: pointer; transition: all var(--dur-fast); text-align: left; }
.login__demoacc:hover { border-color: var(--jade-400); background: var(--jade-050); }
.login__demoacc b { font-size: 12.5px; color: var(--ink-800); }
.login__demoacc span { font-size: 11px; color: var(--text-3); font-family: var(--font-mono); }
.login__guest { display: flex; align-items: center; gap: 6px; margin: 16px auto 0; border: none; background: none; color: var(--text-3); font-size: 12.5px; cursor: pointer; }
</style>