<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Popup as VanPopup } from 'vant'
import type { DayOrigin, DayOriginKind } from '@/api/types'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { poiName } from '@/utils/place'
import Icon from '@/components/Icon.vue'

/* 出发地 / 住宿共用同一个编辑面板：名称 + 地址手填，或从搜索选点
   kind='stay' 只是把这一天标成「从住宿点出发」，面板里没有价格、房型与任何预订动作 */
const props = defineProps<{ show: boolean; dayIndex: number | null; origin?: DayOrigin | null }>()
const emit = defineEmits<{
  'update:show': [boolean]
  save: [DayOrigin]
  remove: []
}>()

const auth = useAuthStore()
const kind = ref<DayOriginKind>('origin')
const name = ref('')
const address = ref('')
const located = ref(false)
const lat = ref<number | undefined>(undefined)
const lng = ref<number | undefined>(undefined)
const poiId = ref<number | undefined>(undefined)
const searching = ref(false)
const keyword = ref('')

watch(() => props.show, v => {
  if (!v) return
  const o = props.origin
  kind.value = o?.kind ?? 'origin'
  name.value = o?.name ?? ''
  address.value = o?.address ?? ''
  located.value = o?.located ?? false
  lat.value = o?.lat
  lng.value = o?.lng
  poiId.value = o?.poi_id
  searching.value = false
  keyword.value = ''
})

const candidates = computed(() => {
  const k = keyword.value.trim().toLowerCase()
  const all = api.listPois()
  const hit = k
    ? all.filter(p => [p.name_zh, p.name_en, p.name_vi, p.name_th, p.address_zh].some(x => (x ?? '').toLowerCase().includes(k)))
    : all
  return hit.slice(0, 12)
})

const canSave = computed(() => name.value.trim().length > 0)

function pick(id: number) {
  const p = api.listPois().find(x => x.id === id)
  if (!p) return
  name.value = poiName(p, auth.locale)
  address.value = p.address_zh
  located.value = !!p.amap_id
  lat.value = p.lat
  lng.value = p.lng
  poiId.value = p.id
  /* 选到住宿类点位（酒店/住处）时，类型默认标成住宿 */
  if (p.category === 'hotel') kind.value = 'stay'
  searching.value = false
  keyword.value = ''
}

function onNameInput() {
  /* 手填名称/地址后不再声称「已定位」 */
  if (!poiId.value) located.value = false
}
function onSave() {
  if (!canSave.value) return
  emit('save', {
    name: name.value.trim(),
    address: address.value.trim(),
    kind: kind.value,
    located: located.value,
    lat: lat.value,
    lng: lng.value,
    poi_id: poiId.value
  })
  emit('update:show', false)
}
function onRemove() {
  emit('remove')
  emit('update:show', false)
}
</script>

<template>
  <van-popup :show="show" position="bottom" round :style="{ maxHeight: '86vh' }" @update:show="v => emit('update:show', v)">
    <div class="pe">
      <div class="pe__head">
        <b>{{ origin ? $t('itinerary.editOrigin') : $t('itinerary.addOrigin') }}</b>
        <button type="button" class="pe__x" :aria-label="$t('common.close')" @click="emit('update:show', false)">
          <Icon name="close" :size="15" />
        </button>
      </div>
      <p class="pe__hint">{{ $t('itinerary.originDesc') }}</p>

      <div class="pe__kinds" role="group">
        <button
          type="button" class="pe__kind" :class="{ 'pe__kind--on': kind === 'origin' }"
          @click="kind = 'origin'"
        >
          <Icon name="flag" :size="14" /> {{ $t('itinerary.placeKindOrigin') }}
        </button>
        <button
          type="button" class="pe__kind" :class="{ 'pe__kind--on': kind === 'stay' }"
          @click="kind = 'stay'"
        >
          <Icon name="bed" :size="14" /> {{ $t('itinerary.placeKindStay') }}
        </button>
      </div>

      <label class="pe__label">{{ $t('itinerary.placeName') }}</label>
      <input v-model="name" class="field" :placeholder="$t('itinerary.placeNameHint')" @input="onNameInput" />

      <label class="pe__label">{{ $t('itinerary.placeAddress') }}</label>
      <input v-model="address" class="field" :placeholder="$t('itinerary.placeAddressHint')" @input="onNameInput" />

      <button type="button" class="pe__pick" @click="searching = !searching">
        <Icon name="search" :size="14" />
        {{ $t('itinerary.pickFromMap') }}
        <Icon name="chevron" :size="12" :style="{ transform: searching ? 'rotate(90deg)' : 'none' }" />
      </button>

      <div v-if="searching" class="pe__search">
        <div class="pe__searchbox">
          <Icon name="search" :size="14" />
          <input v-model="keyword" class="pe__searchinput" :placeholder="$t('itinerary.pickPlaceholder')" />
        </div>
        <div class="pe__results">
          <button v-for="p in candidates" :key="p.id" type="button" class="pe__result" @click="pick(p.id)">
            <span class="pe__resultname">{{ poiName(p, auth.locale) }}</span>
            <span class="pe__resultaddr" lang="zh-CN">{{ p.address_zh }}</span>
            <span v-if="!p.amap_id" class="pe__resulttag">{{ $t('itinerary.notLocated') }}</span>
          </button>
          <div v-if="!candidates.length" class="pe__empty">{{ $t('itinerary.pickEmpty') }}</div>
        </div>
      </div>

      <div class="pe__foot">
        <button type="button" class="btn btn--primary btn--block" :disabled="!canSave" @click="onSave">
          {{ $t('itinerary.savePlace') }}
        </button>
        <button v-if="origin" type="button" class="pe__del" @click="onRemove">
          <Icon name="trash" :size="13" /> {{ $t('itinerary.removeOrigin') }}
        </button>
      </div>
    </div>
  </van-popup>
