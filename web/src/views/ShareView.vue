<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '@/api/client'
import type { Itinerary } from '@/api/types'
import { useUiStore } from '@/stores/ui'
import KarstScene from '@/components/KarstScene.vue'
import TrustBadge from '@/components/TrustBadge.vue'
import DayPanel from '@/components/DayPanel.vue'
import LangSwitch from '@/components/LangSwitch.vue'
import Icon from '@/components/Icon.vue'

const route = useRoute()
const router = useRouter()
const ui = useUiStore()
const it = ref<Itinerary | null>(null)

onMounted(() => {
  try { it.value = api.getByShareToken(route.params.token as string) }
  catch (e) { ui.errToast(e) }
})
</script>

<template>
  <div class="share" v-if="it">
    <header class="share__hero">
      <KarstScene band class="share__scene" />
      <div class="share__herotext">
        <div class="share__brand"><span class="seal">智游</span><b>{{ $t('app.name') }}</b></div>
        <h1>{{ it.title }}</h1>
        <div class="share__meta">
          <TrustBadge :status="it.status" />
          <span class="tag tag--ghost">{{ $t('share.readonly') }} · v{{ it.version }}</span>
        </div>
      </div>
    </header>
    <div class="share__body">
      <div class="share__noterow">
        <LangSwitch compact />
        <span class="share__note">{{ $t('share.snapshotNote') }}</span>
      </div>
      <div class="share__days anim-stagger">
        <DayPanel v-for="d in it.plan_json.days" :key="d.day_index" :day="d" :editable="false" />
      </div>
      <button class="btn btn--primary btn--block share__cta" @click="router.push('/')">
        <Icon name="spark" :size="16" /> {{ $t('share.openApp') }}
      </button>
      <p class="demo-note">{{ $t('app.demoNote') }}</p>
    </div>
  </div>
  <div v-else class="share__missing">
    <p>{{ $t('itinerary.noItinerary') }}</p>
    <button class="btn btn--ghost" @click="router.push('/')">{{ $t('common.back') }}</button>
  </div>
</template>

<style scoped>
.share__hero { position: relative; height: 200px; overflow: hidden; background: var(--ink-900); }
.share__scene { position: absolute; inset: 0; }
.share__herotext { position: relative; z-index: 2; padding: 20px; color: var(--text-inverse); display: flex; flex-direction: column; height: 100%; }
.share__brand { display: flex; align-items: center; gap: 9px; }
.share__brand b { font-family: var(--font-display); font-size: 16px; font-weight: 900; }
.share__herotext h1 { font-size: 24px; font-weight: 900; margin-top: auto; }
.share__meta { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
.share__body { max-width: var(--app-max); margin: 0 auto; padding: 14px 14px 40px; }
.share__noterow { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }
.share__note { font-size: 11px; color: var(--text-3); }
.share__days { display: flex; flex-direction: column; gap: 14px; margin-bottom: 18px; }
.share__cta { font-size: 15px; padding: 13px; }
.share__missing { display: flex; flex-direction: column; align-items: center; gap: 14px; padding: 80px 20px; color: var(--text-3); }
</style>