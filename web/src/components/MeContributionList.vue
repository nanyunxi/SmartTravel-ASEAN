<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '@/api/client'
import type { Feedback } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { ensureFeedbackDemo, feedbackMeta } from '@/api/mock/feedbackMeta'

const props = withDefaults(defineProps<{ limit?: number; showViewAll?: boolean }>(), { limit: 20, showViewAll: true })
const router = useRouter()
const auth = useAuthStore()
const { t } = useI18n()
const items = ref<Feedback[]>([])

onMounted(() => {
  ensureFeedbackDemo()
  items.value = api.listFeedback().filter(item => auth.isLoggedIn ? item.user_id === auth.user?.id : item.user_id === null)
})

const visible = computed(() => items.value.slice(0, props.limit || items.value.length))

function fact(item: Feedback) {
  return item.fact_id ? api.getFact(item.fact_id) : null
}

function spotName(item: Feedback) {
  const record = fact(item)
  const poi = record?.poi_id ? api.listPois().find(item => item.id === record.poi_id) : null
  if (poi) return poi.name_zh
  const itinerary = item.itinerary_id ? api.listMyItineraries().find(trip => trip.id === item.itinerary_id) : null
  return itinerary?.title ?? '未知景点'
}

function typeKey(item: Feedback) {
  if (item.kind === 'missing') return 'typeMissing'
  const category = fact(item)?.category
  if (category === 'ticket') return 'typeTicket'
  if (category === 'hours') return 'typeHours'
  return 'typeOther'
}

function statusKey(item: Feedback) {
  if (item.status === 'accepted') return 'accepted'
  if (item.status === 'rejected') return 'rejected'
  return 'pending'
}

function processedAt(item: Feedback) {
  return feedbackMeta(item.id).reviewed_at ?? (item.reviewed_by ? item.created_at : '')
}

function reason(item: Feedback) {
  const value = feedbackMeta(item.id).review_note ?? item.note
  return value.length > 20 ? `${value.slice(0, 20)}…` : value
}
</script>

<template>
  <div class="contribution-list">
    <div v-if="visible.length" class="contribution-list__items">
      <article v-for="item in visible" :key="item.id" class="contribution">
        <div class="contribution__top">
          <span class="contribution__type">{{ $t(`me.contribution.${typeKey(item)}`) }}</span>
          <span class="contribution__status" :class="`contribution__status--${statusKey(item)}`">{{ $t(`me.contribution.${statusKey(item)}`) }}</span>
        </div>
        <h3>{{ spotName(item) }}</h3>
        <div class="contribution__meta">
          <span>{{ item.created_at.slice(0, 10) }}</span>
          <span v-if="statusKey(item) === 'accepted' && processedAt(item)">{{ $t('me.contribution.processed', { date: processedAt(item).slice(0, 10) }) }}</span>
          <span v-else-if="statusKey(item) === 'rejected'" class="contribution__reason">{{ reason(item) }}</span>
        </div>
      </article>
    </div>
    <div v-else class="contribution-list__empty">
      <p>{{ $t('me.contribution.empty') }}</p>
      <button type="button" class="contribution-list__link" @click="router.push('/trips')">{{ $t('me.contribution.goTrips') }}</button>
    </div>
    <button v-if="showViewAll && items.length" type="button" class="contribution-list__link contribution-list__link--all" @click="router.push('/me/feedback')">{{ $t('me.contribution.viewAll') }}</button>
  </div>
</template>

<style scoped>
.contribution-list__items { display: flex; flex-direction: column; gap: 8px; }
.contribution { padding: 12px; border: 1px solid var(--line-soft); border-radius: 12px; background: var(--surface); }
.contribution__top { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.contribution__type { color: var(--text-2); font-size: 11px; font-weight: 600; }
.contribution__status { color: var(--text-3); font-size: 11px; }
.contribution__status--accepted { color: var(--mini-primary-deep); font-weight: 700; }
.contribution h3 { margin-top: 7px; color: var(--ink-900); font-size: 14px; font-weight: 650; line-height: 1.5; overflow-wrap: anywhere; }
.contribution__meta { display: flex; flex-wrap: wrap; gap: 4px 10px; margin-top: 6px; color: var(--text-3); font-size: 10.5px; line-height: 1.5; }
.contribution__reason { min-width: 0; }
.contribution-list__empty { padding: 18px 4px; }
.contribution-list__empty p { color: var(--text-2); font-size: 13px; line-height: 1.7; }
.contribution-list__link { min-height: 44px; padding: 0 4px; border: 0; background: transparent; color: var(--mini-primary-deep); font-size: 13px; font-weight: 650; cursor: pointer; }
.contribution-list__link--all { width: 100%; margin-top: 6px; }
</style>
