<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import ScenicTypeIcon from '@/components/ScenicTypeIcon.vue'
import type { ScenicLevel } from '@/data/scenic'

const props = defineProps<{
  cityKey: string
  name: string
  level?: ScenicLevel
  category?: string
  jpg?: string
  webp?: string
}>()
defineEmits<{ select: [] }>()
const { t } = useI18n()
const hasImage = Boolean(props.jpg && props.webp)
</script>

<template>
  <button type="button" class="destination-card" :class="{ 'destination-card--empty': !hasImage }" :aria-label="name" @click="$emit('select')">
    <picture v-if="hasImage" class="destination-card__picture">
      <source type="image/webp" :srcset="webp" />
      <img :src="jpg" :alt="name" width="800" height="1067" decoding="async">
    </picture>
    <div v-else class="destination-card__placeholder">
      <span>{{ t('dest.imagePending') }}</span>
    </div>
    <span v-if="hasImage" class="destination-card__shade" aria-hidden="true"></span>
    <span class="destination-card__copy" :class="{ 'destination-card__copy--empty': !hasImage }">
      <span class="destination-card__name">
        <ScenicTypeIcon :category="category ?? '其他'" />
        {{ name }}
      </span>
    </span>
  </button>
</template>

<style scoped>
.destination-card { position: relative; min-width: 0; width: 100%; aspect-ratio: 1 / 1; padding: 0; border: 0; border-radius: var(--mini-radius-md); overflow: hidden; background: var(--mini-surface); color: #ffffff; cursor: pointer; text-align: left; transition: transform var(--mini-dur-fast) var(--mini-ease-out), filter var(--mini-dur-fast); }
.destination-card:active { transform: scale(0.97); filter: brightness(0.92); }
.destination-card__picture { position: absolute; inset: 0; width: 100%; height: 100%; }
.destination-card__picture img { width: 100%; height: 100%; object-fit: cover; display: block; }
.destination-card__shade { position: absolute; inset: auto 0 0; height: 48px; background: linear-gradient(to top, rgba(0, 0, 0, 0.62), rgba(0, 0, 0, 0)); }
.destination-card__copy { position: absolute; z-index: 2; left: 8px; right: 8px; bottom: 8px; display: flex; flex-direction: column; gap: 3px; }
.destination-card__name { min-width: 0; display: flex; align-items: center; gap: 5px; font-size: 20px; font-weight: 800; line-height: 26px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; text-shadow: 0 1px 3px rgba(0, 0, 0, 0.45); }
.destination-card__name :deep(.scenic-type-icon) { color: rgba(255, 255, 255, 0.92); flex: none; }
.destination-card--empty .destination-card__name :deep(.scenic-type-icon) { color: var(--text-3); }
.destination-card__placeholder { position: absolute; inset: 0; display: grid; place-items: center; padding: 12px; background: var(--mini-primary-soft); color: var(--mini-text-2); text-align: center; }
.destination-card__placeholder span { font-size: 11px; line-height: 1.4; }
.destination-card__copy--empty { color: var(--mini-text); }
@media (hover: hover) and (pointer: fine) {
  .destination-card:hover { filter: brightness(0.96); }
  .destination-card--empty:hover { background: var(--mini-primary-soft); }
}
.destination-card:focus-visible { outline-color: var(--mini-primary-deep); }
</style>
