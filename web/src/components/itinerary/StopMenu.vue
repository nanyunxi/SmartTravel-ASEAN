<script setup lang="ts">
import { ref, watch } from 'vue'
import { Popup as VanPopup } from 'vant'
import Icon from '@/components/Icon.vue'

/* 卡片右侧「⋯」打开的菜单：上移 / 下移 / 移出当天 / 移到其它天 / 删除
   全部只改本地行程数据 */
const props = withDefaults(defineProps<{
  show: boolean
  stopName: string
  dayIndex: number
  dayIndexes: number[]
  canUp: boolean
  canDown: boolean
}>(), { canUp: false, canDown: false })
const emit = defineEmits<{
  'update:show': [boolean]
  up: []
  down: []
  out: []
  move: [dayIndex: number]
  remove: []
}>()

const picking = ref(false)
watch(() => props.show, v => { if (!v) picking.value = false })

function close() { emit('update:show', false) }
function act(fn: () => void) { fn(); close() }
</script>

<template>
  <van-popup :show="show" position="bottom" round @update:show="v => emit('update:show', v)">
    <div class="menu">
      <div class="menu__head">
        <b>{{ $t('itinerary.menuTitle', { name: stopName }) }}</b>
        <span>{{ $t('itinerary.menuHint') }}</span>
      </div>

      <template v-if="!picking">
        <button type="button" class="menu__item" :disabled="!canUp" @click="act(() => emit('up'))">
          <span class="menu__ico menu__ico--up"><Icon name="chevron" :size="14" /></span>
          {{ $t('itinerary.moveUp') }}
        </button>
        <button type="button" class="menu__item" :disabled="!canDown" @click="act(() => emit('down'))">
          <span class="menu__ico menu__ico--down"><Icon name="chevron" :size="14" /></span>
          {{ $t('itinerary.moveDown') }}
        </button>
        <button
          type="button" class="menu__item"
          :disabled="dayIndexes.length < 2"
          @click="picking = true"
        >
          <span class="menu__ico"><Icon name="arrow" :size="14" /></span>
          {{ $t('itinerary.moveToDay') }}
        </button>
        <button type="button" class="menu__item" @click="act(() => emit('out'))">
          <span class="menu__ico"><Icon name="minus" :size="14" /></span>
          {{ $t('itinerary.moveOut') }}
        </button>
        <button type="button" class="menu__item menu__item--danger" @click="act(() => emit('remove'))">
          <span class="menu__ico"><Icon name="trash" :size="14" /></span>
          {{ $t('common.delete') }}
        </button>
        <button type="button" class="menu__cancel" @click="close">{{ $t('common.cancel') }}</button>
      </template>

      <template v-else>
        <div class="menu__sub">{{ $t('itinerary.chooseDay') }}</div>
        <div class="menu__days">
          <button
            v-for="n in dayIndexes.filter(d => d !== dayIndex)" :key="n"
            type="button" class="menu__day"
            @click="act(() => emit('move', n))"
          >
            <span class="num">{{ String(n).padStart(2, '0') }}</span>
            <span>{{ $t('itinerary.day', { n }) }}</span>
          </button>
        </div>
        <button type="button" class="menu__cancel" @click="picking = false">{{ $t('common.back') }}</button>
      </template>
    </div>
  </van-popup>
</template>

<style scoped>
.menu { padding: 16px 14px calc(16px + env(safe-area-inset-bottom)); }
.menu__head { display: flex; flex-direction: column; gap: 3px; margin-bottom: 10px; }
.menu__head b {
  font-family: var(--font-display); font-size: 15px; font-weight: 800; color: var(--ink-900);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.menu__head span { font-size: 11.5px; color: var(--text-3); }
.menu__item {
  display: flex; align-items: center; gap: 10px;
  width: 100%; min-height: 46px;
  padding: 0 10px;
  border: none; border-radius: 12px;
  background: transparent;
  font-size: 14px; font-weight: 600; color: var(--ink-800);
  text-align: left; cursor: pointer;
}
.menu__item:disabled { opacity: 0.4; cursor: not-allowed; }
.menu__item:hover:not(:disabled) { background: var(--paper-2); }
.menu__item--danger { color: var(--cinnabar); }
.menu__ico {
  flex: none; width: 26px; height: 26px;
  display: grid; place-items: center;
  border-radius: 8px; background: var(--paper-2); color: var(--text-2);
}
.menu__item--danger .menu__ico { background: var(--cinnabar-soft); color: var(--cinnabar); }
.menu__ico--up { transform: rotate(-90deg); }
.menu__ico--down { transform: rotate(90deg); }
.menu__sub { font-size: 12.5px; color: var(--text-2); padding: 4px 10px 8px; }
.menu__days { display: flex; flex-direction: column; gap: 6px; }
.menu__day {
  display: flex; align-items: center; gap: 10px;
  width: 100%; min-height: 46px; padding: 0 12px;
  border: 1px solid var(--line); border-radius: 12px;
  background: var(--surface);
  font-size: 13.5px; font-weight: 600; color: var(--ink-800);
  text-align: left; cursor: pointer;
}
.menu__day:hover { border-color: var(--jade-300); background: var(--jade-050); }
.menu__day .num { font-weight: 800; color: var(--jade-700); }
.menu__cancel {
  width: 100%; min-height: 44px; margin-top: 8px;
  border: none; border-radius: 12px; background: var(--paper-2);
  font-size: 13.5px; font-weight: 700; color: var(--text-2); cursor: pointer;
}
</style>
