<script setup lang="ts">
import { ref, computed } from 'vue'
import { Popup as VanPopup } from 'vant'
import { api } from '@/api/client'
import type { FactRecord } from '@/api/types'
import { useUiStore } from '@/stores/ui'
import Icon from '@/components/Icon.vue'

const ui = useUiStore()
const keyword = ref('')
const category = ref('')
const status = ref('')
const dueSort = ref(true)
const version = ref(0)

const facts = computed(() => {
  void version.value
  return api.listFacts({ keyword: keyword.value, category: category.value || undefined, status: status.value || undefined, dueSort: dueSort.value })
})
const total = computed(() => { void version.value; return api.listFacts().length })

const editing = ref<FactRecord | null>(null)
const editForm = ref({ answer_text: '', review_due_at: '', status: 'active', constraint_grade: 'reference' })
function openEdit(f: FactRecord) {
  editing.value = f
  editForm.value = { answer_text: f.answer_text, review_due_at: f.review_due_at ?? '', status: f.status, constraint_grade: f.constraint_grade }
}
function saveEdit() {
  if (!editing.value) return
  api.patchFact(editing.value.id, {
    answer_text: editForm.value.answer_text,
    review_due_at: editForm.value.review_due_at || null,
    status: editForm.value.status as FactRecord['status'],
    constraint_grade: editForm.value.constraint_grade as FactRecord['constraint_grade']
  })
  editing.value = null
  version.value++
  ui.toastKey('me.saved', 'success')
}
function markReviewed(f: FactRecord) {
  api.reviewFact(f.id)
  version.value++
  ui.toastKey('admin.reviewedOk', 'success')
}
async function offline(f: FactRecord) {
  const ok = await ui.confirm('', '下线后用户侧立即不可见，确认？')
  if (!ok) return
  api.offlineFact(f.id)
  version.value++
  ui.toastKey('admin.offlineOk', 'success')
}
function poiName(f: FactRecord): string {
  if (!f.poi_id) return '—'
  return api.listPois().find(p => p.id === f.poi_id)?.name_zh ?? String(f.poi_id)
}
function sourceTitle(f: FactRecord): string {
  return api.sourceOf(f)?.title ?? '内部待核'
}
function isDue(f: FactRecord): boolean {
  return !!f.review_due_at && f.review_due_at <= new Date().toISOString().slice(0, 10)
}
const CATS = ['ticket', 'hours', 'taboo', 'transfer', 'market']
const STATUSES = ['active', 'review', 'expired', 'conflict', 'offline']
</script>

