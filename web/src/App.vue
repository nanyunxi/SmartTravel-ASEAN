<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { useUiStore } from '@/stores/ui'
import { useLocaleStore } from '@/stores/locale'
import TabBar from '@/components/TabBar.vue'
import KarstScene from '@/components/KarstScene.vue'

const route = useRoute()
const ui = useUiStore()
const localeStore = useLocaleStore()
const showTabbar = computed(() => ['/', '/trips', '/me'].includes(route.path))
const showAmbient = computed(() => !route.path.startsWith('/admin'))
const showThNotice = computed(() => localeStore.isTh && !route.path.startsWith('/admin') && route.path !== '/me')
</script>

<template>
  <div class="app-frame">
    <div v-if="showAmbient" class="ambient-side" aria-hidden="true">
      <KarstScene class="ambient-side__scene" />
    </div>
    <div v-if="!ui.online && !route.path.startsWith('/offline')" class="offline-banner">{{ $t('app.offlineBanner') }}</div>
    <div v-if="showThNotice" class="th-notice">{{ $t('lang.thNotice') }}</div>
    <router-view />
    <TabBar v-if="showTabbar" />
  </div>
</template>

<style scoped>
.ambient-side__scene {
  position: absolute; inset: 0;
  opacity: 0.16;
  filter: saturate(0.7);
}
.ambient-side { background: var(--paper-2); z-index: -1; }
.th-notice {
  background: var(--amber-soft);
  color: var(--amber-deep);
  font-size: 12px; font-weight: 600;
  text-align: center;
  padding: 6px 12px;
  border-bottom: 1px solid #ecd9ae;
}
</style>