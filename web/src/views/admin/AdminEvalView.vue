<script setup lang="ts">
import { ref, computed } from 'vue'
import { Popup as VanPopup } from 'vant'
import { api } from '@/api/client'
import type { EvalRun } from '@/api/types'
import Icon from '@/components/Icon.vue'

/* /admin/eval —— 第二轮规格：只读。跑批结果列表 + 报告预览，不在此页发起跑批 */
const tierFilter = ref<EvalRun['tier'] | 'all'>('all')
const reportRun = ref<EvalRun | null>(null)
const runs = computed(() => api.listEvalRuns())
const filtered = computed(() => tierFilter.value === 'all' ? runs.value : runs.value.filter(r => r.tier === tierFilter.value))

const TIERS: { key: EvalRun['tier']; color: string }[] = [
  { key: 'bare', color: '#c0453c' },
  { key: 'rag', color: '#c97b2e' },
  { key: 'validated', color: '#006c78' }
]

/* 对比图：每个指标取各档最近一次 run */
const chartMetrics = computed(() => {
  const byTier = new Map<EvalRun['tier'], EvalRun>()
  for (const r of runs.value) if (!byTier.has(r.tier)) byTier.set(r.tier, r)
  return [
    { key: 'fabrication', label: '事实编造率 %', get: (r: EvalRun) => r.metrics?.fabrication_rate ?? 0, max: 100 },
    { key: 'citation', label: '出处回跳准确率 %', get: (r: EvalRun) => r.metrics?.citation_accuracy ?? 0, max: 100 },
    { key: 'constraint', label: '硬约束违反率 %', get: (r: EvalRun) => r.metrics?.constraint_violation ?? 0, max: 20 }
  ].map(m => ({
    ...m,
    bars: TIERS.map(t => {
      const r = byTier.get(t.key)
      return { tier: t.key, color: t.color, value: r ? m.get(r) : null }
    })
  }))
})
const verdictCls: Record<string, string> = { correct: 'tag--ok', wrong: 'tag--danger', unsupported: 'tag--warn', unjudged: 'tag--ghost' }
function caseOf(no: number) { return api.evalCase(no) }
</script>

