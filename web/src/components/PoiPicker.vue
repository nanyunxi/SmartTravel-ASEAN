<script setup lang="ts">
import { ref, computed } from 'vue'
import { Popup as VanPopup } from 'vant'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import Icon from './Icon.vue'

const props = defineProps<{ show: boolean; excludeIds: number[] }>()
const emit = defineEmits<{ 'update:show': [boolean]; pick: [poiId: number] }>()
const localeStore = useAuthStore()
const keyword = ref('')

const pois = computed(() => {
  const all = api.listPois().filter(p => (p.category === 'scenic' || p.category === 'market' || p.category === 'food') && !props.excludeIds.includes(p.id))
  const k = keyword.value.trim().toLowerCase()
  if (!k) return all
  return all.filter(p => p.name_zh.toLowerCase().includes(k) || p.name_en.toLowerCase().includes(k) || p.name_vi.toLowerCase().includes(k) || p.name_th.toLowerCase().includes(k))
})
function nameOf(p: { name_zh: string; name_en: string; name_vi: string; name_th: string }) {
  if (localeStore.locale === 'zh-CN') return p.name_zh
  if (localeStore.locale === 'vi-VN') return p.name_vi || p.name_en
  if (localeStore.locale === 'th-TH') return p.name_th || p.name_en
  return p.name_en || p.name_zh
}
</script>

<template>
  <van-popup :show="show" position="bottom" round :style="{ maxHeight: '75vh' }" @update:show="emit('update:show', $event)">
    <div class="picker">
      <div class="picker__title">{{ $t('itinerary.poiPicker') }}</div>
      <div class="picker__search">
        <Icon name="search" :size="15" />
        <input v-model="keyword" class="picker__input" :placeholder="$t('itinerary.searchPoi')" />
      </div>
      <div class="picker__list">
        <button
          v-for="p in pois" :key="p.id"
          class="picker__item"
          :class="{ 'picker__item--blocked': p.grade === 'blocked' || p.status !== 'active' }"
          :disabled="p.grade === 'blocked' || p.status !== 'active'"
          @click="emit('pick', p.id); emit('update:show', false)"
        >
          <div class="picker__names">
            <b>{{ nameOf(p) }}</b>
            <span lang="zh-CN">{{ p.name_zh }}</span>
          </div>
          <span v-if="p.grade === 'blocked' || p.status !== 'active'" class="tag tag--danger">{{ $t('itinerary.blockedPoi') }}</span>
          <span v-else class="tag" :class="p.grade === 'hard' ? 'tag--ok' : 'tag--info'">{{ p.grade }}</span>
        </button>
        <div v-if="!pois.length" class="picker__empty">{{ $t('common.empty') }}</div>
      </div>
    </div>
  </van-popup>
</template>

<style scoped>
.picker { padding: 18px 16px 24px; }
.picker__title { font-family: var(--font-display); font-weight: 900; font-size: 17px; color: var(--ink-900); margin-bottom: 12px; }
.picker__search { display: flex; align-items: center; gap: 8px; border: 1.5px solid var(--line-strong); border-radius: 12px; padding: 0 12px; min-height: 44px; margin-bottom: 12px; color: var(--text-3); }
.picker__input { border: none; outline: none; flex: 1; font-size: 14px; background: transparent; color: var(--text); }
.picker__list { display: flex; flex-direction: column; gap: 8px; max-height: 48vh; overflow-y: auto; }
.picker__item {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  border: 1px solid var(--line-soft); background: var(--surface);
  border-radius: 12px; padding: 10px 12px; cursor: pointer; text-align: left;
  transition: all var(--dur-fast);
}
.picker__item:hover:not(:disabled) { border-color: var(--jade-400); background: var(--jade-050); }
.picker__item--blocked { opacity: 0.6; cursor: not-allowed; }
.picker__names { display: flex; flex-direction: column; min-width: 0; }
.picker__names b { font-size: 14px; color: var(--ink-900); }
.picker__names span { font-size: 12px; color: var(--text-3); }
.picker__empty { text-align: center; color: var(--text-3); font-size: 13px; padding: 20px; }
</style>