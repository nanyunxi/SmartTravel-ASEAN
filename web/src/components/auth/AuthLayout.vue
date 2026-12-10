<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AseanBand from '@/components/AseanBand.vue'
import LangSwitch from '@/components/LangSwitch.vue'
import Icon from '@/components/Icon.vue'
import { useAuthForm, type AuthMode } from '@/composables/useAuthForm'

/* 登录 / 注册 / 首访引导三页共用的壳：hero + 语言切换 + 登录卡 + 底部入口。
   表单状态与提交逻辑归 useAuthForm，视图只提供文案 key、mode 与插槽内容。
   行为对齐后的能力（全部下沉，不再由单页各自实现）：
   - 16px 输入（.field--lg，iOS / 微信 WebView 聚焦不缩放）
   - <form> + label[for] + 原生回车提交
   - 密码显隐、CapsLock 提示、字段级校验（空表单可提交）
   - 唯一错误通道（role="alert"，i18n 文案，切语言即变） */
const props = withDefaults(defineProps<{
  mode: AuthMode
  titleKey: string
  taglineKey: string
  cardTitleKey: string
  submitKey: string
  switchKey: string
  switchTo: string
  descKey?: string
  guestBack?: boolean
}>(), { descKey: '', guestBack: false })

const route = useRoute()
const router = useRouter()
const form = useAuthForm(props.mode)
const { email, password, displayName, remember, busy, errorText, fieldErrors, showPassword, capsOn } = form

const submitIcon = computed(() => (props.mode === 'register' ? 'plus' : 'lock'))
const passwordDescribedBy = computed(() => [
  fieldErrors.value.password ? 'auth-password-error' : '',
  capsOn.value ? 'auth-caps' : ''
].filter(Boolean).join(' ') || undefined)

/* 演示账号一键填充：由 LoginView 的 mock 区块调用，表单状态仍归壳所有 */
function fill(mail: string, pwd: string) {
  email.value = mail
  password.value = pwd
  form.clearFieldError('email')
  form.clearFieldError('password')
}
defineExpose({ fill })

function goSwitch() {
  router.push({ path: props.switchTo, query: route.query })
}
</script>

<template>
  <div class="auth">
    <AseanBand />
    <header class="auth-hero">
      <div class="auth-herotext">
        <!-- 印章是品牌装饰：读屏读到 h1 的品牌名即可，避免「智游」+「智游东盟」重复朗读 -->
        <span class="seal seal--lg" aria-hidden="true">智游</span>
        <h1>{{ $t(titleKey) }}</h1>
        <p>{{ $t(taglineKey) }}</p>
      </div>
    </header>

    <main class="auth-body">
      <LangSwitch class="auth-lang" />

      <section class="auth-card card anim-fade-up">
        <h2 class="auth-title">{{ $t(cardTitleKey) }}</h2>
        <p v-if="descKey" class="auth-desc">{{ $t(descKey) }}</p>

        <form class="auth-form" novalidate @submit.prevent="form.submit">
          <label class="auth-label" for="auth-email">{{ $t('auth.email') }}</label>
          <input
            id="auth-email" v-model="email" class="field field--lg"
            type="email" inputmode="email" autocomplete="username"
            autocapitalize="off" spellcheck="false" enterkeyhint="next" maxlength="254"
            placeholder="you@example.com"
            :readonly="busy"
            :aria-invalid="fieldErrors.email ? 'true' : undefined"
            :aria-describedby="fieldErrors.email ? 'auth-email-error' : undefined"
            @input="form.clearFieldError('email')"
          />
          <p v-if="fieldErrors.email" id="auth-email-error" class="auth-fielderr" role="alert">{{ $t(fieldErrors.email) }}</p>

          <label class="auth-label" for="auth-password">{{ $t('auth.password') }}</label>
          <div class="auth-pw">
            <input
              id="auth-password" v-model="password" class="field field--lg"
              :type="showPassword ? 'text' : 'password'"
              :autocomplete="mode === 'register' ? 'new-password' : 'current-password'"
              autocapitalize="off" spellcheck="false" enterkeyhint="go"
              :placeholder="mode === 'register' ? $t('auth.passwordMin') : $t('auth.passwordPlaceholder')"
              :readonly="busy"
              :aria-invalid="fieldErrors.password ? 'true' : undefined"
              :aria-describedby="passwordDescribedBy"
              @input="form.clearFieldError('password')"
              @keydown="form.onPasswordKey"
              @keyup="form.onPasswordKey"
            />
            <button
              type="button" class="auth-pwtoggle"
              :aria-label="showPassword ? $t('auth.hidePassword') : $t('auth.showPassword')"
              :aria-pressed="showPassword"
              @click="showPassword = !showPassword"
            >{{ showPassword ? $t('auth.hidePassword') : $t('auth.showPassword') }}</button>
          </div>
          <p v-if="capsOn" id="auth-caps" class="auth-caps" role="status">{{ $t('auth.capsLock') }}</p>
          <p v-if="fieldErrors.password" id="auth-password-error" class="auth-fielderr" role="alert">{{ $t(fieldErrors.password) }}</p>

          <template v-if="mode === 'register'">
            <label class="auth-label" for="auth-name">{{ $t('auth.displayName') }}</label>
            <input
              id="auth-name" v-model="displayName" class="field field--lg"
              type="text" autocomplete="nickname" enterkeyhint="go" :readonly="busy"
            />
          </template>

          <!-- 记住我（决策 D5-A / D7）：默认不勾。
               勾选 → localStorage + 30 天 refresh；不勾 → sessionStorage，关标签页即失效。
               用原生 checkbox 而非 Vant Switch：这里语义是「是/否」，且要能接受键盘操作。 -->
          <div class="auth-remember">
            <input
              id="auth-remember" v-model="remember" type="checkbox"
              class="auth-remember__box" :disabled="busy"
            />
            <label class="auth-remember__label" for="auth-remember">{{ $t('auth.rememberMe') }}</label>
          </div>

          <!-- 全页唯一的提交错误通道：不再同时弹 toast -->
          <p v-if="errorText" class="auth-error" role="alert">
            <Icon name="warn" :size="13" /> {{ errorText }}
          </p>

          <button type="submit" class="btn btn--primary btn--block auth-submit" :disabled="busy" :aria-busy="busy">
            <!-- 提交中：spinner + 文案 + aria-busy；reduced-motion 下动画被压成静态，文案仍传达状态 -->
            <van-loading v-if="busy" size="15px" />
            <Icon v-else :name="submitIcon" :size="15" />
            {{ busy ? $t('common.loading') : $t(submitKey) }}
          </button>
        </form>

        <button type="button" class="auth-switch" @click="goSwitch">{{ $t(switchKey) }}</button>
      </section>

      <slot name="extra" />

      <footer class="auth-foot">
        <slot name="footer">
          <button v-if="guestBack" type="button" class="auth-guest" @click="router.push('/')">
            <Icon name="back" :size="14" /> {{ $t('home.anonBadge') }} · {{ $t('common.back') }}
          </button>
        </slot>
        <slot name="hint" />
      </footer>
    </main>
  </div>
