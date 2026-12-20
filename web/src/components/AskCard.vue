<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { AskSummary } from '@/api/types'
import Icon from './Icon.vue'

const props = defineProps<{
  slot: string
  questionKey: string
  options: { label_key: string; value: unknown }[]
  active: boolean
  summary?: AskSummary
}>()
const emit = defineEmits<{ answer: [slot: string, value: unknown, label: string] }>()

const { t } = useI18n()

/* 确认卡（写操作 diff 卡）：slot='confirm_replan'。
   后端在 summary 里下发 preview（人可读的变更说明）与 diff（结构化增减）。
   这是「执行写操作前必须让用户过目」的落地点——未点确认不写库。 */
const isReplanConfirm = computed(() => props.slot === 'confirm_replan')
const isMemoryConfirm = computed(() => props.slot === 'confirm_memory')
const diff = computed(() => props.summary?.diff)
const previewText = computed(() => props.summary?.preview ?? '')
const budgetDelta = computed(() => {
  const d = diff.value?.budget_delta
  if (typeof d !== 'number' || Math.abs(d) < 0.01) return ''
  return `${d > 0 ? '+' : ''}${Math.round(d)}`
})

/* 「已了解」一行：把 summary 压成「桂林 · 2 天 · 2 成人」。
   只显示有值的项；assumed 里的加「（默认）」，让用户知道那是系统填的、不是自己说的。 */
const summaryLine = computed(() => {
  const s = props.summary
  if (!s) return ''
  /* 确认卡/建议卡不是槽位摘要，不渲染「已了解」行 */
  if (isReplanConfirm.value || isMemoryConfirm.value) return ''
  const assumed = new Set(s.assumed ?? [])
  const parts: string[] = []
  const mark = (key: string) => (assumed.has(key) ? t('chat.assumedMark') : '')

  if (s.origin) parts.push(s.origin)
  if (s.destination?.length) parts.push(s.destination.join('、'))
  if (s.days != null) parts.push(`${s.days}${t('common.day')}${mark('days')}`)
  if (s.party) {
    const bits: string[] = []
    if (s.party.adults) bits.push(`${s.party.adults} ${t('slot.adults')}`)
    if (s.party.elders) bits.push(`${s.party.elders} ${t('slot.elders')}`)
    if (s.party.children) bits.push(`${s.party.children} ${t('slot.children')}`)
    if (bits.length) parts.push(bits.join(' ') + mark('party'))
  }
  if (s.start_date) parts.push(s.start_date + mark('start_date'))
  if (s.start_time) parts.push(s.start_time + mark('start_time'))
  if (s.budget_cny != null) parts.push(`¥${s.budget_cny}${mark('budget_cny')}`)
  if (s.lodging_area) parts.push(s.lodging_area + mark('lodging_area'))
  return parts.join(' · ')
})
</script>

<template>
  <div class="ask card" :class="{ 'ask--done': !active }">
    <!-- 已了解：让用户看到系统记住了什么，多轮追问不再像从零开始 -->
    <p v-if="summaryLine" class="ask__summary">
      <Icon name="check" :size="12" />
      <span>{{ $t('chat.askSummaryPrefix') }}{{ summaryLine }}</span>
    </p>
    <div class="ask__q">
      <Icon name="chat" :size="15" />
      <b>{{ $t(questionKey) }}</b>
    </div>

    <!-- 写操作确认卡：把「要改什么」摊开给用户看，确认后才写库。
         未确认绝不覆盖原行程——这是产品化的核心纪律。 -->
    <div v-if="isReplanConfirm" class="ask__diff">
      <pre v-if="previewText" class="ask__diffpreview">{{ previewText }}</pre>
      <ul v-if="diff" class="ask__difflist">
        <li v-for="s in diff.stops_added ?? []" :key="`a${s.poi_id}`" class="ask__diffitem ask__diffitem--add">
          <span class="ask__difftag">+</span>{{ $t('chat.diffDay', { n: s.day }) }} {{ s.name }}
        </li>
        <li v-for="s in diff.stops_removed ?? []" :key="`r${s.poi_id}`" class="ask__diffitem ask__diffitem--del">
          <span class="ask__difftag">−</span>{{ $t('chat.diffDay', { n: s.day }) }} {{ s.name }}
        </li>
        <li v-if="budgetDelta" class="ask__diffitem">
          <span class="ask__difftag">¥</span>{{ $t('chat.diffBudget', { n: budgetDelta }) }}
        </li>
      </ul>
    </div>

    <!-- 偏好建议卡：累计证据够了才出现；用户点「记住」才写记忆 -->
    <p v-else-if="isMemoryConfirm && summary?.suggestion" class="ask__suggest">
      {{ $t(summary.suggestion.reason_key) }}
    </p>

    <!-- 选项：目前只有城市追问会带（14 城）。用紧凑网格而非大按钮堆叠，
         避免一屏被按钮占满——那正是用户抱怨的「一堆选项让用户选」。
         其他追问 options 为空，只显示上面的问句。 -->
    <div v-if="options.length" class="ask__opts" :class="{ 'ask__opts--grid': options.length > 4 }">
      <button
        v-for="o in options" :key="o.label_key"
        class="ask__opt"
        :class="{ 'ask__opt--compact': options.length > 4 }"
        :disabled="!active"
        @click="emit('answer', slot, o.value, $t(o.label_key))"
      >{{ $t(o.label_key) }}</button>
    </div>
  </div>
