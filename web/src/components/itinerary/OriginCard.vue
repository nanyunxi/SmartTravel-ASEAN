<script setup lang="ts">
import { computed } from 'vue'
import type { DayOrigin } from '@/api/types'
import { placeLine } from '@/utils/place'
import Icon from '@/components/Icon.vue'

/* 出发地 / 住宿点：比景点卡轻一档（细描边卡，无阴影），点整行进入编辑。
   未设置时是虚线占位「添加出发地」。这里只记地点，不出现价格、房型、预订。 */
const props = withDefaults(defineProps<{ origin?: DayOrigin | null; editable?: boolean }>(), { editable: false })
const emit = defineEmits<{ edit: [] }>()

const isStay = computed(() => props.origin?.kind === 'stay')
const address = computed(() => (props.origin ? placeLine(props.origin.address) : ''))
</script>

<template>
  <button
    v-if="origin || editable"
    type="button"
    class="oc"
    :class="{ 'oc--empty': !origin, 'oc--stay': isStay }"
    :disabled="!editable"
    @click="emit('edit')"
  >
    <span class="oc__icon"><Icon :name="isStay ? 'bed' : 'flag'" :size="14" /></span>
    <span class="oc__body">
      <span v-if="origin" class="oc__line">
        <span class="oc__label">{{ isStay ? $t('itinerary.stayTag') : $t('itinerary.origin') }}</span>
        <b class="oc__name">{{ origin.name }}</b>
        <span v-if="!origin.located" class="oc__loc">{{ $t('itinerary.notLocated') }}</span>
      </span>
      <span v-else class="oc__line">
        <span class="oc__placeholder">{{ $t('itinerary.addOrigin') }}</span>
      </span>
      <span v-if="origin && address" class="oc__addr" lang="zh-CN">{{ address }}</span>
    </span>
    <Icon v-if="editable" name="chevron" :size="13" class="oc__chev" />
  </button>
</template>

<style scoped>
.oc {
  display: flex; align-items: center; gap: 8px;
  width: 100%; text-align: left;
  padding: 10px 12px;
  border-radius: 14px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--text-2);
  cursor: pointer;
  transition: border-color var(--dur-fast), background var(--dur-fast);
}
.oc:disabled { cursor: default; }
.oc:not(:disabled):hover { border-color: var(--jade-300); background: var(--jade-050); }
.oc--empty {
  border-style: dashed;
  border-color: var(--jade-300);
  background: transparent;
  color: var(--jade-700);
}
.oc__icon {
  flex: none; width: 22px; height: 22px;
  display: grid; place-items: center;
  border-radius: 7px;
  background: var(--paper-2); color: var(--text-2);
}
.oc--empty .oc__icon { background: var(--jade-050); color: var(--jade-700); }
.oc__body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1px; }
.oc__line { display: flex; align-items: center; gap: 6px; min-width: 0; }
.oc__label {
  flex: none;
  font-size: 10.5px; font-weight: 700; line-height: 1.5;
  color: var(--text-3);
  background: var(--paper-2);
  border-radius: 5px; padding: 0 5px;
}
.oc--stay .oc__label { color: var(--jade-700); background: var(--jade-100); }
.oc__name {
  min-width: 0;
  font-size: 13.5px; font-weight: 700; color: var(--ink-900);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.oc__loc { flex: none; font-size: 10.5px; color: var(--text-3); }
.oc__placeholder { font-size: 13px; font-weight: 600; }
.oc__addr {
  font-size: 11.5px; color: var(--text-3);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.oc__chev { flex: none; color: var(--text-3); }
</style>
