<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { Stop } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import Icon from './Icon.vue'
import CitationChip from './CitationChip.vue'

const props = withDefaults(defineProps<{ stop: Stop; editable?: boolean }>(), { editable: false })
const emit = defineEmits<{ lock: []; remove: []; feedback: [] }>()
const localeStore = useAuthStore()
const { t } = useI18n()
const showZhOriginal = ref(false)

const name = computed(() => {
  const l = localeStore.locale
  if (l === 'zh-CN') return props.stop.name_zh
  if (l === 'vi-VN') return props.stop.name_vi || props.stop.name_en
  if (l === 'th-TH') return props.stop.name_th || props.stop.name_en
  return props.stop.name_en || props.stop.name_zh
})
const showZhSub = computed(() => localeStore.locale !== 'zh-CN')
const modeIcon = computed(() => props.stop.travel?.mode === 'walking' ? 'walk' : props.stop.travel?.mode === 'transit' ? 'bus' : 'taxi')
const modeKey = computed(() => props.stop.travel?.mode === 'walking' ? 'itinerary.walkMode' : props.stop.travel?.mode === 'transit' ? 'itinerary.transitMode' : 'itinerary.drivingMode')

const WARN_KEYS: Record<string, string> = {
  MULTI_SOURCE: 'itinerary.multiSource',
  REFERENCE_WINDOW: 'itinerary.referenceWindow',
  TICKET_UNKNOWN: 'itinerary.ticketUnknown',
  RAFT_AGE_LIMIT: 'itinerary.raftAge',
  FOOD_STREET_LEVEL: 'itinerary.foodStreet',
  FACT_EXPIRED: 'itinerary.factExpired'
}
const warnTags = computed(() => props.stop.warnings.filter(w => WARN_KEYS[w]).map(w => ({
  code: w,
  key: WARN_KEYS[w],
  cls: w === 'FACT_EXPIRED' || w === 'RAFT_AGE_LIMIT' ? 'tag--danger' : w === 'TICKET_UNKNOWN' ? 'tag--warn' : 'tag--info'
})))
const ticketNote = computed(() => {
  const n = props.stop.ticket_note
  if (!n) return ''
  if (n.includes('70')) return t('itinerary.raftAge')
  if (n.includes('暂无公开依据')) return t('itinerary.noEvidence')
  return n
})
</script>

