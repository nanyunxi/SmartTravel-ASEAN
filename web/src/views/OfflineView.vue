<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { listSnapshots, getSnapshot, type Snapshot } from '@/offline/snapshot'
import DayPanel from '@/components/DayPanel.vue'
import TrustBadge from '@/components/TrustBadge.vue'
import Icon from '@/components/Icon.vue'

const route = useRoute()
const router = useRouter()
const snaps = ref<Snapshot[]>([])
const active = ref<Snapshot | null>(null)

onMounted(async () => {
  snaps.value = await listSnapshots()
  const id = route.params.id ? Number(route.params.id) : null
  if (id) {
    active.value = await getSnapshot(id)
  } else if (snaps.value.length) {
    active.value = snaps.value[0]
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
      <p class="off__desc">{{ $t('offline.desc') }}</p>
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
        <div class="off__days">
          <DayPanel v-for="d in active.itinerary.plan_json.days" :key="d.day_index" :day="d" :editable="false" />
        </div>
      </template>
      <div v-else class="off__none">
        <Icon name="offline" :size="34" />
        <p>{{ $t('offline.none') }}</p>
        <button class="btn btn--primary" @click="router.push('/')">{{ $t('home.startCta') }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.off__body { max-width: var(--app-max); margin: 0 auto; padding: 14px 14px 40px; }
.off__desc { font-size: 12.5px; color: var(--text-3); margin-bottom: 12px; }
.off__list { display: flex; gap: 8px; overflow-x: auto; padding-bottom: 8px; margin-bottom: 14px; }
.off__item { flex: none; display: flex; flex-direction: column; gap: 2px; border: 1.5px solid var(--line-soft); background: var(--surface); border-radius: 12px; padding: 9px 13px; cursor: pointer; text-align: left; max-width: 240px; }
.off__item--on { border-color: var(--jade-500); background: var(--jade-050); }
.off__item b { font-size: 12.5px; color: var(--ink-900); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.off__item span { font-size: 10.5px; color: var(--text-3); }
.off__head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; gap: 10px; flex-wrap: wrap; }
.off__saved { font-size: 11px; color: var(--text-3); }
.off__days { display: flex; flex-direction: column; gap: 14px; }
.off__none { display: flex; flex-direction: column; align-items: center; gap: 14px; padding: 60px 20px; color: var(--text-3); text-align: center; }
</style>