<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { useWaypointStore } from '@/stores/waypoints'

const { t } = useI18n()
const waypoints = useWaypointStore()
</script>

<template>
  <div v-if="waypoints.selectedCount" class="waypoint-bar float-capsule" role="region" :aria-label="t('waypoints.title')">
    <span class="waypoint-bar__count">{{ t('waypoints.selected', { n: waypoints.selectedCount }) }}</span>
    <button type="button" class="waypoint-bar__clear" @click="waypoints.clear">{{ t('waypoints.clear') }}</button>
    <button type="button" class="waypoint-bar__add" @click="waypoints.addSelected">{{ t('waypoints.add') }}</button>
  </div>
</template>

<style scoped>
/* 形状与材质来自全局 .float-capsule；此处只覆盖高度（56px）与内边距 */
.waypoint-bar { height: 56px; border-radius: 28px; align-items: center; gap: 8px; padding: 6px 8px 6px 16px; z-index: 70; }
.waypoint-bar__count { flex: 1; min-width: 0; overflow: hidden; color: var(--mini-text); font-size: 13px; font-weight: 700; white-space: nowrap; text-overflow: ellipsis; }
.waypoint-bar__clear { min-width: 44px; min-height: 44px; padding: 0 8px; border: 0; border-radius: 22px; background: transparent; color: var(--text-3); font-size: 12px; font-weight: 600; cursor: pointer; }
.waypoint-bar__add { min-width: 96px; min-height: 44px; padding: 0 16px; border: 0; border-radius: 22px; background: #1467e6; color: #ffffff; font-size: 13px; font-weight: 700; cursor: pointer; }
.waypoint-bar__clear:focus-visible, .waypoint-bar__add:focus-visible { outline-color: #1467e6; }
</style>
