<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ScenicLevel } from '@/data/scenic'

const props = withDefaults(defineProps<{
  level: ScenicLevel
  interactive?: boolean
}>(), { interactive: true })
const { t } = useI18n()
const open = ref(false)
const position = ref({ x: 12, y: 12 })
let timer: ReturnType<typeof setTimeout> | null = null
const tone = computed(() => ['5A', '4A', '3A'].includes(props.level) ? props.level : 'none')
const text = computed(() => {
  if (props.level === '未评级') return t('scenic.levelUnratedShort')
  if (props.level === '未知') return t('scenic.levelUnknownShort')
  return t(`scenic.level.${props.level}`)
})
const tipKey = computed(() => {
  if (props.level === '2A') return 'scenic.levelTip2A'
  if (['5A', '4A', '3A'].includes(props.level)) return `scenic.levelTip${props.level}`
  return 'scenic.levelTipNone'
})

function close() {
  open.value = false
  if (timer) clearTimeout(timer)
  timer = null
}

function toggle(event: MouseEvent | KeyboardEvent) {
  if (!props.interactive) return
  if (open.value) {
    close()
    return
  }
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  position.value = {
    x: Math.min(window.innerWidth - 232, Math.max(12, rect.right - 220)),
    y: Math.max(12, rect.top - 96)
  }
  open.value = true
  if (timer) clearTimeout(timer)
  timer = setTimeout(close, 3000)
}

function onOutside(event: PointerEvent) {
  const target = event.target as HTMLElement
  if (target.closest('.scenic-level-badge, .scenic-level-tooltip')) return
  close()
}

onMounted(() => window.addEventListener('pointerdown', onOutside))
onBeforeUnmount(() => {
  window.removeEventListener('pointerdown', onOutside)
  close()
})
</script>

<template>
  <span class="scenic-level-badge-wrap">
    <span
      class="scenic-level-badge"
      :class="`scenic-level-badge--${tone}`"
      :role="interactive ? 'button' : 'img'"
      :tabindex="interactive ? 0 : undefined"
      :aria-label="interactive ? t(tipKey) : text"
      @click.stop="toggle($event)"
      @keydown.enter.stop.prevent="toggle($event)"
      @keydown.space.stop.prevent="toggle($event)"
    >{{ text }}</span>
    <Teleport to="body">
      <div v-if="open" class="scenic-level-tooltip" role="status" :style="{ left: `${position.x}px`, top: `${position.y}px` }" @click.stop>{{ t(tipKey) }}</div>
    </Teleport>
  </span>
</template>

<style scoped>
.scenic-level-badge-wrap { display: inline-flex; flex: none; }
.scenic-level-badge { position: relative; display: inline-flex; align-items: center; justify-content: center; width: 26px; height: 20px; padding: 0; border: 1px solid transparent; border-radius: 4px; background: transparent; font-size: 11px; font-weight: 700; line-height: 18px; letter-spacing: 0.2px; white-space: nowrap; user-select: none; }
.scenic-level-badge[role='button'] { z-index: 1; cursor: pointer; }
.scenic-level-badge[role='button']::after { content: ''; position: absolute; inset: -12px -9px; }
.scenic-level-badge--5A { border-color: var(--mini-primary-deep); background: var(--mini-primary-deep); color: #ffffff; }
.scenic-level-badge--4A { border-color: var(--mini-primary); color: var(--mini-primary-deep); }
.scenic-level-badge--3A { border-color: var(--line-strong); color: var(--text-2); }
.scenic-level-badge--none { border-style: dashed; border-color: var(--line-strong); color: var(--text-3); }
.scenic-level-tooltip { position: fixed; z-index: 100; width: 220px; padding: 10px 12px; border-radius: 8px; background: var(--ink-900); color: #ffffff; box-shadow: var(--shadow-2); font-size: 12px; line-height: 1.65; cursor: pointer; }
.scenic-level-badge:focus-visible { outline: 2px solid var(--mini-primary-deep); outline-offset: 2px; }
</style>
