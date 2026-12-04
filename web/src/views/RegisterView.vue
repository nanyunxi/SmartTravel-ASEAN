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
const displayName = ref('')
const busy = ref(false)
const error = ref('')

async function submit() {
  if (!email.value.trim() || !password.value) return
  busy.value = true
  error.value = ''
  try {
    await auth.register(email.value.trim(), password.value, auth.locale, displayName.value.trim())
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
        <h1>{{ $t('auth.register') }}</h1>
        <p>{{ $t('app.tagline') }}</p>
      </div>
      <KarstScene band class="login__scene" />
    </header>

    <div class="login__body">
      <LangSwitch class="login__lang" />
      <div class="login__card card anim-fade-up">
        <h2 class="login__title">{{ $t('auth.submitRegister') }}</h2>
        <label class="login__label">{{ $t('auth.email') }}</label>
        <input v-model="email" class="field" type="email" autocomplete="email" placeholder="you@example.com" @keydown.enter="submit" />
        <label class="login__label">{{ $t('auth.password') }}</label>
        <input v-model="password" class="field" type="password" autocomplete="new-password" :placeholder="$t('auth.passwordMin')" @keydown.enter="submit" />
        <label class="login__label">{{ $t('auth.displayName') }}</label>
        <input v-model="displayName" class="field" type="text" autocomplete="nickname" @keydown.enter="submit" />
        <p v-if="error" class="login__error"><Icon name="warn" :size="13" /> {{ error }}</p>
        <button class="btn btn--primary btn--block login__submit" :disabled="busy || !email.trim() || !password" @click="submit">
          <Icon name="user" :size="15" />
          {{ busy ? $t('common.loading') : $t('auth.submitRegister') }}
        </button>
        <button class="login__switch" @click="router.push({ path: '/login', query: route.query })">
          {{ $t('auth.switchToLogin') }}
        </button>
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
.login__guest { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 44px; margin: 12px auto 0; padding: 0 12px; border: none; background: none; color: var(--text-3); font-size: 13px; cursor: pointer; }
.login__guest:hover { color: var(--jade-700); }
</style>