</template>

<style scoped>
.auth { min-height: 100vh; display: flex; flex-direction: column; background: var(--paper); }
/* hero 只留品牌区（印章 + 标题 + 副标）：登录页是表单任务，插画会与登录卡争首屏主次 */
.auth-hero { background: var(--paper); }
.auth-herotext { padding: 18px 20px 6px; display: flex; flex-direction: column; gap: 4px; color: var(--ink-900); }
.auth-herotext h1 { font-size: 24px; font-weight: 800; margin-top: 6px; }
.auth-herotext p { font-size: 13px; color: var(--text-2); }

.auth-body {
  flex: 1;
  width: 100%;
  max-width: var(--app-max);
  margin: 0 auto;
  /* 全面屏机型：底部入口避开 home indicator */
  padding: 10px 16px calc(24px + env(safe-area-inset-bottom));
  display: flex; flex-direction: column;
}
.auth-lang { margin-bottom: 12px; }
.auth-card { padding: 18px 16px; }
.auth-title { font-size: 18px; font-weight: 800; color: var(--ink-900); }
.auth-desc { margin-top: 6px; font-size: 12.5px; color: var(--text-3); line-height: 1.6; }
.auth-label { display: block; font-size: 12px; font-weight: 700; color: var(--text-2); margin: 14px 0 6px; }

/* 密码显隐：按钮绝对定位但不做 translateY（base.css 的 :active scale 会覆盖掉位移，按下时跳位） */
.auth-pw { position: relative; }
.auth-pw .field { padding-right: 76px; }
.auth-pwtoggle {
  position: absolute; right: 2px; top: 0; bottom: 0;
  display: flex; align-items: center; justify-content: center;
  min-width: 64px; min-height: 44px; padding: 0 8px;
  border: 0; background: transparent; color: var(--jade-700);
  font-size: 12px; font-weight: 700; cursor: pointer;
}
.auth-caps { margin-top: 6px; font-size: 12px; color: var(--amber-deep); }
.auth-fielderr { margin-top: 6px; font-size: 12.5px; color: var(--cinnabar); }
.auth-error { display: flex; align-items: center; gap: 6px; margin-top: 12px; color: var(--cinnabar); font-size: 12.5px; }
.auth-submit { margin-top: 18px; }/* 提交中按钮是浅蓝禁用态（base.css .btn--primary:disabled），spinner 沿用当前文字色保证对比度 */
.auth-submit :deep(.van-loading__spinner) { color: currentColor; }

/* 记住我：整行可点（label 关联 input），触控高度 44px */
.auth-remember {
  display: flex; align-items: center; gap: 9px;
  min-height: 44px; margin-top: 10px;
}
.auth-remember__box {
  width: 18px; height: 18px; margin: 0; flex: none;
  accent-color: var(--jade-600); cursor: pointer;
}
.auth-remember__box:disabled { cursor: default; }
.auth-remember__label {
  font-size: 13px; color: var(--ink-700); cursor: pointer; user-select: none;
}
.auth-switch {
  display: flex; align-items: center; justify-content: center;
  width: 100%; min-height: 44px; margin-top: 6px;
  border: none; background: none; color: var(--jade-700);
  font-size: 13px; font-weight: 600; cursor: pointer;
}
.auth-foot { margin-top: 14px; display: flex; flex-direction: column; align-items: center; }
.auth-guest {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 44px; padding: 0 12px;
  border: none; background: none; color: var(--text-3);
  font-size: 13px; cursor: pointer;
}
.auth-guest:hover { color: var(--jade-700); }
</style>
