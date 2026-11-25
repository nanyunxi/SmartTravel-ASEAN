<script setup lang="ts">
import { computed } from 'vue'
import type { ItineraryStatus } from '@/api/types'
import Icon from './Icon.vue'

const props = defineProps<{ status: ItineraryStatus }>()
const cfg = computed(() => {
  switch (props.status) {
    case 'validated': return { cls: 'trust--ok', icon: 'check', key: 'itinerary.statusValidated' }
    case 'unverified': return { cls: 'trust--warn', icon: 'warn', key: 'itinerary.statusUnverified' }
    case 'reference_based': return { cls: 'trust--ref', icon: 'eye', key: 'itinerary.statusReference' }
    case 'failed': return { cls: 'trust--danger', icon: 'close', key: 'itinerary.statusFailed' }
    default: return { cls: 'trust--ref', icon: 'clock', key: 'itinerary.statusReference' }
  }
})
</script>

<template>
  <span class="trust" :class="cfg.cls">
    <Icon :name="cfg.icon" :size="13" />
    {{ $t(cfg.key) }}
  </span>
</template>

<style scoped>
.trust {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 3px 10px; border-radius: 999px;
  font-size: 12px; font-weight: 700;
}
.trust--ok { background: var(--ok-soft); color: var(--ok); }
.trust--warn { background: var(--amber-soft); color: var(--amber-deep); }
.trust--ref { background: var(--blue-soft); color: var(--river-blue-deep); }
.trust--danger { background: var(--cinnabar-soft); color: var(--cinnabar-deep); }
</style>