</template>

<style scoped>
.pe { padding: 16px 16px calc(18px + env(safe-area-inset-bottom)); overflow-y: auto; max-height: 86vh; }
.pe__head { display: flex; align-items: center; gap: 10px; }
.pe__head b { flex: 1; font-family: var(--font-display); font-size: 16px; font-weight: 800; color: var(--ink-900); }
.pe__x {
  flex: none; width: 34px; height: 34px; display: grid; place-items: center;
  border: 1px solid var(--line); border-radius: 10px; background: var(--surface);
  color: var(--text-2); cursor: pointer;
}
.pe__hint { margin-top: 4px; font-size: 12px; color: var(--text-3); line-height: 1.6; }
.pe__kinds { display: flex; gap: 8px; margin: 12px 0 4px; }
.pe__kind {
  flex: 1; min-height: 40px;
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  border: 1px solid var(--line); border-radius: 11px; background: var(--surface);
  font-size: 13px; font-weight: 600; color: var(--text-2); cursor: pointer;
}
.pe__kind--on { border-color: var(--jade-500); background: var(--jade-050); color: var(--jade-700); font-weight: 700; }
.pe__label { display: block; margin: 12px 0 5px; font-size: 12px; font-weight: 700; color: var(--text-2); }
.pe__pick {
  display: inline-flex; align-items: center; gap: 6px;
  margin-top: 12px; padding: 0 12px; min-height: 40px;
  border: 1px dashed var(--jade-300); border-radius: 11px;
  background: transparent; color: var(--jade-700);
  font-size: 12.5px; font-weight: 700; cursor: pointer;
}
.pe__search { margin-top: 10px; }
.pe__searchbox {
  display: flex; align-items: center; gap: 8px;
  border: 1.5px solid var(--line-strong); border-radius: 11px;
  padding: 0 12px; min-height: 40px; color: var(--text-3);
}
.pe__searchinput { flex: 1; border: none; outline: none; background: transparent; font-size: 13.5px; color: var(--text); }
.pe__results { display: flex; flex-direction: column; gap: 6px; margin-top: 8px; max-height: 40vh; overflow-y: auto; }
.pe__result {
  display: flex; align-items: center; gap: 8px;
  padding: 9px 11px; min-height: 44px;
  border: 1px solid var(--line); border-radius: 11px; background: var(--surface);
  text-align: left; cursor: pointer; min-width: 0;
}
.pe__result:hover { border-color: var(--jade-300); background: var(--jade-050); }
.pe__resultname {
  min-width: 0; flex: none; max-width: 45%;
  font-size: 13px; font-weight: 700; color: var(--ink-900);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.pe__resultaddr {
  flex: 1; min-width: 0; font-size: 11.5px; color: var(--text-3);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.pe__resulttag { flex: none; font-size: 10.5px; color: var(--text-3); }
.pe__empty { padding: 16px; text-align: center; font-size: 12.5px; color: var(--text-3); }
.pe__foot { margin-top: 16px; display: flex; flex-direction: column; gap: 8px; }
.pe__del {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 44px; border: none; border-radius: 12px;
  background: var(--cinnabar-soft); color: var(--cinnabar);
  font-size: 13px; font-weight: 700; cursor: pointer;
}
</style>
