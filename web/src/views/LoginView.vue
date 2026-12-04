<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import KarstScene from '@/components/KarstScene.vue'
import AseanBand from '@/components/AseanBand.vue'
import LangSwitch from '@/components/LangSwitch.vue'
import Icon from '@/components/Icon.vue'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const ui = useUiStore()

const email = ref('')
const password = ref('')
const busy = ref(false)
const error = ref('')

const demoAccounts = [
  { email: 'admin@demo.zhiyou', key: 'auth.demoAdmin' },
  { email: 'user@demo.zhiyou', key: 'auth.demoUser' },
  { email: 'user_en@demo.zhiyou', key: 'auth.demoUserEn' }
]

function fillDemo(acc: string) {
  email.value = acc
  password.value = '123456'
}

async function submit() {
  if (!email.value.trim() || !password.value) return
  busy.value = true
  error.value = ''
  try {
    await auth.login(email.value.trim(), password.value)
    ui.toastKey('auth.welcome', 'success')
    const next = (route.query.next as string) || '/'
    router.replace(next)
  } catch (e) {
    error.value = (e as { error?: { message?: string } })?.error?.message ?? ''
    ui.errToast(e)
  } finally { busy.value = false }
}
</script>

<template>
  <div class="login">
    <AseanBand />
    <header class="login__hero">
      <div class="login__herotext">
        <span class="seal seal--lg">智游</span>
        <h1>{{ $t('app.name') }}</h1>
        <p>{{ $t('app.tagline') }}</p>
      </div>
      <KarstScene band class="login__scene" />
    </header>

    <div class="login__body">
      <LangSwitch class="login__lang" />
      <div class="login__card card anim-fade-up">
        <h2 class="login__title">{{ $t('auth.login') }}</h2>
        <label class="login__label">{{ $t('auth.email') }}</label>
        <input v-model="email" class="field" type="email" autocomplete="email" placeholder="you@example.com" @keydown.enter="submit" />
        <label class="login__label">{{ $t('auth.password') }}</label>
        <input v-model="password" class="field" type="password" autocomplete="current-password" :placeholder="$t('auth.passwordPlaceholder')" @keydown.enter="submit" />
        <p v-if="error" class="login__error"><Icon name="warn" :size="13" /> {{ error }}</p>
        <button class="btn btn--primary btn--block login__submit" :disabled="busy || !email.trim() || !password" @click="submit">
          <Icon name="user" :size="15" />
          {{ busy ? $t('common.loading') : $t('auth.submitLogin') }}
        </button>
        <button class="login__switch" @click="router.push({ path: '/register', query: route.query })">
          {{ $t('auth.switchToRegister') }}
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
.login__hero { position: relative; overflow: hidden; background: var(--paper); }
.login__scene { display: block; width: 100%; height: 110px; }
.login__herotext { position: relative; z-index: 2; padding: 18px 20px 14px; display: flex; flex-direction: column; gap: 4px; color: var(--ink-900); }
.login__herotext h1 { font-size: 25px; font-weight: 800; margin-top: 6px; }
.login__herotext p { font-size: 13px; color: var(--text-2); }
.login__body { padding: 16px 16px 40px; max-width: var(--app-max); margin: 0 auto; }
.login__lang { margin-bottom: 14px; }
.login__card { padding: 18px 16px; }
.login__title { font-size: 18px; font-weight: 800; color: var(--ink-900); margin-bottom: 6px; }
.login__label { display: block; font-size: 12px; font-weight: 700; color: var(--text-2); margin: 12px 0 5px; }
.login__error { display: flex; align-items: center; gap: 6px; color: var(--cinnabar); font-size: 12.5px; margin-top: 10px; }
.login__submit { margin-top: 18px; }
.login__switch { display: flex; align-items: center; justify-content: center; min-height: 44px; margin: 8px auto 0; border: none; background: none; color: var(--jade-700); font-size: 13px; font-weight: 600; cursor: pointer; }
.login__demo { margin-top: 14px; padding: 13px 14px; }
.login__demotitle { font-size: 12.5px; font-weight: 700; color: var(--text-3); margin-bottom: 9px; }
.login__demoaccs { display: flex; flex-direction: column; gap: 7px; }
.login__demoacc { display: flex; justify-content: space-between; align-items: center; gap: 8px; min-height: 52px; border: 1px solid var(--line-strong); background: var(--paper); border-radius: 10px; padding: 8px 11px; cursor: pointer; transition: all var(--dur-fast); text-align: left; }
.login__demoacc:hover { border-color: var(--jade-400); background: var(--jade-050); }
.login__demoacc b { font-size: 13px; color: var(--ink-800); }
.login__demoacc span { font-size: 11.5px; color: var(--text-3); font-family: var(--font-mono); }
.login__guest { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 44px; margin: 12px auto 0; padding: 0 12px; border: none; background: none; color: var(--text-3); font-size: 13px; cursor: pointer; }
.login__guest:hover { color: var(--jade-700); }
</style>