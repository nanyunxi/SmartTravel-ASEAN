<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps<{
  src?: string
  ratio?: string
  alt?: string
}>()
const failed = ref(false)
const { locale } = useI18n()
const hints = {
  'zh-CN': '待替换',
  en: 'Image pending',
  'vi-VN': 'Chờ thay ảnh',
  'th-TH': 'รอแทนที่ภาพ'
}
const hint = computed(() => hints[locale.value as keyof typeof hints] ?? hints.en)
watch(() => props.src, () => { failed.value = false })
</script>

<template>
  <div class="image-slot" :class="{ 'image-slot--empty': !src || failed }">
    <img v-if="src && !failed" :src="src" :alt="alt ?? ''" class="image-slot__image" @error="failed = true">
    <div v-else class="image-slot__placeholder" role="img" :aria-label="alt ?? `${ratio ?? ''} ${hint}`">
      <span class="image-slot__ratio">{{ ratio ?? '16:9' }}</span>
      <span class="image-slot__hint">{{ hint }}</span>
    </div>
  </div>
</template>

<style scoped>
.image-slot { position: relative; width: 100%; height: 100%; overflow: hidden; background: var(--paper-2); }
.image-slot__image { width: 100%; height: 100%; object-fit: cover; display: block; }
.image-slot__placeholder {
  position: absolute; inset: 0;
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 4px; padding: 12px;
  color: var(--text-3); text-align: center;
}
.image-slot__ratio { font-size: 12px; font-weight: 700; font-variant-numeric: tabular-nums; }
.image-slot__hint { font-size: 12px; line-height: 1.4; }
</style>
