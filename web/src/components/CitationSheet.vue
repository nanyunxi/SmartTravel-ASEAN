<script setup lang="ts">
import { ref, computed } from 'vue'
import { Popup as VanPopup } from 'vant'
import type { Citation } from '@/api/types'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import Icon from './Icon.vue'
import FeedbackSheet from './FeedbackSheet.vue'

const props = defineProps<{ citation: Citation; show: boolean }>()
const emit = defineEmits<{ 'update:show': [boolean] }>()
const localeStore = useAuthStore()
const showOriginal = ref(false)
const feedbackOpen = ref(false)

/* 切换界面语言只重渲染：按当前语种重新取译文，plan 数据不动（§10.5）。
   mock 从演示语言包取；真实后端取事实表里的缓存译文（th-TH 回退 en），没有译文就沿用计划里自带的那份 */
const live = computed<Citation>(() => api.citationFor(props.citation.fact_id, localeStore.locale, props.citation) ?? props.citation)
const isZh = computed(() => localeStore.locale === 'zh-CN')
const displayQuote = computed(() => isZh.value ? live.value.original_text : live.value.translated_text)
const statusTag = computed(() => {
  if (isZh.value) return null
  if (live.value.translation_status === 'missing') return 'missing'
  return live.value.translation_status === 'reviewed' ? 'reviewed' : 'machine'
})
</script>

<template>
  <van-popup
    :show="show"
    position="bottom"
    round
    :style="{ maxHeight: '82vh' }"
    @update:show="emit('update:show', $event)"
  >
    <div class="cs">
      <div class="cs__head">
        <span class="seal seal--lg">据</span>
        <div class="cs__headtext">
          <div class="cs__title">{{ $t('itinerary.source') }}</div>
          <div class="cs__publisher">{{ live.publisher }}</div>
        </div>
        <button class="cs__close" @click="emit('update:show', false)"><Icon name="close" :size="16" /></button>
      </div>

      <div class="cs__body">
        <div class="cs__answer">{{ live.answer_text }}</div>

        <div class="cs__quote">
          <div class="cs__quotelabel">
            {{ isZh ? $t('itinerary.originalZh') : $t('itinerary.source') + ' · ' + $t('itinerary.originalZh') }}
            <span v-if="statusTag" class="tag" :class="statusTag === 'reviewed' ? 'tag--ok' : statusTag === 'missing' ? 'tag--ghost' : 'tag--warn'">
              {{ statusTag === 'reviewed' ? $t('itinerary.reviewed') : statusTag === 'missing' ? $t('itinerary.translationMissing') : $t('itinerary.machineTrans') }}
            </span>
          </div>
          <blockquote class="cs__quotetext" :lang="isZh ? 'zh-CN' : undefined">{{ displayQuote }}</blockquote>
          <button v-if="!isZh" class="cs__toggle" @click="showOriginal = !showOriginal">
            <Icon name="eye" :size="14" />
            {{ showOriginal ? $t('itinerary.hideOriginal') : $t('itinerary.showOriginal') }}
          </button>
          <blockquote v-if="!isZh && showOriginal" class="cs__quotetext cs__quotetext--zh" lang="zh-CN">{{ live.original_text }}</blockquote>
        </div>

        <div class="cs__meta">
          <div class="cs__metarow"><span>{{ $t('itinerary.source') }}</span><b>{{ live.source_title }}</b></div>
          <div class="cs__metarow" v-if="live.locator"><span>{{ $t('itinerary.locator') }}</span><b>{{ live.locator }}</b></div>
          <div class="cs__metarow">
            <span>{{ $t('itinerary.fetched') }}</span>
            <b class="num">{{ live.fetched_at }}</b>
          </div>
          <div class="cs__metarow" v-if="live.published_at">
            <span>{{ $t('itinerary.published') }}</span>
            <b class="num">{{ live.published_at }}</b>
          </div>
          <div class="cs__metarow">
            <span>{{ $t('admin.grade') }}</span>
            <b><span class="tag" :class="live.constraint_grade === 'hard' ? 'tag--ok' : live.constraint_grade === 'reference' ? 'tag--info' : 'tag--danger'">{{ live.constraint_grade }}</span></b>
          </div>
          <a v-if="live.url" class="cs__link" :href="live.url" target="_blank" rel="noopener noreferrer">
            <Icon name="arrow" :size="13" /> {{ live.url.replace(/^https?:\/\//, '').slice(0, 46) }}…
          </a>
        </div>

        <button class="btn btn--ghost btn--sm cs__feedback" @click="feedbackOpen = true">
          <Icon name="flag" :size="14" /> {{ $t('itinerary.feedback') }}
        </button>
      </div>
    </div>
    <FeedbackSheet v-model:show="feedbackOpen" :fact-id="live.fact_id" :original="live.answer_text" />
  </van-popup>
</template>

<style scoped>
.cs { padding: 18px 18px 24px; }
.cs__head { display: flex; align-items: center; gap: 12px; margin-bottom: 14px; }
.cs__headtext { flex: 1; min-width: 0; }
.cs__title { font-family: var(--font-display); font-weight: 900; font-size: 18px; color: var(--ink-900); }
.cs__publisher { font-size: 12px; color: var(--text-3); }
.cs__close { border: 1px solid var(--line-strong); background: var(--surface); width: 44px; height: 44px; border-radius: 11px; display: grid; place-items: center; cursor: pointer; color: var(--text-2); flex: none; }
.cs__close:hover { background: var(--jade-050); color: var(--jade-700); }
.cs__answer { font-size: 15.5px; font-weight: 700; color: var(--ink-800); margin-bottom: 12px; }
.cs__quote { background: var(--paper); border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px; margin-bottom: 14px; }
.cs__quotelabel { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12px; font-weight: 700; color: var(--ink-800); letter-spacing: 0.04em; margin-bottom: 6px; }
.cs__quotetext { margin: 0; font-size: 14.5px; line-height: 1.75; color: var(--text); }
.cs__quotetext--zh { margin-top: 10px; padding-top: 10px; border-top: 1px solid var(--line); font-family: var(--font-display); }
.cs__toggle { display: inline-flex; align-items: center; gap: 5px; margin-top: 2px; border: none; background: none; color: var(--river-blue-deep); font-size: 12.5px; font-weight: 600; cursor: pointer; padding: 0 4px; min-height: 44px; }
.cs__meta { display: flex; flex-direction: column; gap: 7px; margin-bottom: 14px; }
.cs__metarow { display: flex; justify-content: space-between; gap: 12px; font-size: 12.5px; }
.cs__metarow span { color: var(--text-3); flex: none; }
.cs__metarow b { color: var(--text); font-weight: 600; text-align: right; }
.cs__link { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: var(--river-blue); word-break: break-all; }
.cs__feedback { width: 100%; }
</style>