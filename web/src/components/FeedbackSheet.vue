<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Popup as VanPopup } from 'vant'
import { api } from '@/api/client'
import { useUiStore } from '@/stores/ui'
import Icon from './Icon.vue'

/* 事实反馈抽屉，两种入口共用：
   - itinerary（默认）：行程站点卡片「这条不对」，带 fact_id；
   - scenic：景区详情页「报告问题」，无 fact 归属，携带 scenic_id / scenic_name 上下文。 */
const props = withDefaults(defineProps<{
  show: boolean
  factId: number | null
  original?: string
  itineraryId?: number | null
  mode?: 'itinerary' | 'scenic'
  scenicId?: string | null
  scenicName?: string
}>(), { itineraryId: null, mode: 'itinerary', scenicId: null, scenicName: '' })
const emit = defineEmits<{ 'update:show': [boolean] }>()
const { t } = useI18n()
const ui = useUiStore()
const value = ref('')
const note = ref('')
const kind = ref<'wrong' | 'onsite_answer' | 'missing'>('wrong')
const sending = ref(false)

const isScenic = props.mode === 'scenic'

async function submit() {
  if (!value.value.trim()) return
  sending.value = true
  try {
    // mock 同步入库；真实后端 POST /facts/{id}/feedback（无 fact 归属的反馈后端没有接口，api 层抛 UNSUPPORTED_BY_SERVER）
    await api.submitFeedback({
      fact_id: isScenic ? null : props.factId,
      itinerary_id: props.itineraryId ?? null,
      kind: kind.value,
      user_value: value.value.trim(),
      note: note.value.trim(),
      scenic_id: isScenic ? props.scenicId : null,
      scenic_name: isScenic ? props.scenicName : null
    })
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
      <div class="fb__title">{{ isScenic ? $t('scenicDetail.reportIssue') : $t('itinerary.feedbackTitle') }}</div>
      <div v-if="isScenic && scenicName" class="fb__original">{{ $t('scenicDetail.issueContext') }}：{{ scenicName }}<template v-if="scenicId">（{{ scenicId }}）</template></div>
      <div v-else-if="original" class="fb__original">{{ $t('admin.original') }}：{{ original }}</div>
      <div class="fb__kinds">
        <button class="fb__kind" :class="{ 'fb__kind--on': kind === 'wrong' }" @click="kind = 'wrong'">
          {{ isScenic ? $t('scenicDetail.issueWrong') : $t('itinerary.feedback') }}
        </button>
        <button v-if="isScenic" class="fb__kind" :class="{ 'fb__kind--on': kind === 'missing' }" @click="kind = 'missing'">{{ $t('scenicDetail.issueMissing') }}</button>
        <button v-else class="fb__kind" :class="{ 'fb__kind--on': kind === 'onsite_answer' }" @click="kind = 'onsite_answer'">{{ $t('itinerary.onsite') }}</button>
      </div>
      <textarea v-model="value" class="field fb__input" rows="3" :placeholder="$t('itinerary.feedbackPlaceholder')" />
      <div class="fb__hint">{{ isScenic ? $t('scenicDetail.issueHint') : $t('itinerary.onsiteHint') }}</div>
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
.fb__kind { flex: 1; border: 1.5px solid var(--line-strong); background: var(--surface); border-radius: 10px; padding: 8px; min-height: 44px; font-size: 13px; font-weight: 600; color: var(--text-2); cursor: pointer; transition: all var(--dur-fast); }
.fb__kind--on { border-color: var(--cinnabar); color: var(--cinnabar-deep); background: var(--cinnabar-soft); }
.fb__input { resize: none; margin-bottom: 8px; }
.fb__hint { font-size: 12px; color: var(--text-3); margin-bottom: 14px; }
</style>
