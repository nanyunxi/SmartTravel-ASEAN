<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { listSnapshots, getSnapshot, type Snapshot } from '@/sw/snapshot'
import ItineraryDays from '@/components/itinerary/ItineraryDays.vue'
import TrustBadge from '@/components/TrustBadge.vue'
import ContentLocaleNotice from '@/components/ContentLocaleNotice.vue'
import Icon from '@/components/Icon.vue'

const route = useRoute()
const router = useRouter()
const snaps = ref<Snapshot[]>([])
const active = ref<Snapshot | null>(null)
const loading = ref(true)
const error = ref(false)

onMounted(async () => {
  loading.value = true
  error.value = false
  try {
    snaps.value = await listSnapshots()
    const id = route.params.id ? Number(route.params.id) : null
    if (id) {
      active.value = await getSnapshot(id)
    } else if (snaps.value.length) {
      active.value = snaps.value[0]
    }
  } catch {
    error.value = true
  } finally {
    loading.value = false
  }
})
const savedAt = computed(() => active.value?.saved_at.slice(0, 16).replace('T', ' ') ?? '')
async function pick(s: Snapshot) {
  active.value = s
  router.replace(`/offline/${s.id}`)
}
</script>

<template>
  <div class="off">
    <div class="offline-banner">{{ $t('offline.banner') }}</div>
    <header class="topbar">
      <button class="topbar__back" @click="router.push('/trips')"><Icon name="back" :size="16" /></button>
      <div class="topbar__title">{{ $t('offline.title') }}</div>
    </header>
    <div class="off__body">
      <!-- 泰语界面：离线行程内容回退 en，顶部持久提示 -->
      <ContentLocaleNotice v-if="!loading && !error && active" />
      <p class="off__desc">{{ $t('offline.desc') }}</p>
      <div v-if="loading" class="off__none">
        <div class="skeleton" style="width: 200px; height: 20px" />
        <div class="skeleton" style="width: 260px; height: 120px; margin-top: 12px" />
      </div>
      <div v-else-if="error" class="off__none">
        <Icon name="warn" :size="30" />
        <p>{{ $t('errors.generic') }}</p>
      </div>
      <template v-else>
      <div v-if="snaps.length" class="off__list">
        <button v-for="s in snaps" :key="s.id" class="off__item" :class="{ 'off__item--on': active?.id === s.id }" @click="pick(s)">
          <b>{{ s.itinerary.title }}</b>
          <span class="num">{{ $t('offline.savedAt') }} {{ s.saved_at.slice(0, 16).replace('T', ' ') }}</span>
        </button>
      </div>
      <template v-if="active">
        <div class="off__head">
          <TrustBadge :status="active.itinerary.status" />
          <span class="off__saved num">{{ $t('offline.savedAt') }} {{ savedAt }}</span>
        </div>
        <ItineraryDays class="off__days" :days="active.itinerary.plan_json.days" />
      </template>
      <div v-else class="off__none">
        <Icon name="offline" :size="34" />
        <p>{{ $t('offline.none') }}</p>
        <button class="btn btn--primary" @click="router.push('/')">{{ $t('home.startCta') }}</button>
      </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.off__body { max-width: var(--app-max); margin: 0 auto; padding: 14px 14px 40px; }
.off__desc { font-size: 12.5px; color: var(--text-3); margin-bottom: 12px; line-height: 1.65; }
.off__list { display: grid; grid-template-columns: repeat(auto-fit, minmax(148px, 1fr)); gap: 8px; margin-bottom: 14px; }
.off__item {
  display: flex; flex-direction: column; gap: 3px; min-width: 0;
  border: 1.5px solid var(--line-soft); background: var(--surface);
  border-radius: 12px; padding: 9px 13px; min-height: 52px;
  cursor: pointer; text-align: left;
}
.off__item--on { border-color: var(--jade-500); background: var(--jade-050); }
.off__item b { font-size: 13px; color: var(--ink-900); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.off__item span { font-size: 11.5px; color: var(--text-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.off__head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; gap: 10px; flex-wrap: wrap; }
.off__saved { font-size: 12px; color: var(--text-3); }
.off__days { display: flex; flex-direction: column; gap: 14px; }
.off__none { display: flex; flex-direction: column; align-items: center; gap: 14px; padding: 60px 20px; color: var(--text-3); text-align: center; }
</style>