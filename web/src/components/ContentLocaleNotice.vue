<script setup lang="ts">
import { useAuthStore } from '@/stores/auth'

/* 泰语界面下的内容层回退提示（设计文档 §10.1：th-TH 的界面用泰语，行程 / 出处 / 解释等内容回退 en）。
   只提示、不阻塞，也不改内容生成与回退逻辑；文案走四语 key，不硬编码。
   放在内容区顶部（行程 / 分享 / 离线 / 对话）。中文对照卡（LocalCardView）本身是中文卡片，不使用本组件。 */
const auth = useAuthStore()
</script>

<template>
  <div v-if="auth.isTh" class="content-notice" role="status">{{ $t('content.thFallbackNotice') }}</div>
</template>

<style scoped>
.content-notice {
  margin-bottom: 12px;
  padding: 9px 12px;
  border: 1px solid var(--amber);
  border-radius: 12px;
  background: var(--amber-soft);
  color: var(--amber-deep);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.55;
}
</style>