<template>
  <div class="af">
    <div class="af__bar">
      <div class="af__search">
        <Icon name="search" :size="15" />
        <input v-model="keyword" :placeholder="$t('admin.search')" />
      </div>
      <select v-model="category" class="af__select">
        <option value="">{{ $t('admin.category') }}：{{ $t('admin.all') }}</option>
        <option v-for="c in CATS" :key="c" :value="c">{{ $t(`admin.catVals.${c}`) }}</option>
      </select>
      <select v-model="status" class="af__select">
        <option value="">{{ $t('admin.status') }}：{{ $t('admin.all') }}</option>
        <option v-for="s in STATUSES" :key="s" :value="s">{{ s }}</option>
      </select>
      <label class="af__due">
        <input type="checkbox" v-model="dueSort" /> {{ $t('admin.dueSort') }}
      </label>
      <span class="af__total">{{ $t('admin.factsTotal', { n: total }) }}</span>
    </div>

    <div class="af__table card">
      <table>
        <thead>
          <tr>
            <th>{{ $t('admin.question') }} / key</th>
            <th>POI</th>
            <th>{{ $t('admin.category') }}</th>
            <th>{{ $t('admin.answer') }}</th>
            <th>{{ $t('admin.grade') }}</th>
            <th>{{ $t('admin.source') }}</th>
            <th>{{ $t('admin.fetchedAt') }} / {{ $t('admin.publishedAt') }}</th>
            <th>{{ $t('admin.reviewDueAt') }}</th>
            <th>{{ $t('admin.status') }}</th>
            <th>{{ $t('admin.actions') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="f in facts" :key="f.id" :class="{ 'af__row--due': isDue(f) && f.status === 'active' }">
            <td class="af__q">
              <b>{{ f.question }}</b>
              <span class="af__key">{{ f.fact_key }}</span>
              <span v-if="f.conflict_group" class="tag tag--warn af__conflict">{{ f.conflict_group }}</span>
            </td>
            <td>{{ poiName(f) }}</td>
            <td><span class="tag tag--jade">{{ $t(`admin.catVals.${f.category}`) }}</span></td>
            <td class="af__answer">{{ f.answer_text }}</td>
            <td>
              <span class="tag" :class="f.constraint_grade === 'hard' ? 'tag--ok' : f.constraint_grade === 'reference' ? 'tag--info' : 'tag--danger'">{{ f.constraint_grade }}</span>
              <span v-if="f.grade_exception" class="af__exception" :title="f.grade_exception">{{ $t('admin.exception') }}</span>
            </td>
            <td class="af__src">
              {{ sourceTitle(f) }}
              <span class="tag tag--ghost af__level">{{ f.verified_level }}</span>
            </td>
            <td class="num af__dates">{{ f.fetched_at }}<br><span>{{ api.sourceOf(f)?.published_at ?? '—' }}</span></td>
            <td class="num" :class="{ 'af__duecell': isDue(f) }">{{ f.review_due_at ?? '—' }}</td>
            <td><span class="tag" :class="f.status === 'active' ? 'tag--ok' : f.status === 'offline' ? 'tag--ghost' : 'tag--warn'">{{ f.status }}</span></td>
            <td class="af__acts">
              <button class="af__act" :title="$t('admin.edit')" @click="openEdit(f)"><Icon name="edit" :size="14" /></button>
              <button class="af__act af__act--ok" :title="$t('admin.markReviewed')" @click="markReviewed(f)"><Icon name="check" :size="14" /></button>
              <button class="af__act af__act--danger" :title="$t('admin.offline')" @click="offline(f)"><Icon name="trash" :size="14" /></button>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-if="!facts.length" class="af__empty">{{ $t('common.empty') }}</div>
    </div>

    <!-- 编辑抽屉 -->
    <van-popup :show="!!editing" position="right" :style="{ width: 'min(420px, 92vw)', height: '100%' }" @update:show="v => { if (!v) editing = null }"><div class="af__drawerhead"><b>{{ $t('admin.edit') }}</b><button class="af__drawerclose" @click="editing = null">✕</button></div>
      <div class="af__edit" v-if="editing">
        <div class="af__editkey">{{ editing.fact_key }}</div>
        <label>{{ $t('admin.answer') }}</label>
        <textarea v-model="editForm.answer_text" class="field" rows="4" />
        <label>{{ $t('admin.reviewDueAt') }}</label>
        <input v-model="editForm.review_due_at" class="field" type="date" />
        <label>{{ $t('admin.status') }}</label>
        <select v-model="editForm.status" class="field">
          <option v-for="s in STATUSES" :key="s" :value="s">{{ s }}</option>
        </select>
        <label>{{ $t('admin.grade') }}</label>
        <select v-model="editForm.constraint_grade" class="field">
          <option value="hard">hard</option>
          <option value="reference">reference</option>
          <option value="blocked">blocked</option>
        </select>
        <div class="af__editquote">
          <b>{{ $t('admin.quote') }}</b>
          <p lang="zh-CN">{{ editing.source_quote || '（无原文 — 不可入库项）' }}</p>
        </div>
        <div class="af__editbtns">
          <button class="btn btn--ghost" @click="editing = null">{{ $t('admin.cancel') }}</button>
          <button class="btn btn--primary" @click="saveEdit">{{ $t('admin.save') }}</button>
        </div>
      </div>
    </van-popup>
  </div>
</template>

<style scoped>
.af__bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 14px; }
.af__search { display: flex; align-items: center; gap: 8px; border: 1.5px solid var(--line); background: var(--surface); border-radius: 11px; padding: 8px 12px; flex: 1; min-width: 200px; color: var(--text-3); }
.af__search input { border: none; outline: none; flex: 1; font-size: 13.5px; background: transparent; color: var(--text); }
.af__select { border: 1.5px solid var(--line); background: var(--surface); border-radius: 11px; padding: 8px 10px; font-size: 12.5px; color: var(--text); outline: none; cursor: pointer; }
.af__due { display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; color: var(--text-2); cursor: pointer; }
.af__total { font-size: 12px; color: var(--text-3); margin-left: auto; }
.af__table { overflow-x: auto; padding: 0; }
.af__table table { width: 100%; border-collapse: collapse; font-size: 12.5px; min-width: 900px; }
.af__table th {
  text-align: left; padding: 10px 12px;
  background: var(--paper-2); color: var(--text-2);
  font-size: 11.5px; letter-spacing: 0.03em;
  border-bottom: 1px solid var(--line);
  position: sticky; top: 0;
}
.af__table td { padding: 10px 12px; border-bottom: 1px solid var(--line-soft); vertical-align: top; color: var(--text); }
.af__row--due { background: #fdf6ec; }
.af__q b { display: block; font-size: 12.5px; color: var(--ink-900); }
.af__key { font-family: var(--font-mono); font-size: 10.5px; color: var(--text-3); }
.af__conflict { margin-top: 3px; }
.af__answer { max-width: 220px; }
.af__exception { display: block; font-size: 10px; color: var(--amber-deep); margin-top: 3px; cursor: help; }
.af__src { max-width: 160px; font-size: 11.5px; }
.af__level { margin-left: 4px; }
.af__dates { font-size: 11px; white-space: nowrap; }
.af__dates span { color: var(--text-3); }
.af__duecell { color: var(--cinnabar); font-weight: 800; }
.af__acts { white-space: nowrap; }
.af__act {
  width: 28px; height: 28px; border-radius: 8px;
  border: 1px solid var(--line); background: var(--surface);
  display: inline-grid; place-items: center; cursor: pointer;
  color: var(--text-2); margin-right: 4px;
  transition: all var(--dur-fast);
}
.af__act:hover { border-color: var(--jade-400); color: var(--jade-700); background: var(--jade-050); }
.af__act--ok:hover { border-color: var(--ok); color: var(--ok); background: var(--ok-soft); }
.af__act--danger:hover { border-color: var(--cinnabar); color: var(--cinnabar); background: var(--cinnabar-soft); }
.af__empty { padding: 30px; text-align: center; color: var(--text-3); }
.af__drawerhead { display:flex; justify-content:space-between; align-items:center; padding:14px 16px; border-bottom:1px solid var(--line-soft); font-family:var(--font-display); font-weight:900; color:var(--ink-900); }
.af__drawerclose { border:none; background:none; font-size:15px; cursor:pointer; color:var(--text-3); }
.af__edit { padding: 16px; overflow-y:auto; max-height:calc(100% - 52px); display: flex; flex-direction: column; gap: 8px; }
.af__editkey { font-family: var(--font-mono); font-size: 11.5px; color: var(--text-3); margin-bottom: 4px; }
.af__edit label { font-size: 12px; font-weight: 700; color: var(--text-2); margin-top: 6px; }
.af__edit textarea { resize: vertical; }
.af__editquote { background: var(--paper); border-left: 3px solid var(--cinnabar); border-radius: 8px; padding: 10px 12px; margin-top: 10px; }
.af__editquote b { font-size: 11.5px; color: var(--text-3); }
.af__editquote p { font-size: 13px; margin-top: 4px; line-height: 1.7; }
.af__editbtns { display: flex; gap: 8px; justify-content: flex-end; margin-top: 14px; }
</style>