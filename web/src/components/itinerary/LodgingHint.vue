<script setup lang="ts">
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { lodgingFor } from '@/data/lodging'
import Icon from '@/components/Icon.vue'

/* 住宿区域建议（信息层）：折叠入口 + 就地展开；只做区域级建议，无酒店名与预订入口。
   城市页传 cityKey（guilin 市区 / yangshuo），行程出发地附近按当天城市传入。 */
const props = defineProps<{ cityKey: string | null | undefined }>()
const { t } = useI18n()
const open = ref(false)
const areas = computed(() => lodgingFor(props.cityKey))
</script>

<template>
  <div v-if="areas.length" class="lodging">
    <button type="button" class="lodging__toggle" :aria-expanded="open" @click="open = !open">
      <Icon name="bed" :size="13" />
      <span>{{ $t('lodging.title') }}</span>
      <Icon name="chevron" :size="11" :style="{ transform: open ? 'rotate(90deg)' : 'none' }" />
    </button>
    <div v-if="open" class="lodging__list">
      <div v-for="a in areas" :key="a.area" class="lodging__item">
        <b lang="zh-CN">{{ a.area }}</b>
        <span>{{ $t('lodging.fit') }}：<span lang="zh-CN">{{ a.fit }}</span></span>
        <span>{{ $t('lodging.price') }}：<span lang="zh-CN">{{ a.price }}</span></span>
        <span>{{ $t('lodging.transport') }}：<span lang="zh-CN">{{ a.transport }}</span></span>
        <small class="lodging__src" lang="zh-CN">{{ a.source.name }} · {{ a.source.capturedAt }}</small>
      </div>
      <small class="lodging__note">{{ $t('lodging.note') }}</small>
    </div>
  </div>
</template>

<style scoped>
.lodging { min-width: 0; }
.lodging__toggle {
  display: inline-flex; align-items: center; gap: 5px;
  min-height: 36px; padding: 0 10px;
  border: 1px dashed var(--line-strong); border-radius: 999px;
  background: var(--surface); color: var(--text-2);
  font-size: 12px; font-weight: 600; cursor: pointer;
}
.lodging__toggle:hover { color: var(--jade-700); border-color: var(--jade-300); }
.lodging__list {
  display: flex; flex-direction: column; gap: 8px;
  margin-top: 8px; padding: 10px 12px;
  border-radius: 12px; background: var(--paper-2);
}
.lodging__item { display: flex; flex-direction: column; gap: 2px; padding-bottom: 8px; border-bottom: 1px solid var(--line-soft); }
.lodging__item:last-of-type { border-bottom: 0; padding-bottom: 0; }
.lodging__item b { font-size: 12.5px; color: var(--ink-900); }
.lodging__item span { font-size: 11.5px; line-height: 1.55; color: var(--text-2); }
.lodging__src { margin-top: 2px; font-size: 10px; color: var(--text-3); }
.lodging__note { font-size: 10.5px; color: var(--text-3); line-height: 1.5; }
</style>