</template>

<style scoped>
.ask { padding: 12px 14px; border-color: var(--amber); }
/* 已了解：一行小字、弱色，不抢问句的视觉权重 */
.ask__summary {
  display: flex; align-items: center; gap: 5px;
  margin: 0 0 8px; font-size: 11.5px; color: var(--text-3); line-height: 1.5;
}
.ask--done { opacity: 0.9; }
.ask__q { display: flex; align-items: center; gap: 7px; font-size: 14px; color: var(--ink-800); margin-bottom: 10px; }
.ask__opts { display: flex; flex-wrap: wrap; gap: 8px; }
.ask__opt {
  border: 1.5px solid var(--jade-300);
  background: var(--jade-050);
  color: var(--jade-700);
  border-radius: 999px;
  padding: 8px 16px; min-height: 44px;
  font-size: 13.5px; font-weight: 700;
  cursor: pointer;
  transition: all var(--dur-fast) var(--ease-out);
}
.ask__opt:hover:not(:disabled) { background: var(--jade-100); transform: translateY(-1px); box-shadow: var(--shadow-1); }
/* 选项多（城市 14 个）时改紧凑网格：三列、小号字、降低高度，
   让 14 个按钮只占三四行而不是十几行 */
.ask__opts--grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; }
.ask__opt--compact {
  padding: 6px 8px; min-height: 34px; font-size: 12.5px; font-weight: 600;
  border-radius: 10px; justify-content: center;
}
@media (max-width: 380px) { .ask__opts--grid { grid-template-columns: repeat(2, 1fr); } }
.ask__opt:disabled { cursor: default; border-color: var(--line); background: var(--paper); color: var(--text-3); }

/* 写操作 diff 卡：变更内容要一眼看清，所以用等宽块 + 明确的 +/− 标记 */
.ask__diff { margin-bottom: 10px; }
.ask__diffpreview {
  margin: 0 0 8px; padding: 8px 10px; border-radius: 10px;
  background: var(--paper); border: 1px solid var(--line);
  font-family: inherit; font-size: 12.5px; line-height: 1.6;
  color: var(--ink-800); white-space: pre-wrap; word-break: break-word;
}
.ask__difflist { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 4px; }
.ask__diffitem {
  display: flex; align-items: center; gap: 6px;
  font-size: 12.5px; color: var(--text-2); line-height: 1.5;
}
.ask__difftag {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 18px; height: 18px; border-radius: 5px;
  font-size: 12px; font-weight: 700;
  background: var(--line); color: var(--text-2);
}
.ask__diffitem--add .ask__difftag { background: var(--jade-100); color: var(--jade-700); }
.ask__diffitem--del .ask__difftag { background: #fdecea; color: var(--danger, #c0453c); }
.ask__suggest { margin: 0 0 10px; font-size: 13px; line-height: 1.6; color: var(--ink-800); }
</style>