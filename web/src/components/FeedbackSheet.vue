<script setup lang="ts">
import { ref } from 'vue'
import { Popup as VanPopup } from 'vant'
import { api } from '@/api/client'
import { useUiStore } from '@/stores/ui'
import Icon from './Icon.vue'

const props = defineProps<{ show: boolean; factId: number | null; original?: string; itineraryId?: number | null }>()
const emit = defineEmits<{ 'update:show': [boolean] }>()
const ui = useUiStore()
const value = ref('')
const note = ref('')
const kind = ref<'wrong' | 'onsite_answer'>('wrong')
const sending = ref(false)

function submit() {
  if (!value.value.trim()) return
  sending.value = true
  try {
    api.submitFeedback({ fact_id: props.factId, itinerary_id: props.itineraryId ?? null, kind: kind.value, user_value: value.value.trim(), note: note.value.trim() })
    ui.toastKey('itinerary.feedbackOk', 'success')
    value.value = ''
    note.value = ''
    emit('update:show', false)
  } catch (e) {
    ui.errToast(e)
  } finally { sending.value = false }
}
</script>

<template>
  <van-popup :show="show" position="bottom" round @update:show="emit('update:show', $event)">
    <div class="fb">
      <div class="fb__title">{{ $t('itinerary.feedbackTitle') }}</div>
      <div v-if="original" class="fb__original">{{ $t('admin.original') }}：{{ original }}</div>
      <div class="fb__kinds">
        <button class="fb__kind" :class="{ 'fb__kind--on': kind === 'wrong' }" @click="kind = 'wrong'">{{ $t('itinerary.feedback') }}</button>
        <button class="fb__kind" :class="{ 'fb__kind--on': kind === 'onsite_answer' }" @click="kind = 'onsite_answer'">{{ $t('itinerary.onsite') }}</button>
      </div>
      <textarea v-model="value" class="field fb__input" rows="3" :placeholder="$t('itinerary.feedbackPlaceholder')" />
      <div class="fb__hint">{{ $t('itinerary.onsiteHint') }}</div>
      <button class="btn btn--seal btn--block" :disabled="!value.trim() || sending" @click="submit">
        <Icon name="flag" :size="15" /> {{ $t('itinerary.feedbackSend') }}
      </button>
    </div>
  </van-popup>
</template>

<style scoped>
.fb { padding: 20px 18px 26px; }
.fb__title { font-family: var(--font-display); font-weight: 900; font-size: 17px; color: var(--ink-900); margin-bottom: 8px; }
.fb__original { font-size: 12.5px; color: var(--text-2); background: var(--paper); border-radius: 8px; padding: 8px 10px; margin-bottom: 12px; }
.fb__kinds { display: flex; gap: 8px; margin-bottom: 12px; }
.fb__kind { flex: 1; border: 1.5px solid var(--line); background: var(--surface); border-radius: 10px; padding: 8px; font-size: 13px; font-weight: 600; color: var(--text-2); cursor: pointer; transition: all var(--dur-fast); }
.fb__kind--on { border-color: var(--cinnabar); color: var(--cinnabar-deep); background: var(--cinnabar-soft); }
.fb__input { resize: none; margin-bottom: 8px; }
.fb__hint { font-size: 11.5px; color: var(--text-3); margin-bottom: 14px; }
</style>