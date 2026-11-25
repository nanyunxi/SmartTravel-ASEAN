<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { Slots } from '@/api/types'
import { useLocaleStore } from '@/stores/locale'
import Icon from './Icon.vue'

const props = defineProps<{ slots: Slots; missing: string[] }>()
const localeStore = useLocaleStore()
const { t } = useI18n()

const rows = computed(() => {
  const s = props.slots
  const party = `${s.party.adults} ${t('slot.adults')}${s.party.elders ? ` + ${s.party.elders} ${t('slot.elders')}` : ''}${s.party.children ? ` + ${s.party.children} ${t('slot.children')}` : ''}`
  return [
    { key: 'slot.days', val: `${s.days}`, miss: props.missing.includes('days') },
    { key: 'slot.origin', val: s.origin ? s.origin.name_zh : '—', miss: props.missing.includes('origin') },
    { key: 'slot.party', val: party, miss: props.missing.includes('party') },
    { key: 'slot.budget', val: s.budget_cny != null ? `¥${s.budget_cny}` : '—', miss: false },
    { key: 'slot.rhythm', val: s.rhythm, miss: false, isRhythm: true },
    { key: 'slot.diet', val: s.diet.length ? s.diet.join(',') : '—', miss: false, isDiet: true },
    { key: 'slot.interests', val: s.interests.length ? s.interests.join(',') : '—', miss: false, isInterest: true },
    { key: 'slot.start_date', val: `${s.start_date} ${s.start_time}`, miss: false }
  ]
})
</script>

<template>
  <div class="slots card">
    <div class="slots__head">
      <Icon name="spark" :size="15" />
      <b>{{ $t('chat.slotTitle') }}</b>
      <span v-if="missing.length" class="tag tag--warn">{{ $t('chat.slotMissing') }}：{{ missing.map(m => $t(`slot.${m}`)).join('、') }}</span>
    </div>
    <div class="slots__grid">
      <div v-for="r in rows" :key="r.key" class="slots__row" :class="{ 'slots__row--miss': r.miss }">
        <span class="slots__k">{{ $t(r.key) }}</span>
        <span class="slots__v">
          <template v-if="r.isRhythm">{{ $t(`slot.rhythmVals.${r.val}`) }}</template>
          <template v-else-if="r.isDiet">{{ r.val === '—' ? $t('slot.none') : r.val.split(',').map(d => $t(`slot.dietVals.${d}`)).join(' · ') }}</template>
          <template v-else-if="r.isInterest">{{ r.val === '—' ? $t('slot.none') : r.val.split(',').map(d => $t(`slot.interestVals.${d}`)).join(' · ') }}</template>
          <template v-else>{{ r.val }}</template>
        </span>
      </div>
    </div>
    <div v-if="slots.opt_in.includes('sunrise_special')" class="slots__optin">
      <Icon name="sun" :size="13" /> {{ $t('slot.sunrise') }}
    </div>
  </div>
</template>

<style scoped>
.slots { padding: 12px 14px; border-left: 3px solid var(--jade-500); }
.slots__head { display: flex; align-items: center; gap: 7px; font-size: 13.5px; color: var(--ink-800); margin-bottom: 10px; flex-wrap: wrap; }
.slots__grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 14px; }
.slots__row { display: flex; justify-content: space-between; gap: 8px; font-size: 12.5px; padding: 3px 0; border-bottom: 1px dashed var(--line-soft); }
.slots__k { color: var(--text-3); flex: none; }
.slots__v { font-weight: 700; color: var(--text); text-align: right; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.slots__row--miss .slots__v { color: var(--amber-deep); }
.slots__optin { margin-top: 8px; display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--amber-deep); font-weight: 600; }
</style>