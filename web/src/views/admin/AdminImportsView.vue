<script setup lang="ts">
import { ref, computed } from 'vue'
import { api, CSV_HEADER } from '@/api/client'
import type { ImportBatch } from '@/api/types'
import { useUiStore } from '@/stores/ui'
import Icon from '@/components/Icon.vue'

const ui = useUiStore()
const fileEl = ref<HTMLInputElement | null>(null)
const dragging = ref(false)
const version = ref(0)
const lastBatch = ref<ImportBatch | null>(null)
const batches = computed(() => { void version.value; return api.listImports() })

/* 预览态：解析后先展示，再校验入库 */
const preview = ref<{ filename: string; kind: 'csv' | 'md'; rows: Record<string, string>[]; headerError?: string; text: string } | null>(null)

function handleFile(file: File) {
  const reader = new FileReader()
  reader.onload = () => {
    const text = String(reader.result ?? '')
    const parsed = api.parseImportFile(file.name, text)
    preview.value = { filename: file.name, text, ...parsed }
    lastBatch.value = null
  }
  reader.readAsText(file, 'utf-8')
}
async function commitPreview() {
  if (!preview.value) return
  const p = preview.value
  try {
    // mock 同步入库；真实后端 POST /admin/imports（multipart，仅支持 CSV），逐行校验在服务端做
    lastBatch.value = await api.importFile(p.filename, p.text)
  } catch (e) {
    ui.handleApiError(e)
    return
  }
  preview.value = null
  version.value++
  ui.toastKey('admin.importOk', 'success')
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
function downloadTemplate() {
  const blob = new Blob(['\ufeff' + CSV_HEADER.join(',') + '\n'], { type: 'text/csv;charset=utf-8' })
  const a = document.createElement('a')
  a.download = 'facts-import-template.csv'
  a.href = URL.createObjectURL(blob)
  a.click()
  URL.revokeObjectURL(a.href)
}
function downloadMdTemplate() {
  const tpl = '---\nfact_key: "poi:1:taboo"\ncategory: "taboo"\npoi_amap_id: "B0FFG1WEST"\nquestion: "西街有什么禁忌？"\nsource_title: "阳朔县政府公示"\npublisher: "阳朔县人民政府"\nsource_url: "https://www.yangshuo.gov.cn/placeholder"\nsource_quote: "此处填写不少于十五字的原文片段，用于回跳核对"\nlocator: "正文第2段"\nfetched_at: "2026-11-25"\nreview_due_at: "2027-05-24"\nverified_level: "A"\nconstraint_grade: "reference"\n---\n正文写在这里，导入后进入 answer_text 字段。'
  const blob = new Blob([tpl], { type: 'text/markdown;charset=utf-8' })
  const a = document.createElement('a')
  a.download = 'facts-import-template.md'
  a.href = URL.createObjectURL(blob)
  a.click()
  URL.revokeObjectURL(a.href)
}
const PREVIEW_COLS = ['fact_key', 'category', 'question', 'verified_level', 'constraint_grade']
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
      <b>{{ $t('admin.importFile') }}</b>
      <p>{{ $t('admin.dropHint') }}</p>
      <input ref="fileEl" type="file" accept=".csv,.md,text/csv,text/markdown" hidden @change="onPick" />
    </div>
    <div class="ai__tpls">
      <button class="btn btn--ghost btn--sm" @click="downloadTemplate"><Icon name="doc" :size="14" /> {{ $t('admin.csvTemplate') }}</button>
      <button class="btn btn--ghost btn--sm" @click="downloadMdTemplate"><Icon name="doc" :size="14" /> {{ $t('admin.mdTemplate') }}</button>
    </div>

    <!-- 预览 -->
    <section v-if="preview" class="ai__result card anim-fade-up">
      <div class="ai__resulthead">
        <b>{{ preview.filename }}</b>
        <span class="tag tag--jade">{{ preview.kind.toUpperCase() }}</span>
        <span class="tag tag--ghost">{{ $t('admin.rowCount') }} {{ preview.rows.length }}</span>
      </div>
      <p v-if="preview.headerError" class="ai__headererror"><Icon name="warn" :size="14" /> {{ preview.headerError }}</p>
      <template v-else>
        <div class="ai__preview">
          <table>
            <thead><tr><th>#</th><th v-for="c in PREVIEW_COLS" :key="c">{{ c }}</th></tr></thead>
            <tbody>
              <tr v-for="(r, i) in preview.rows.slice(0, 20)" :key="i">
                <td class="num">{{ i + 2 }}</td>
                <td v-for="c in PREVIEW_COLS" :key="c" class="ai__cell">{{ r[c] || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="ai__previewacts">
          <button class="btn btn--primary btn--sm" @click="commitPreview"><Icon name="check" :size="14" /> {{ $t('admin.validateCommit') }}</button>
          <button class="btn btn--ghost btn--sm" @click="preview = null">{{ $t('common.cancel') }}</button>
        </div>
      </template>
    </section>

    <!-- 最近结果：逐行校验 -->
    <section v-if="lastBatch" class="ai__result card anim-fade-up">
      <div class="ai__resulthead">
        <b>{{ lastBatch.filename }}</b>
        <span class="tag tag--ok">{{ $t('admin.okCount') }} {{ lastBatch.ok_count }}</span>
        <span class="tag" :class="lastBatch.error_count ? 'tag--danger' : 'tag--ghost'">{{ $t('admin.errors') }} {{ lastBatch.error_count }}</span>
        <span class="tag tag--ghost">{{ $t('admin.rowCount') }} {{ lastBatch.row_count }}</span>
      </div>
      <div class="ai__rows">
        <div v-for="r in lastBatch.results.slice(0, 20)" :key="r.row" class="ai__row" :class="{ 'ai__row--bad': !r.ok && !r.skipped, 'ai__row--skip': r.skipped }">
          <span class="num ai__rowno">{{ r.row }}</span>
          <Icon :name="r.ok ? 'check' : r.skipped ? 'minus' : 'close'" :size="13" />
          <span class="ai__rowmsg">{{ r.ok ? (r.message ?? '入库') : (r.field ? `${r.field}：` : '') + r.message }}</span>
        </div>
      </div>
      <button v-if="lastBatch.errors.length" class="btn btn--ghost btn--sm" @click="downloadErrors(lastBatch!)"><Icon name="download" :size="13" /> {{ $t('admin.downloadErrors') }}</button>
    </section>

    <!-- 批次历史 -->
    <div class="section-head"><span class="section-head__zh">{{ $t('admin.importHistory') }}</span></div>
    <div v-if="batches.length" class="ai__batches">
      <div v-for="b in batches" :key="b.id" class="ai__batch card">
        <div class="ai__batchmain">
          <b>{{ b.filename }}</b>
          <span class="num">{{ b.created_at.slice(0, 16).replace('T', ' ') }} · {{ b.kind.toUpperCase() }}</span>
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
.ai__tpls { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
.ai__result { margin-top: 16px; padding: 14px; }
.ai__resulthead { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
.ai__resulthead b { font-size: 13.5px; color: var(--ink-900); margin-right: auto; }
.ai__headererror { display: flex; align-items: center; gap: 7px; color: var(--cinnabar); font-size: 13px; }
.ai__preview { overflow-x: auto; margin-bottom: 10px; }
.ai__preview table { width: 100%; border-collapse: collapse; font-size: 12px; min-width: 560px; }
.ai__preview th { text-align: left; background: var(--paper-2); color: var(--text-2); padding: 6px 9px; font-size: 11px; font-family: var(--font-mono); }
.ai__preview td { padding: 6px 9px; border-bottom: 1px solid var(--line-soft); }
.ai__cell { max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ai__previewacts { display: flex; gap: 8px; }
.ai__rows { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; }
.ai__row { display: flex; align-items: center; gap: 8px; font-size: 12px; padding: 5px 9px; border-radius: 8px; background: var(--ok-soft); color: var(--ok); }
.ai__row--bad { background: var(--cinnabar-soft); color: var(--cinnabar-deep); }
.ai__row--skip { background: var(--paper-2); color: var(--text-3); }
.ai__rowno { width: 26px; flex: none; font-weight: 700; }
.ai__rowmsg { min-width: 0; }
.ai__batches { display: flex; flex-direction: column; gap: 8px; }
.ai__batch { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 11px 14px; flex-wrap: wrap; }
.ai__batchmain { display: flex; flex-direction: column; }
.ai__batchmain b { font-size: 13px; color: var(--ink-900); }
.ai__batchmain span { font-size: 10.5px; color: var(--text-3); }
.ai__batchstats { display: flex; align-items: center; gap: 6px; }
.ai__none { color: var(--text-3); font-size: 12.5px; }
</style>