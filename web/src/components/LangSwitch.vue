<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Popup as VanPopup } from 'vant'
import { LOCALES, LOCALE_LABELS, type Locale } from '@/api/types'
import { useAuthStore } from '@/stores/auth'

const props = withDefaults(defineProps<{ dark?: boolean; compact?: boolean; chips?: boolean; sheet?: boolean; hideTrigger?: boolean }>(), { dark: false, compact: false, chips: false, sheet: false, hideTrigger: false })
// 双根节点（v-if/v-else）组件不会自动继承外部 class，需显式绑定，否则首页定位样式失效
defineOptions({ inheritAttrs: false })
const localeStore = useAuthStore()
const { t } = useI18n()
const showSheet = ref(false)
const chipList = ref<HTMLElement | null>(null)
const sheetList = ref<HTMLElement | null>(null)
const shortLabels: Record<Locale, string> = { 'zh-CN': '中', en: 'EN', 'vi-VN': 'VI', 'th-TH': 'TH' }
const labelKeys: Record<Locale, string> = { 'zh-CN': 'lang.optionZh', en: 'lang.optionEn', 'vi-VN': 'lang.optionVi', 'th-TH': 'lang.optionTh' }
const currentShort = computed(() => shortLabels[localeStore.locale] ?? 'VI')

function pick(l: Locale) {
  if (l === localeStore.locale) {
    showSheet.value = false
    return
  }
  localeStore.set(l)
  showSheet.value = false
}
defineExpose({ open: () => { showSheet.value = true } })

/* radiogroup 的键盘模型：只有选中项在 tab 序里（roving tabindex），
   左右/上下键在选项间移动并直接选中，Home / End 跳首尾。两种形态（chips / sheet）共用。 */
function move(current: Locale, delta: number): Locale {
  const i = LOCALES.indexOf(current)
  return LOCALES[(i + delta + LOCALES.length) % LOCALES.length]
}
function onRadioKey(e: KeyboardEvent, l: Locale, group: HTMLElement | null) {
  let target: Locale | null = null
  if (e.key === 'ArrowRight' || e.key === 'ArrowDown') target = move(l, 1)
  else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') target = move(l, -1)
  else if (e.key === 'Home') target = LOCALES[0]
  else if (e.key === 'End') target = LOCALES[LOCALES.length - 1]
  if (!target) return
  e.preventDefault()
  pick(target)
  /* pick 后 DOM 重新渲染，等一帧再把焦点交给新选中的那一项 */
  requestAnimationFrame(() => {
    const el = group?.querySelector<HTMLElement>(`[data-locale="${target}"]`)
    el?.focus()
  })
}
</script>

<template>
  <div v-if="sheet" v-bind="$attrs" class="lang-sheet">
    <button v-if="!hideTrigger" type="button" class="lang-sheet__trigger" :aria-label="`${t('lang.label')} · ${currentShort}`" :title="t('lang.label')" :aria-expanded="showSheet" aria-controls="lang-sheet-panel" @click="showSheet = true">
      <span class="lang-sheet__pill">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm0 4c-2 2-3 5-3 5s1 3 3 5m0-10c2 2 3 5 3 5s-1 3-3 5M4 12h16" /></svg>
        <span class="lang-sheet__short">{{ currentShort }}</span>
      </span>
    </button>
    <!-- teleport 到 body 脱离首页层叠上下文，避免被底部 TabBar 遮挡（BUG-07） -->
    <van-popup v-model:show="showSheet" position="bottom" round teleport="body" :style="{ maxHeight: '80vh', zIndex: 3000 }">
      <section id="lang-sheet-panel" class="lang-sheet__panel" :aria-label="t('lang.chooseTitle')">
        <div class="lang-sheet__handle" aria-hidden="true"></div>
        <h2 class="lang-sheet__title">{{ t('lang.chooseTitle') }}</h2>
        <div ref="sheetList" class="lang-sheet__list" role="radiogroup" :aria-label="t('lang.chooseTitle')">
          <button
            v-for="l in LOCALES"
            :key="l"
            type="button"
            class="lang-sheet__row"
            :class="{ 'lang-sheet__row--on': localeStore.locale === l }"
            role="radio"
            :data-locale="l"
            :aria-checked="localeStore.locale === l"
            :tabindex="localeStore.locale === l ? 0 : -1"
            @click="pick(l)"
            @keydown="onRadioKey($event, l, sheetList)"
          >
            <span>{{ t(labelKeys[l]) }}</span>
            <svg v-if="localeStore.locale === l" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12 4 4L19 6" /></svg>
          </button>
        </div>
      </section>
    </van-popup>
  </div>

  <div v-else v-bind="$attrs" ref="chipList" class="lang" :class="{ 'lang--dark': dark, 'lang--compact': compact, 'lang--chips': chips }" role="radiogroup" :aria-label="$t('lang.label')">
    <button
      v-for="l in LOCALES"
      :key="l"
      class="lang__chip"
      :class="{ 'lang__chip--on': localeStore.locale === l }"
      role="radio"
      :data-locale="l"
      :aria-checked="localeStore.locale === l"
      :tabindex="localeStore.locale === l ? 0 : -1"
      @click="pick(l)"
      @keydown="onRadioKey($event, l, chipList)"
    >{{ chips ? shortLabels[l] : LOCALE_LABELS[l] }}</button>
  </div>
