<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { Slots } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import Icon from './Icon.vue'

const props = defineProps<{ slots: Slots; missing: string[]; assumed?: string[] }>()
const localeStore = useAuthStore()
const { t } = useI18n()

const assumed = computed(() => props.assumed ?? [])

const rows = computed(() => {
  const s = props.slots
  const party = `${s.party.adults} ${t('slot.adults')}${s.party.elders ? ` + ${s.party.elders} ${t('slot.elders')}` : ''}${s.party.children ? ` + ${s.party.children} ${t('slot.children')}` : ''}`
  return [
    { key: 'slot.days', val: `${s.days}`, miss: props.missing.includes('days'), assumed: assumed.value.includes('days') },
    { key: 'slot.origin', val: s.origin ? s.origin.name_zh : '—', miss: props.missing.includes('origin'), assumed: false },
    { key: 'slot.party', val: party, miss: props.missing.includes('party'), assumed: assumed.value.includes('party') },
    { key: 'slot.budget', val: s.budget_cny != null ? `¥${s.budget_cny}` : '—', miss: false, assumed: assumed.value.includes('budget_cny') },
    { key: 'slot.rhythm', val: s.rhythm, miss: false, isRhythm: true, assumed: assumed.value.includes('rhythm') },
    { key: 'slot.diet', val: s.diet.length ? s.diet.join(',') : '—', miss: false, isDiet: true, assumed: false },
    /* 用餐偏好单独一行：此前没有这一行，用户答了「喜欢吃辣」卡片上完全
       看不见，看起来像被系统跳过（实测）。 */
    { key: 'slot.meal', val: (s.meal_pref ?? []).length ? (s.meal_pref ?? []).join(',') : '—', miss: false, isMeal: true, assumed: false },
    { key: 'slot.interests', val: s.interests.length ? s.interests.join(',') : '—', miss: false, isInterest: true, assumed: false },
    /* 日期与出发时间**分开两行**：任务要求「出发时间 09:00（默认）」能逐项看见，
       合在一行会让用户无法判断到底是日期被默认了还是时间被默认了。 */
    { key: 'slot.start_date', val: s.start_date, miss: false, assumed: assumed.value.includes('start_date') },
    { key: 'slot.start_time', val: s.start_time, miss: false, assumed: assumed.value.includes('start_time') }
  ]
})
</script>

<template>
  <div class="slots card">
    <div class="slots__head">
      <Icon name="spark" :size="15" />
      <b>{{ $t('chat.slotTitle') }}</b>
      <span v-if="missing.length" class="tag tag--warn">{{ $t('chat.slotMissing') }}：{{ missing.map(m => $t(`slot.${m}`)).join('、') }}</span>
      <span v-else-if="assumed.length" class="tag tag--amber">{{ $t('slot.defaultAssumed') }}</span>
    </div>
    <div class="slots__grid">
      <div v-for="r in rows" :key="r.key" class="slots__row" :class="{ 'slots__row--miss': r.miss, 'slots__row--assumed': r.assumed }">
        <span class="slots__k">{{ $t(r.key) }}<i v-if="r.assumed" class="slots__dot" :title="$t('slot.defaultAssumed')">*</i></span>
        <span class="slots__v">
          <template v-if="r.isRhythm">{{ $t(`slot.rhythmVals.${r.val}`) }}</template>
          <template v-else-if="r.isDiet">{{ r.val === '—' ? $t('slot.none') : r.val.split(',').map(d => $t(`slot.dietVals.${d}`)).join(' · ') }}</template>
          <template v-else-if="r.isMeal">{{ r.val === '—' ? $t('slot.none') : r.val.split(',').map(m => $t(`slot.mealVals.${m}`)).join(' · ') }}</template>
          <template v-else-if="r.isInterest">{{ r.val === '—' ? $t('slot.none') : r.val.split(',').map(d => $t(`slot.interestVals.${d}`)).join(' · ') }}</template>
          <template v-else>{{ r.val }}</template>
        </span>
      </div>
    </div>
    <div v-if="slots.opt_in.includes('sunrise_special')" class="slots__optin">
      <Icon name="sun" :size="13" /> {{ $t('slot.sunrise') }}
    </div>
    <p v-if="assumed.length && !missing.length" class="slots__note">{{ $t('slot.defaultAssumedNote') }}</p>
  </div>
</template>

<style scoped>
.slots { padding: 12px 14px; border-color: var(--jade-200); }
.slots__head { display: flex; align-items: center; gap: 7px; font-size: 13.5px; color: var(--ink-800); margin-bottom: 10px; flex-wrap: wrap; }
.slots__grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 14px; }
.slots__row { display: flex; justify-content: space-between; gap: 8px; font-size: 12.5px; padding: 3px 0; border-bottom: 1px solid var(--line-soft); }
.slots__k { color: var(--text-3); flex: none; }
.slots__v { font-weight: 700; color: var(--text); text-align: right; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.slots__row--miss .slots__v { color: var(--amber-deep); }
.slots__row--assumed .slots__v { color: var(--amber-deep); }
.slots__dot { font-style: normal; color: var(--amber-deep); margin-left: 2px; font-weight: 800; }
.slots__note { margin-top: 8px; font-size: 12px; line-height: 1.6; color: var(--text-3); }
.slots__optin { margin-top: 8px; display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--amber-deep); font-weight: 600; }
</style>