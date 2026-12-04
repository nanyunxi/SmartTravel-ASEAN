<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { searchGlobal, hitPath, type GlobalSearchHit } from '@/utils/globalSearch'
import ScenicLevelBadge from '@/components/ScenicLevelBadge.vue'

/* 全局搜索结果面板（C3）：城市 / 区县 / 景区 三组，每组最多 5 条 + 总数提示。
   结果标题恒为中文（出处口径），检索支持 zh / en / vi / 拼音全拼。 */
const props = defineProps<{ query: string }>()
const emit = defineEmits<{ select: [hit: GlobalSearchHit]; close: [] }>()
const { t } = useI18n()

const groups = computed(() => searchGlobal(props.query))

const sections = computed(() => [
  { key: 'cities', label: t('search.sectionCity'), hits: groups.value.cities, total: groups.value.totals.cities },
  { key: 'districts', label: t('search.sectionDistrict'), hits: groups.value.districts, total: groups.value.totals.districts },
  { key: 'scenics', label: t('search.sectionScenic'), hits: groups.value.scenics, total: groups.value.totals.scenics }
].filter(section => section.hits.length) as { key: string; label: string; hits: GlobalSearchHit[]; total: number }[])
</script>

<template>
  <div class="gsearch">
    <button type="button" class="gsearch__backdrop" :aria-label="t('common.close')" tabindex="-1" @click="emit('close')"></button>
    <section class="gsearch__panel" role="dialog" aria-modal="true" aria-label="Global search results">
      <template v-if="sections.length">
        <section v-for="section in sections" :key="section.key" class="gsearch__group">
          <h3 class="gsearch__grouplabel">
            {{ section.label }}
            <small v-if="section.total > section.hits.length" class="num">{{ section.total }}</small>
          </h3>
          <button
            v-for="hit in section.hits"
            :key="`${hit.kind}-${hit.scenicId ?? hit.districtSlug ?? hit.cityKey}`"
            type="button"
            class="gsearch__row"
            @click="emit('select', hit)"
          >
            <span class="gsearch__texts">
              <b class="gsearch__title" lang="zh-CN">{{ hit.title }}</b>
              <small v-if="hit.sub" class="gsearch__sub">{{ hit.sub }}</small>
            </span>
            <ScenicLevelBadge v-if="hit.kind === 'scenic' && hit.level" :level="hit.level" />
            <span v-else-if="hit.kind === 'city'" class="gsearch__kind">{{ t('search.kindCity') }}</span>
            <span v-else class="gsearch__kind">{{ t('search.kindDistrict') }}</span>
          </button>
        </section>
      </template>
      <p v-else class="gsearch__empty" role="status">{{ t('search.empty') }}</p>
    </section>
  </div>
</template>

<style scoped>
.gsearch { position: absolute; inset: 0; z-index: 40; pointer-events: none; }
.gsearch__backdrop { position: fixed; inset: 0; width: 100%; height: 100%; padding: 0; border: 0; background: rgba(0, 0, 0, 0.28); pointer-events: auto; cursor: default; }
.gsearch__panel { position: absolute; top: calc(100% + 8px); left: 0; right: 0; max-height: 60vh; max-height: min(60dvh, calc(100dvh - var(--search-top) - 104px)); padding: 4px 0 8px; overflow-y: auto; overscroll-behavior: contain; border: 1px solid var(--mini-line); border-radius: var(--mini-radius-md); background: var(--mini-surface); box-shadow: var(--mini-shadow-2); pointer-events: auto; }
.gsearch__grouplabel { padding: 10px 14px 4px; color: var(--text-3); font-size: 11px; font-weight: 800; letter-spacing: 0.04em; }
.gsearch__grouplabel small { margin-left: 5px; font-weight: 600; }
.gsearch__row { display: flex; align-items: center; gap: 9px; width: 100%; min-height: 48px; padding: 6px 14px; border: 0; background: transparent; text-align: left; cursor: pointer; }
.gsearch__row:hover { background: var(--jade-050); }
.gsearch__texts { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1px; }
.gsearch__title { min-width: 0; color: var(--mini-text); font-size: 13.5px; font-weight: 700; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.gsearch__sub { min-width: 0; color: var(--text-3); font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.gsearch__kind { flex: none; color: var(--text-3); font-size: 10.5px; border: 1px solid var(--mini-line-soft); border-radius: 999px; padding: 1px 8px; }
.gsearch__empty { padding: 20px 14px 24px; color: var(--text-3); font-size: 12.5px; text-align: center; }
</style>
