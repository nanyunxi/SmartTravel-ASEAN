<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { getCityLogo } from '@/data/cityLogos'
import { getCityPhoto } from '@/data/cityPhotos'

const props = withDefaults(defineProps<{
  slug: string
  name: string
  size?: number
  loading?: 'eager' | 'lazy'
}>(), {
  size: 64,
  loading: 'lazy'
})

const photoFailed = ref(false)
const logoFailed = ref(false)
const photo = computed(() => getCityPhoto(props.slug))
const logo = computed(() => getCityLogo(props.slug))
const usePhoto = computed(() => Boolean(photo.value) && !photoFailed.value)
const fallbackText = computed(() => logo.value?.nameZh.slice(0, 1) ?? props.name.trim().slice(0, 1))

watch(() => props.slug, () => {
  photoFailed.value = false
  logoFailed.value = false
})
</script>

<template>
  <span
    class="city-logo"
    :style="{ '--city-logo-size': `${size}px` }"
    :role="!usePhoto && !(logo && !logoFailed) ? 'img' : undefined"
    :aria-label="!usePhoto && !(logo && !logoFailed) ? name : undefined"
  >
    <!-- 实景图：中心裁切的 1:1 图，cover 不拉伸；webp 优先、jpg 兜底 -->
    <picture v-if="usePhoto" class="city-logo__picture">
      <source type="image/webp" :srcset="`${photo!.webp128} 128w, ${photo!.webp192} 192w`" sizes="64px" />
      <img
        :src="photo!.jpg128"
        :srcset="`${photo!.jpg128} 128w, ${photo!.jpg192} 192w`"
        sizes="64px"
        :alt="name"
        width="192"
        height="192"
        :style="{ objectPosition: photo!.position ?? 'center' }"
        :loading="loading"
        decoding="async"
        @error="photoFailed = true"
      >
    </picture>
    <!-- 缺图或实景加载失败：回退到原城市插画 -->
    <picture v-else-if="logo && !logoFailed" class="city-logo__picture city-logo__picture--illustration">
      <source v-if="size > 128" type="image/png" :srcset="`${logo.logo512} 512w, ${logo.logo1024} 1024w`" />
      <img
        :src="logo.logo128"
        :alt="name"
        width="1024"
        height="1024"
        :loading="loading"
        decoding="async"
        @error="logoFailed = true"
      >
    </picture>
    <span v-else class="city-logo__fallback" aria-hidden="true">{{ fallbackText }}</span>
  </span>
</template>

<style scoped>
.city-logo { display: block; flex: none; width: var(--city-logo-size); height: var(--city-logo-size); overflow: hidden; border-radius: 12px; background: var(--paper-2); }
.city-logo__picture { display: block; width: 100%; height: 100%; }
.city-logo__picture img { display: block; width: 100%; height: 100%; object-fit: cover; }
.city-logo__picture--illustration img { object-fit: contain; }
.city-logo__fallback { display: grid; place-items: center; width: 100%; height: 100%; border: 1px solid var(--mini-line); color: var(--mini-primary-deep); font-size: calc(var(--city-logo-size) * 0.34); font-weight: 800; }
</style>