</template>

<style scoped>
.lang { display: flex; gap: 6px; flex-wrap: wrap; }
.lang__chip {
  display: inline-flex; align-items: center; justify-content: center;
  min-height: 44px;
  border: 1px solid rgba(20, 103, 230, 0.3);
  background: transparent;
  color: var(--mini-primary-deep);
  border-radius: 10px;
  padding: 5px 12px;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  transition: transform 180ms var(--mini-ease-out), background 180ms, border-color 180ms, color 180ms;
}
.lang__chip--on {
  background: rgba(20, 103, 230, 0.08);
  border-color: var(--mini-primary);
  color: var(--mini-primary-deep);
  font-weight: 700;
}
.lang--dark .lang__chip { background: transparent; border-color: rgba(255, 255, 255, 0.3); color: rgba(255, 255, 255, 0.9); }
.lang--dark .lang__chip--on { background: rgba(20, 103, 230, 0.12); border-color: var(--mini-primary); color: #ffffff; }
.lang--compact .lang__chip { min-height: 44px; padding: 4px 10px; font-size: 12px; }
.lang--chips { flex-wrap: nowrap; flex: none; gap: 8px; }
.lang--chips .lang__chip { position: relative; min-width: 40px; height: 32px; min-height: 32px; padding: 0 7px; border-color: var(--line-strong); border-radius: 999px; color: var(--text-2); font-size: 10.5px; font-weight: 500; }
.lang--chips .lang__chip::after { content: ''; position: absolute; inset: -6px -2px; }
.lang--chips .lang__chip--on { border-color: var(--mini-primary); background: var(--mini-primary-soft); color: var(--mini-primary-deep); font-weight: 600; }
.lang-sheet__trigger { width: auto; height: 44px; padding: 0; border: 0; background: transparent; color: var(--mini-primary-deep); cursor: pointer; }
.lang-sheet__pill { display: inline-flex; align-items: center; justify-content: center; gap: 6px; height: 44px; min-height: 44px; padding: 0 14px; border: 1px solid var(--mini-line); border-radius: 10px; background: var(--paper); color: var(--mini-primary-deep); font-size: 14px; font-weight: 600; line-height: 1; white-space: nowrap; box-shadow: 0 1px 4px rgba(31, 45, 61, 0.14); transition: background 180ms, border-color 180ms, color 180ms, box-shadow 180ms; }
.lang-sheet__pill svg { width: 16px; height: 16px; flex: none; }
.lang-sheet__short { font-size: 14px; font-weight: 600; letter-spacing: 0.01em; }
.lang-sheet__trigger[aria-expanded='true'] .lang-sheet__pill { border-color: var(--mini-primary); background: var(--mini-primary-soft); }
.lang-sheet__panel { width: 100%; max-width: var(--app-max); margin: 0 auto; padding: 10px 16px calc(20px + env(safe-area-inset-bottom)); background: var(--paper); }
.lang-sheet__handle { width: 36px; height: 4px; margin: 0 auto 12px; border-radius: 999px; background: var(--line); }
.lang-sheet__title { font-size: 16px; font-weight: 800; color: var(--ink-900); text-align: center; }
.lang-sheet__list { display: flex; flex-direction: column; margin-top: 10px; }
.lang-sheet__row { width: 100%; min-height: 52px; display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 0 14px; border: 0; border-bottom: 1px solid var(--mini-line); background: var(--mini-surface); color: var(--mini-text); font-size: 14px; text-align: left; cursor: pointer; transition: background 180ms, color 180ms; }
.lang-sheet__row:last-child { border-bottom: 0; }
.lang-sheet__row--on { background: var(--mini-primary-soft); box-shadow: inset 3px 0 0 var(--mini-primary); color: var(--mini-primary-deep); font-weight: 700; }
.lang-sheet__row svg { width: 18px; height: 18px; }
@media (hover: hover) and (pointer: fine) {
  .lang__chip:hover:not(:disabled) { border-color: var(--mini-primary); color: var(--mini-primary-deep); background: rgba(20, 103, 230, 0.12); }
  .lang--dark .lang__chip:hover:not(:disabled) { border-color: var(--mini-primary); color: #fff; background: rgba(20, 103, 230, 0.12); }
  .lang-sheet__trigger:hover .lang-sheet__pill { background: var(--mini-primary-soft); border-color: var(--mini-primary); }
  .lang-sheet__row:hover { background: var(--mini-primary-soft); color: var(--mini-primary-deep); }
}
.lang__chip:active:not(:disabled), .lang-sheet__trigger:active .lang-sheet__pill, .lang-sheet__row:active { background: var(--mini-primary-soft); }
</style>
