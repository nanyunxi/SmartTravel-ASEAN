<script setup lang="ts">
/**
 * 助手侧统一气泡外壳（对话气泡统一改造 Task 1）。
 *
 * 原先助手文本至少有 4 套样式：.cw__say（无 max-width）、.cw__explain（多一行标题）、
 * .cw__clarify（琥珀色）、以及各类交互卡。本组件把**纯文本类**助手气泡收敛为同一套
 * 外壳规范（左对齐、max-width 82%、圆角 16 16 16 4、边框/阴影/字号/行高/内边距统一），
 * 交互卡（SlotCard/AskCard/RecommendCard/ConflictCard/OriginPicker）与行程预览
 * .cw__plan 不套用，保留各自卡片样式。
 *
 * variant：
 * - plain：纯文本气泡（问答/闲聊回答、思考占位）
 * - titled：带标题行的气泡（仅行程解释，标题语义由后端 purpose 决定）
 * - note：轻提示气泡（固定澄清等，保留琥珀色语义但套用同一外壳规范）
 */
import Icon from '@/components/Icon.vue'
import type { ChatMessage } from '@/api/types'

const props = withDefaults(defineProps<{
  variant?: 'plain' | 'titled' | 'note'
  titleKey?: string
  icon?: string
  text?: string
  streamCaret?: boolean
  thinking?: boolean
  warnings?: ChatMessage['warnings']
}>(), {
  variant: 'plain',
  titleKey: '',
  icon: '',
  text: '',
  streamCaret: false,
  thinking: false,
  warnings: () => [],
})
</script>

<template>
  <div class="ab" :class="`ab--${variant}`">
    <!-- 标题行：仅 titled（行程解释）显示；问答/闲聊不传 titleKey，天然不出现「行程说明」 -->
    <div v-if="variant === 'titled' && titleKey" class="ab__head">
      <Icon v-if="icon" name="spark" :size="13" />
      <span>{{ $t(titleKey) }}</span>
    </div>

    <!-- 思考占位：三点跳动（纯 CSS，prefers-reduced-motion 下自动停） -->
    <p v-if="thinking" class="ab__thinking">
      <span class="ab__typing"><i /><i /><i /></span>
      {{ $t('chat.thinking') }}
    </p>
    <!-- note（固定澄清）：图标与文案同行 -->
    <p v-else-if="variant === 'note'" class="ab__note">
      <Icon v-if="icon" :name="icon" :size="14" />
      <span>{{ text }}</span>
    </p>
    <p v-else-if="text" :class="{ 'stream-caret': streamCaret }">{{ text }}</p>

    <div v-if="warnings?.length" class="ab__warns">
      <span v-for="w in warnings" :key="w.code" class="tag tag--warn">
        {{ w.message || w.code }}
      </span>
    </div>
  </div>
</template>

<style scoped>
/* 统一外壳：与用户气泡 .cw__user / 首屏 .cw__greet 同宽、同圆角方向 */
.ab {
  align-self: flex-start;
  max-width: 82%;
  background: var(--surface);
  border: 1px solid var(--line-soft);
  border-radius: 16px 16px 16px 4px;
  padding: 11px 14px;
  color: var(--text);
  font-size: 14px;
  line-height: 1.7;
  text-align: left;
  box-shadow: var(--shadow-1);
}
/* note（固定澄清）：保留琥珀色语义，但宽度/圆角/间距与外壳一致 */
.ab--note {
  background: var(--amber-050);
  border-color: var(--amber);
  color: var(--ink-800);
  font-size: 13.5px;
  line-height: 1.6;
}
.ab--thinking {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-3);
  font-size: 13px;
  box-shadow: none;
}
.ab__head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 800;
  color: var(--jade-700);
  letter-spacing: 0.03em;
  margin-bottom: 6px;
}
.ab--note .ab__head {
  color: var(--amber-deep);
}
.ab p {
  margin: 0;
}
.ab__note {
  display: flex;
  align-items: flex-start;
  gap: 7px;
}
.ab__note span {
  flex: 1;
}
.ab__thinking {
  display: flex;
  align-items: center;
  gap: 8px;
}
.ab__typing {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}
.ab__typing i {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--jade-400);
  opacity: 0.5;
  animation: abTyping 1.2s ease-in-out infinite;
}
.ab__typing i:nth-child(2) { animation-delay: 0.15s; }
.ab__typing i:nth-child(3) { animation-delay: 0.3s; }
@keyframes abTyping {
  0%, 60%, 100% { opacity: 0.35; transform: translateY(0); }
  30% { opacity: 1; transform: translateY(-3px); }
}
@media (prefers-reduced-motion: reduce) {
  .ab__typing i { animation: none; opacity: 0.7; }
}
.ab__warns {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 9px;
}
</style>
