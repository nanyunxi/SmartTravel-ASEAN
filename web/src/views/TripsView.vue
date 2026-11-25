<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '@/api/client'
import type { Itinerary } from '@/api/types'
import { listSnapshots, type Snapshot } from '@/offline/snapshot'
import TrustBadge from '@/components/TrustBadge.vue'
import Icon from '@/components/Icon.vue'

const router = useRouter()
const trips = ref<Itinerary[]>([])
const snaps = ref<Snapshot[]>([])

onMounted(async () => {
  trips.value = api.listMyItineraries()
  snaps.value = await listSnapshots()
})
</script>

<template>
  <div class="trips">
    <header class="topbar">
      <div class="topbar__title">{{ $t('nav.plan') }}</div>
      <button class="btn btn--primary btn--sm" @click="router.push('/')"><Icon name="plus" :size="14" /> {{ $t('home.startCta') }}</button>
    </header>
    <div class="trips__body">
      <div class="section-head"><span class="section-head__zh">{{ $t('home.recent') }}</span></div>
      <div v-if="trips.length" class="trips__list anim-stagger">
        <button v-for="it in trips" :key="it.id" class="trips__item card card--hover" @click="router.push(it.share_token === 'demo-sample' ? '/share/demo-sample' : `/itinerary/${it.id}`)">
          <div class="trips__main">
            <b>{{ it.title }}</b>
            <span class="num">{{ it.created_at.slice(0, 10) }} · v{{ it.version }} · {{ it.plan_json.days.length }} {{ $t('common.day') }}</span>
          </div>
          <div class="trips__side">
            <TrustBadge :status="it.status" />
            <Icon name="chevron" :size="15" />
          </div>
        </button>
      </div>
      <div v-else class="trips__empty">
        <p>{{ $t('home.noRecent') }}</p>
        <button class="btn btn--primary" @click="router.push('/')">{{ $t('home.tryAnon') }}</button>
      </div>

      <div class="section-head"><span class="section-head__zh">{{ $t('offline.title') }}</span><span class="section-head__sub">INDEXEDDB</span></div>
      <div v-if="snaps.length" class="trips__snaps">
        <button v-for="s in snaps" :key="s.id" class="trips__snap" @click="router.push(`/offline/${s.id}`)">
          <Icon name="offline" :size="16" />
          <div>
            <b>{{ s.itinerary.title }}</b>
            <span class="num">{{ s.saved_at.slice(0, 16).replace('T', ' ') }}</span>
          </div>
        </button>
      </div>
      <p v-else class="trips__nosnap">{{ $t('offline.none') }}</p>
    </div>
  </div>
</template>

<style scoped>
.trips__body { max-width: var(--app-max); margin: 0 auto; padding: 4px 14px 90px; }
.trips__list { display: flex; flex-direction: column; gap: 9px; }
.trips__item { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 12px 14px; cursor: pointer; width: 100%; text-align: left; }
.trips__main { display: flex; flex-direction: column; min-width: 0; }
.trips__main b { font-size: 14px; color: var(--ink-900); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.trips__main span { font-size: 11px; color: var(--text-3); margin-top: 2px; }
.trips__side { display: flex; align-items: center; gap: 8px; color: var(--text-3); flex: none; }
.trips__empty { display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 30px; color: var(--text-3); font-size: 13px; }
.trips__snaps { display: flex; flex-direction: column; gap: 8px; }
.trips__snap { display: flex; align-items: center; gap: 11px; border: 1px dashed var(--jade-300); background: var(--jade-050); border-radius: 12px; padding: 10px 13px; cursor: pointer; text-align: left; color: var(--jade-700); }
.trips__snap b { font-size: 13px; color: var(--ink-900); display: block; }
.trips__snap span { font-size: 10.5px; color: var(--text-3); }
.trips__nosnap { font-size: 12.5px; color: var(--text-3); }
</style>