<template>
  <div class="stop" :class="{ 'stop--locked': stop.locked }">
    <!-- 交通腿：estimated/unverified 标灰条 + 「估算」，照常渲染不视为失败 -->
    <div v-if="stop.travel" class="stop__leg" :class="{ 'stop__leg--est': stop.travel.estimated }">
      <span class="stop__legicon" :class="`stop__legicon--${stop.travel.mode}`"><Icon :name="modeIcon" :size="14" /></span>
      <span class="stop__legtext">
        {{ $t('itinerary.from') }}「{{ stop.travel.from_zh }}」
        {{ $t(modeKey) }} <b class="num">{{ stop.travel.minutes }}</b> {{ $t('common.minutes') }}
      </span>
      <span v-if="stop.travel.estimated" class="tag tag--ghost" :title="$t('itinerary.estimatedNote')">{{ $t('itinerary.estimated') }}</span>
    </div>

    <div class="stop__main">
      <div class="stop__times">
        <span class="stop__arrive num">{{ stop.arrive }}</span>
        <span class="stop__timeline" />
        <span class="stop__leave num">{{ stop.leave }}</span>
      </div>
      <div class="stop__info">
        <div class="stop__namerow">
          <span class="stop__seq">{{ stop.seq }}</span>
          <h4 class="stop__name">{{ name }}</h4>
          <span v-if="stop.locked" class="tag tag--jade"><Icon name="lock" :size="11" /> {{ $t('itinerary.locked') }}</span>
        </div>
        <div v-if="showZhSub" class="stop__zhsub" lang="zh-CN">{{ stop.name_zh }} · {{ stop.address_zh }}</div>
        <div class="stop__metarow">
          <span class="stop__stay"><Icon name="clock" :size="12" /> {{ $t('itinerary.stay', { n: stop.stay_minutes }) }}</span>
          <span class="stop__ticket" :class="{ 'stop__ticket--free': stop.ticket_known && stop.ticket_cny === 0, 'stop__ticket--unknown': !stop.ticket_known }">
            <Icon name="ticket" :size="12" />
            <template v-if="stop.ticket_known">
              <template v-if="stop.ticket_cny === 0">{{ $t('itinerary.free') }}</template>
              <template v-else><b class="num">¥{{ stop.ticket_cny }}</b></template>
            </template>
            <template v-else>{{ $t('itinerary.ticketUnknown') }}</template>
          </span>
        </div>
        <div v-if="ticketNote" class="stop__ticketnote">{{ ticketNote }}</div>
        <div v-if="stop.citations.length" class="stop__cites">
          <CitationChip v-for="c in stop.citations" :key="c.fact_id" :citation="c" />
        </div>
        <!-- 中文原文：折叠在卡片里，一键展开 -->
        <div v-if="stop.citations.length" class="stop__zhwrap">
          <button class="stop__zhtoggle" @click="showZhOriginal = !showZhOriginal">
            <Icon name="eye" :size="13" />
            {{ showZhOriginal ? $t('itinerary.hideOriginal') : $t('itinerary.showOriginal') }}
            <Icon name="chevron" :size="11" :style="{ transform: showZhOriginal ? 'rotate(90deg)' : 'none' }" />
          </button>
          <div v-if="showZhOriginal" class="stop__zhoriginal" lang="zh-CN">
            <blockquote v-for="c in stop.citations" :key="c.fact_id">{{ c.original_text }}</blockquote>
          </div>
        </div>
        <div v-if="warnTags.length" class="stop__warns">
          <span v-for="w in warnTags" :key="w.code" class="tag" :class="w.cls">{{ $t(w.key) }}</span>
        </div>
        <div v-if="editable" class="stop__actions">
          <button class="stop__act" @click="emit('lock')">
            <Icon :name="stop.locked ? 'unlock' : 'lock'" :size="13" />
            {{ stop.locked ? $t('itinerary.unlock') : $t('itinerary.lock') }}
          </button>
          <button class="stop__act stop__act--danger" @click="emit('remove')">
            <Icon name="trash" :size="13" /> {{ $t('itinerary.remove') }}
          </button>
          <button class="stop__act" @click="emit('feedback')">
            <Icon name="flag" :size="13" /> {{ $t('itinerary.feedback') }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.stop { position: relative; }
.stop__leg {
  display: flex; align-items: center; gap: 7px;
  padding: 6px 0 6px 34px;
  font-size: 12px; color: var(--text-2);
  position: relative;
}
.stop__leg::before {
  content: ''; position: absolute; left: 15px; top: -6px; bottom: -6px;
  width: 1px;
  background: var(--jade-300);
}
.stop__leg--est {
  background: var(--paper-2);
  border-radius: 10px;
  margin: 2px 0;
  padding-top: 7px; padding-bottom: 7px;
}
.stop__leg--est::before { background: var(--text-3); opacity: 0.5; }
.stop__leg--est .stop__legtext { color: var(--text-3); }
.stop__legicon {
  display: grid; place-items: center; width: 24px; height: 24px;
  border-radius: 8px; flex: none;
}
.stop__legicon--walking { background: var(--jade-100); color: var(--jade-700); }
.stop__legicon--transit { background: var(--blue-soft); color: var(--river-blue-deep); }
.stop__legicon--driving { background: var(--amber-soft); color: var(--amber-deep); }
.stop__legtext { flex: 1; min-width: 0; }
.stop__main {
  display: flex; gap: 12px;
  background: transparent;
  border: none;
  border-top: 1px solid var(--line-soft);
  border-radius: 0;
  padding: 12px 0 0;
  transition: background var(--dur-fast), box-shadow var(--dur-fast);
}
.stop--locked .stop__main {
  background: var(--jade-050);
  border-radius: 16px;
  padding: 10px 12px;
  box-shadow: inset 0 0 0 1px var(--jade-300);
}
.stop__times { display: flex; flex-direction: column; align-items: center; gap: 2px; flex: none; width: 44px; }
.stop__arrive { display: flex; flex-direction: column; align-items: center; gap: 3px; font-weight: 800; font-size: 15px; color: var(--ink-900); }
/* 时间轴节点：6px 圆点落在 1px 竖线上 */
.stop__arrive::after { content: ''; width: 6px; height: 6px; border-radius: 50%; background: var(--jade-400); }
.stop__timeline { flex: 1; width: 1px; min-height: 14px; background: var(--jade-300); border-radius: 1px; }
.stop__leave { font-size: 12px; color: var(--text-3); }
.stop__info { flex: 1; min-width: 0; }
.stop__namerow { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.stop__seq {
  display: grid; place-items: center; width: 20px; height: 20px;
  background: var(--ink-800); color: var(--text-inverse);
  border-radius: 6px; font-size: 11px; font-weight: 800; flex: none;
}
.stop__name { font-size: 16px; font-weight: 900; color: var(--ink-900); }
.stop__zhsub { font-size: 12px; color: var(--text-3); margin-top: 2px; }
.stop__metarow { display: flex; align-items: center; gap: 12px; margin-top: 7px; flex-wrap: wrap; }
.stop__stay { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; color: var(--text-2); }
.stop__ticket { display: inline-flex; align-items: center; gap: 4px; font-size: 13px; color: var(--ink-900); font-weight: 700; }
.stop__ticket--free { color: #146c50; }
.stop__ticket--unknown { color: var(--amber-deep); font-weight: 600; font-size: 12px; }
.stop__ticketnote { font-size: 12px; color: var(--text-3); margin-top: 4px; }
.stop__cites { display: flex; flex-wrap: wrap; gap: 12px 6px; margin-top: 10px; }
.stop__zhwrap { margin-top: 4px; }
.stop__zhtoggle {
  display: inline-flex; align-items: center; gap: 5px;
  border: none; background: none; padding: 8px 0; min-height: 44px;
  color: var(--river-blue-deep); font-size: 12.5px; font-weight: 600; cursor: pointer;
}
.stop__zhoriginal {
  margin-top: 4px; padding: 10px 12px;
  background: var(--paper);
  box-shadow: inset 0 0 0 1px var(--line);
  border-radius: 10px;
}
.stop__zhoriginal blockquote { margin: 0 0 6px; font-size: 13px; line-height: 1.7; color: var(--text); }
.stop__zhoriginal blockquote:last-child { margin-bottom: 0; }
.stop__warns { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 8px; }
.stop__actions { display: flex; gap: 6px; margin-top: 10px; flex-wrap: wrap; }
.stop__act {
  display: inline-flex; align-items: center; gap: 5px;
  border: 1px solid var(--line-strong); background: var(--surface);
  border-radius: 9px; padding: 0 12px; min-height: 44px;
  font-size: 12px; font-weight: 600; color: var(--text-2);
  cursor: pointer; transition: all var(--dur-fast);
}
.stop__act:hover { border-color: var(--jade-400); color: var(--jade-700); background: var(--jade-050); }
.stop__act--danger:hover { border-color: var(--cinnabar); color: var(--cinnabar); background: var(--cinnabar-soft); }
</style>