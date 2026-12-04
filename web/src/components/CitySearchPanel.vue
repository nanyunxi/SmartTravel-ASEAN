<script setup lang="ts">
import { useI18n } from 'vue-i18n'

export type SearchCity = {
  key: string
  name: string
  tag: 'hot' | 'new'
}

const props = defineProps<{
  query: string
  items: SearchCity[]
}>()
defineEmits<{
  select: [key: string]
  close: []
}>()
const { t } = useI18n()
</script>

<template>
  <div class="city-search">
    <button type="button" class="city-search__backdrop" :aria-label="t('common.close')" tabindex="-1" @click="$emit('close')"></button>
    <section class="city-search__panel" role="dialog" aria-modal="true" aria-labelledby="city-search-title">
      <h2 id="city-search-title" class="city-search__title">{{ t('home.searchHeading') }}</h2>
      <div v-if="items.length" class="city-search__list">
        <button
          v-for="(item, index) in items"
          :key="item.key"
          type="button"
          class="city-search__row"
          @click="$emit('select', item.key)"
        >
          <span class="city-search__rank" :class="{ 'city-search__rank--top': index < 3 }" aria-hidden="true">{{ index + 1 }}</span>
          <span class="city-search__name">{{ item.name }}</span>
          <span class="city-search__tag" :class="`city-search__tag--${item.tag}`">
            {{ t(`home.cityTag${item.tag === 'hot' ? 'Hot' : 'New'}`) }}
          </span>
        </button>
      </div>
      <p v-else class="city-search__empty" role="status">{{ t('home.citySearchEmpty') }}</p>
    </section>
  </div>
</template>

<style scoped>
.city-search { position: absolute; inset: 0; z-index: 40; pointer-events: none; }
.city-search__backdrop { position: fixed; inset: 0; width: 100%; height: 100%; padding: 0; border: 0; background: rgba(0, 0, 0, 0.28); pointer-events: auto; cursor: default; }
.city-search__panel { position: absolute; top: calc(100% + 8px); left: 0; right: 0; max-height: 60vh; max-height: min(60dvh, calc(100dvh - var(--search-top) - 104px)); padding-bottom: 8px; overflow-y: auto; overscroll-behavior: contain; border: 1px solid var(--mini-line); border-radius: var(--mini-radius-md); background: var(--mini-surface); box-shadow: var(--mini-shadow-2); pointer-events: auto; }
.city-search__title { min-height: 44px; padding: 12px 14px 8px; color: var(--mini-text); font-size: 13px; font-weight: 800; line-height: 24px; white-space: nowrap; }
.city-search__list { display: flex; flex-direction: column; }
.city-search__row { display: flex; align-items: center; gap: 10px; width: 100%; height: 48px; min-height: 48px; padding: 0 14px; border: 0; border-bottom: 1px solid var(--mini-line-soft); background: var(--mini-surface); color: var(--mini-text); text-align: left; cursor: pointer; }
.city-search__rank { display: grid; place-items: center; flex: none; width: 24px; height: 24px; border-radius: 7px; background: var(--mini-bg); color: var(--mini-text-2); font-family: var(--font-mono); font-size: 11px; font-weight: 800; }
.city-search__rank--top { background: var(--mini-primary); color: #ffffff; }
.city-search__name { flex: 1; min-width: 0; overflow: hidden; color: var(--mini-text); font-size: 15px; font-weight: 600; line-height: 22px; white-space: nowrap; text-overflow: ellipsis; }
.city-search__tag { display: inline-flex; align-items: center; justify-content: center; flex: none; min-width: 44px; min-height: 24px; padding: 2px 9px; border-radius: 999px; font-size: 12px; font-weight: 600; line-height: 20px; white-space: nowrap; }
.city-search__tag--hot { background: var(--mini-primary-soft); color: var(--mini-primary-deep); }
.city-search__tag--new { background: var(--mini-bg); color: var(--mini-text-2); }
.city-search__empty { min-height: 72px; padding: 24px 16px; color: var(--mini-text-2); font-size: 13px; text-align: center; }
.city-search-enter-active .city-search__panel,
.city-search-leave-active .city-search__panel { transition: transform var(--mini-dur-overlay) var(--mini-ease-out), opacity var(--mini-dur-overlay) var(--mini-ease-out); }
.city-search-enter-from .city-search__panel,
.city-search-leave-to .city-search__panel { opacity: 0; transform: translateY(-8px); }
.city-search-enter-active .city-search__backdrop,
.city-search-leave-active .city-search__backdrop { transition: opacity var(--mini-dur-overlay) var(--mini-ease-out); }
.city-search-enter-from .city-search__backdrop,
.city-search-leave-to .city-search__backdrop { opacity: 0; }
@media (hover: hover) and (pointer: fine) {
  .city-search__row:hover { background: var(--mini-primary-soft); }
}
</style>