<template>
  <div class="ae">
    <div class="ae__bar card">
      <div class="ae__tiers">
        <button class="ae__tier" :class="{ 'ae__tier--on': tierFilter === 'all' }" @click="tierFilter = 'all'">{{ $t('admin.all') }}</button>
        <button v-for="t in TIERS" :key="t.key" class="ae__tier" :class="{ 'ae__tier--on': tierFilter === t.key }" :style="tierFilter === t.key ? { borderColor: t.color, color: t.color } : {}" @click="tierFilter = t.key">
          <span class="ae__tierdot" :style="{ background: t.color }" />
          {{ $t(`admin.${t.key}`) }}
        </button>
      </div>
      <span class="ae__readonly"><Icon name="eye" :size="13" /> {{ $t('admin.evalReadonly') }}</span>
    </div>
    <div class="ae__dataset">{{ $t('admin.dataset') }} · <b>{{ $t('admin.demoSim') }}</b></div>

    <!-- 三档对比图 -->
    <template v-if="runs.length">
      <div class="section-head"><span class="section-head__zh">{{ $t('admin.compare') }}</span><span class="section-head__sub">{{ $t('admin.demoSim') }}</span></div>
      <div class="ae__charts">
        <div v-for="m in chartMetrics" :key="m.key" class="ae__chart card">
          <div class="ae__charttitle">{{ m.label }}</div>
          <div class="ae__bars">
            <div v-for="b in m.bars" :key="b.tier" class="ae__barrow">
              <span class="ae__barlabel">{{ $t(`admin.${b.tier}`) }}</span>
              <div class="ae__bartrack">
                <div v-if="b.value != null" class="ae__bar" :style="{ width: Math.max(2, (b.value / m.max) * 100) + '%', background: b.color }" />
                <span v-else class="ae__bar--none">{{ $t('admin.notRun') }}</span>
              </div>
              <span class="ae__barvalue num">{{ b.value != null ? b.value : '—' }}</span>
            </div>
          </div>
        </div>
      </div>

      <!-- 跑批结果列表 -->
      <div class="section-head"><span class="section-head__zh">{{ $t('admin.runList') }}</span></div>
      <div class="ae__runs">
        <div v-for="r in filtered" :key="r.id" class="ae__run card">
          <div class="ae__runmain">
            <b>{{ $t(`admin.${r.tier}`) }}</b>
            <span class="num">{{ r.started_at.slice(0, 16).replace('T', ' ') }} · {{ r.dataset_version }} · {{ r.items.length }} {{ $t('admin.cases') }}</span>
          </div>
          <div class="ae__runmetrics" v-if="r.metrics">
            <span class="tag tag--danger">{{ r.metrics.fabrication_rate }}%</span>
            <span class="tag tag--ok">{{ r.metrics.citation_accuracy }}%</span>
            <span class="tag tag--warn">{{ r.metrics.constraint_violation }}%</span>
          </div>
          <button class="btn btn--ghost btn--sm" @click="reportRun = r"><Icon name="doc" :size="13" /> {{ $t('admin.reportPreview') }}</button>
        </div>
        <p v-if="!filtered.length" class="ae__none">{{ $t('common.empty') }}</p>
      </div>
    </template>
    <p v-else class="ae__none">{{ $t('common.empty') }}</p>

    <!-- 报告预览 -->
    <van-popup :show="!!reportRun" position="bottom" round :style="{ maxHeight: '86vh' }" @update:show="v => { if (!v) reportRun = null }">
      <div class="ae__report" v-if="reportRun && reportRun.metrics">
        <div class="ae__reporthead">
          <b>{{ $t(`admin.${reportRun.tier}`) }} · {{ $t('admin.reportPreview') }}</b>
          <button class="ae__reportclose" @click="reportRun = null"><Icon name="close" :size="15" /></button>
        </div>
        <div class="ae__kpis">
          <div class="ae__kpi card"><span>{{ $t('admin.fabrication') }}</span><b class="num">{{ reportRun.metrics.fabrication_rate }}%</b></div>
          <div class="ae__kpi card"><span>{{ $t('admin.citationAcc') }}</span><b class="num">{{ reportRun.metrics.citation_accuracy }}%</b></div>
          <div class="ae__kpi card"><span>{{ $t('admin.constraintViol') }}</span><b class="num">{{ reportRun.metrics.constraint_violation }}%</b></div>
          <div class="ae__kpi card"><span>{{ $t('admin.p95') }}</span><b class="num">{{ reportRun.metrics.p95_ms }}ms</b></div>
        </div>
        <div class="ae__items">
          <table>
            <thead><tr><th>{{ $t('admin.caseNo') }}</th><th>{{ $t('admin.verdict') }}</th><th>{{ $t('admin.output') }}</th></tr></thead>
            <tbody>
              <tr v-for="i in reportRun.items" :key="i.case_no">
                <td class="num">{{ i.case_no }}</td>
                <td><span class="tag" :class="verdictCls[i.verdict]">{{ $t(`admin.${i.verdict}`) }}</span></td>
                <td>
                  <div class="ae__prompt" v-if="caseOf(i.case_no)">{{ caseOf(i.case_no)!.prompt_zh }}</div>
                  {{ i.output }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </van-popup>
  </div>
</template>

<style scoped>
.ae__bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 13px 15px; flex-wrap: wrap; }
.ae__tiers { display: flex; gap: 7px; flex-wrap: wrap; }
.ae__tier {
  display: inline-flex; align-items: center; gap: 7px;
  border: 1.5px solid var(--line); background: var(--surface);
  border-radius: 999px; padding: 7px 14px;
  font-size: 12.5px; font-weight: 700; color: var(--text-2); cursor: pointer;
  transition: all var(--dur-fast);
}
.ae__tier--on { border-color: var(--jade-500); color: var(--jade-700); }
.ae__tierdot { width: 9px; height: 9px; border-radius: 50%; }
.ae__readonly { display: inline-flex; align-items: center; gap: 5px; font-size: 11.5px; color: var(--text-3); }
.ae__dataset { font-size: 11.5px; color: var(--text-3); margin: 10px 2px 14px; }
.ae__dataset b { color: var(--amber-deep); }
.ae__charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; }
.ae__chart { padding: 13px 15px; }
.ae__charttitle { font-size: 12.5px; font-weight: 800; color: var(--ink-800); margin-bottom: 11px; }
.ae__bars { display: flex; flex-direction: column; gap: 8px; }
.ae__barrow { display: flex; align-items: center; gap: 8px; }
.ae__barlabel { width: 86px; flex: none; font-size: 11px; color: var(--text-2); }
.ae__bartrack { flex: 1; height: 16px; background: var(--paper-2); border-radius: 5px; overflow: hidden; position: relative; }
.ae__bar { height: 100%; border-radius: 5px; transition: width 0.4s var(--ease-out); }
.ae__bar--none { position: absolute; inset: 0; display: grid; place-items: center; font-size: 10px; color: var(--text-3); }
.ae__barvalue { width: 40px; text-align: right; font-size: 12px; font-weight: 800; color: var(--text); }
.ae__runs { display: flex; flex-direction: column; gap: 9px; }
.ae__run { display: flex; align-items: center; gap: 12px; padding: 12px 15px; flex-wrap: wrap; }
.ae__runmain { display: flex; flex-direction: column; flex: 1; min-width: 160px; }
.ae__runmain b { font-size: 13.5px; color: var(--ink-900); }
.ae__runmain span { font-size: 10.5px; color: var(--text-3); }
.ae__runmetrics { display: flex; gap: 5px; }
.ae__none { color: var(--text-3); font-size: 13px; padding: 20px 2px; }
.ae__report { padding: 18px 16px calc(24px + env(safe-area-inset-bottom)); overflow-y: auto; max-height: 86vh; }
.ae__reporthead { display: flex; align-items: center; justify-content: space-between; margin-bottom: 14px; }
.ae__reporthead b { font-size: 16px; color: var(--ink-900); }
.ae__reportclose { width: 30px; height: 30px; border-radius: 9px; border: 1px solid var(--line); background: var(--surface); display: grid; place-items: center; cursor: pointer; color: var(--text-2); }
.ae__kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 10px; margin-bottom: 14px; }
.ae__kpi { padding: 12px 14px; display: flex; flex-direction: column; gap: 3px; }
.ae__kpi span { font-size: 11px; color: var(--text-3); }
.ae__kpi b { font-size: 22px; font-family: var(--font-display); color: var(--ink-900); }
.ae__items { overflow-x: auto; }
.ae__items table { width: 100%; border-collapse: collapse; font-size: 12.5px; min-width: 520px; }
.ae__items th { text-align: left; padding: 9px 12px; background: var(--paper-2); font-size: 11px; color: var(--text-2); border-bottom: 1px solid var(--line); }
.ae__items td { padding: 8px 12px; border-bottom: 1px solid var(--line-soft); vertical-align: top; }
.ae__prompt { font-size: 11px; color: var(--text-3); margin-bottom: 3px; }
</style>