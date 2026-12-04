<script setup lang="ts">
import { computed } from 'vue'
import { getCategoryIcon, type Slug } from '@/data/scenicCategory'

const props = withDefaults(defineProps<{
  slug: Slug
  size?: 16 | 20 | 24
  state?: 'idle' | 'active' | 'disabled'
}>(), {
  size: 20,
  state: 'idle'
})

const icon = computed(() => getCategoryIcon(props.slug))
</script>

<template>
  <span
    class="scenic-category-icon"
    :class="`scenic-category-icon--${state}`"
    :style="{ '--scenic-category-icon-size': `${size}px` }"
    :data-slug="slug"
    :data-state="state"
    aria-hidden="true"
    v-html="icon.svgRaw"
  ></span>
</template>

<style scoped>
.scenic-category-icon { position: relative; display: inline-grid; flex: none; place-items: center; width: var(--scenic-category-icon-size); height: var(--scenic-category-icon-size); color: var(--text-3); line-height: 0; vertical-align: middle; }
.scenic-category-icon :deep(svg) { display: block; width: 100% !important; height: 100% !important; max-width: none; color: inherit; stroke: currentColor; }
.scenic-category-icon--idle :deep(svg) { stroke-width: 1.5; }
.scenic-category-icon--active { color: var(--mini-primary); }
.scenic-category-icon--active::before { content: ''; position: absolute; top: 50%; left: 50%; width: calc(var(--scenic-category-icon-size) + 8px); height: calc(var(--scenic-category-icon-size) + 8px); border-radius: 50%; background: currentColor; opacity: 0.08; transform: translate(-50%, -50%); pointer-events: none; }
.scenic-category-icon--active :deep(svg) { stroke-width: 2; }
.scenic-category-icon--disabled :deep(svg) { stroke-width: 1.5; stroke-dasharray: 2.2 2.2; opacity: 0.6; }
</style>
