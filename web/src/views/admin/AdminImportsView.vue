<script setup lang="ts">
import { ref, computed } from 'vue'
import { api } from '@/api/client'
import type { ImportBatch } from '@/api/types'
import { useUiStore } from '@/stores/ui'
import Icon from '@/components/Icon.vue'

const ui = useUiStore()
const fileEl = ref<HTMLInputElement | null>(null)
const dragging = ref(false)
const version = ref(0)
const lastBatch = ref<ImportBatch | null>(null)
const batches = computed(() => { void version.value; return api.listImports() })

function handleFile(file: File) {
  const reader = new FileReader()
  reader.onload = () => {
    const text = String(reader.result ?? '')
    lastBatch.value = api.importCsv(file.name, text)
    version.value++
    ui.toastKey('admin.importOk', 'success')
  }
  reader.readAsText(file, 'utf-8')
}
function onPick(e: Event) {
  const f = (e.target as HTMLInputElement).files?.[0]
  if (f) handleFile(f)
  ;(e.target as HTMLInputElement).value = ''
}
function onDrop(e: DragEvent) {
  dragging.value = false
  const f = e.dataTransfer?.files?.[0]
  if (f) handleFile(f)
}
function downloadErrors(b: ImportBatch) {
  const rows = [['row', 'field', 'message'], ...b.errors.map(x => [String(x.row), x.field, x.message])]
  const csv = rows.map(r => r.map(c => `"${c.replace(/"/g, '""')}"`).join(',')).join('\n')
  const blob = new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' })
  const a = document.createElement('a')
  a.download = `import-errors-${b.id}.csv`
  a.href = URL.createObjectURL(blob)
  a.click()
  URL.revokeObjectURL(a.href)
}
const TEMPLATE = 'fact_key,category,poi_name,question,answer_value,answer_text,source_title,publisher,source_url,source_type,source_quote,locator,fetched_at,published_at,valid_until,review_due_at,verified_level,constraint_grade,conflict_group\n'
function downloadTemplate() {
  const blob = new Blob(['\ufeff' + TEMPLATE], { type: 'text/csv;charset=utf-8' })
  const a = document.createElement('a')
  a.download = 'facts-import-template.csv'
  a.href = URL.createObjectURL(blob)
  a.click()
  URL.revokeObjectURL(a.href)
}
</script>

<template>
  <div class="ai">
    <div
      class="ai__drop"
      :class="{ 'ai__drop--over': dragging }"
      @click="fileEl?.click()"
      @dragover.prevent="dragging = true"
      @dragleave="dragging = false"
      @drop.prevent="onDrop"
    >
      <Icon name="download" :size="26" />
      <b>{{ $t('admin.importCsv') }}</b>
      <p>{{ $t('admin.dropHint') }}</p>
      <input ref="fileEl" type="file" accept=".csv,text/csv" hidden @change="onPick" />
    </div>
    <button class="btn btn--ghost btn--sm ai__tpl" @click="downloadTemplate"><Icon name="doc" :size="14" /> 下载表头模板</button>

    <!-- 最近结果 -->
    <section v-if="lastBatch" class="ai__result card anim-fade-up">
      <div class="ai__resulthead">
        <b>{{ lastBatch.filename }}</b>
        <span class="tag tag--ok">{{ $t('admin.okCount') }} {{ lastBatch.ok_count }}</span>
        <span class="tag" :class="lastBatch.error_count ? 'tag--danger' : 'tag--ghost'">{{ $t('admin.errors') }} {{ lastBatch.error_count }}</span>
        <span class="tag tag--ghost">{{ $t('admin.rowCount') }} {{ lastBatch.row_count }}</span>
      </div>
      <div v-if="lastBatch.errors.length" class="ai__errors">
        <table>
          <thead><tr><th>{{ $t('admin.row') }}</th><th>{{ $t('admin.field') }}</th><th>{{ $t('admin.message') }}</th></tr></thead>
          <tbody>
            <tr v-for="(e, i) in lastBatch.errors.slice(0, 20)" :key="i">
              <td class="num">{{ e.row }}</td><td class="ai__field">{{ e.field }}</td><td>{{ e.message }}</td>
            </tr>
          </tbody>
        </table>
        <button class="btn btn--ghost btn--sm" @click="downloadErrors(lastBatch!)"><Icon name="download" :size="13" /> {{ $t('admin.downloadErrors') }}</button>
      </div>
    </section>

    <!-- 批次历史 -->
    <div class="section-head"><span class="section-head__zh">导入批次</span></div>
    <div v-if="batches.length" class="ai__batches">
      <div v-for="b in batches" :key="b.id" class="ai__batch card">
        <div class="ai__batchmain">
          <b>{{ b.filename }}</b>
          <span class="num">{{ b.created_at.slice(0, 16).replace('T', ' ') }}</span>
        </div>
        <div class="ai__batchstats">
          <span class="tag tag--ok">{{ b.ok_count }}</span>
          <span class="tag" :class="b.error_count ? 'tag--danger' : 'tag--ghost'">{{ b.error_count }}</span>
          <button v-if="b.errors.length" class="btn btn--ghost btn--sm" @click="downloadErrors(b)">{{ $t('admin.downloadErrors') }}</button>
        </div>
      </div>
    </div>
    <p v-else class="ai__none">{{ $t('common.empty') }}</p>
  </div>
</template>

<style scoped>
.ai__drop {
  border: 2px dashed var(--jade-300);
  background: var(--jade-050);
  border-radius: var(--r-lg);
  padding: 34px 20px;
  display: flex; flex-direction: column; align-items: center; gap: 6px;
  color: var(--jade-700); cursor: pointer; text-align: center;
  transition: all var(--dur-fast);
}
.ai__drop:hover, .ai__drop--over { border-color: var(--jade-500); background: var(--jade-100); transform: translateY(-1px); }
.ai__drop b { font-size: 15px; }
.ai__drop p { font-size: 12px; color: var(--text-3); }
.ai__tpl { margin-top: 10px; }
.ai__result { margin-top: 16px; padding: 14px; }
.ai__resulthead { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
.ai__resulthead b { font-size: 13.5px; color: var(--ink-900); margin-right: auto; }
.ai__errors table { width: 100%; border-collapse: collapse; font-size: 12px; margin-bottom: 10px; }
.ai__errors th { text-align: left; background: var(--cinnabar-soft); color: var(--cinnabar-deep); padding: 6px 9px; font-size: 11px; }
.ai__errors td { padding: 6px 9px; border-bottom: 1px solid var(--line-soft); }
.ai__field { font-family: var(--font-mono); font-size: 11px; }
.ai__batches { display: flex; flex-direction: column; gap: 8px; }
.ai__batch { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 11px 14px; flex-wrap: wrap; }
.ai__batchmain { display: flex; flex-direction: column; }
.ai__batchmain b { font-size: 13px; color: var(--ink-900); }
.ai__batchmain span { font-size: 10.5px; color: var(--text-3); }
.ai__batchstats { display: flex; align-items: center; gap: 6px; }
.ai__none { color: var(--text-3); font-size: 12.5px; }
</style>