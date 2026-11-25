<script setup lang="ts">
import { LOCALES, LOCALE_LABELS, type Locale } from '@/api/types'
import { useLocaleStore } from '@/stores/locale'
import { useUiStore } from '@/stores/ui'

const props = withDefaults(defineProps<{ dark?: boolean; compact?: boolean }>(), { dark: false, compact: false })
const localeStore = useLocaleStore()
const ui = useUiStore()

function pick(l: Locale) {
  if (l === localeStore.locale) return
  localeStore.set(l)
  ui.toastKey('lang.switchOk', 'success')
}
</script>

<template>
  <div class="lang" :class="{ 'lang--dark': props.dark, 'lang--compact': props.compact }" role="radiogroup" :aria-label="$t('lang.label')">
    <button
      v-for="l in LOCALES" :key="l"
      class="lang__chip"
      :class="{ 'lang__chip--on': localeStore.locale === l }"
      role="radio"
      :aria-checked="localeStore.locale === l"
      @click="pick(l)"
    >{{ LOCALE_LABELS[l] }}</button>
  </div>
</template>

<style scoped>
.lang { display: flex; gap: 6px; flex-wrap: wrap; }
.lang__chip {
  border: 1.5px solid var(--line);
  background: var(--surface);
  color: var(--text-2);
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  transition: all var(--dur-fast) var(--ease-out);
}
.lang__chip:hover { border-color: var(--jade-400); color: var(--jade-700); }
.lang__chip--on {
  background: linear-gradient(150deg, var(--jade-500), var(--jade-700));
  border-color: transparent;
  color: #f4fbf7;
  box-shadow: 0 2px 8px rgba(30, 111, 92, 0.35);
}
.lang--dark .lang__chip { background: rgba(255, 255, 255, 0.07); border-color: rgba(255, 255, 255, 0.2); color: rgba(243, 239, 228, 0.85); }
.lang--dark .lang__chip:hover { border-color: var(--jade-300); color: #fff; }
.lang--dark .lang__chip--on { background: linear-gradient(150deg, var(--jade-400), var(--jade-600)); color: #06201d; }
.lang--compact .lang__chip { padding: 3px 9px; font-size: 11.5px; }
</style>