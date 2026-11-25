<script setup lang="ts">
import { ref, computed } from 'vue'
import { api } from '@/api/client'
import type { EvalRun } from '@/api/types'
import Icon from '@/components/Icon.vue'

const tier = ref<EvalRun['tier']>('validated')
const running = ref(false)
const progress = ref(0)
const version = ref(0)
const runs = computed(() => { void version.value; return api.listEvalRuns() })
const latest = computed(() => runs.value[0] ?? null)

const TIERS: { key: EvalRun['tier']; color: string }[] = [
  { key: 'bare', color: '#c8371f' },
  { key: 'rag', color: '#d98e1f' },
  { key: 'validated', color: '#1e6f5c' }
]

async function run() {
  if (running.value) return
  running.value = true
  progress.value = 0
  await api.runEval(tier.value, p => { progress.value = p })
  version.value++
  running.value = false
}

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
</script>

<template>
  <div class="ae">
    <div class="ae__runbar card">
      <div class="ae__tiers">
        <button v-for="t in TIERS" :key="t.key" class="ae__tier" :class="{ 'ae__tier--on': tier === t.key }" :style="tier === t.key ? { borderColor: t.color, color: t.color } : {}" @click="tier = t.key">
          <span class="ae__tierdot" :style="{ background: t.color }" />
          {{ $t(`admin.${t.key}`) }}
        </button>
      </div>
      <button class="btn btn--primary" :disabled="running" @click="run">
        <Icon name="spark" :size="15" /> {{ running ? $t('admin.running') : $t('admin.run') }}
      </button>
    </div>
    <div class="ae__dataset">{{ $t('admin.dataset') }} · <b>{{ $t('admin.demoSim') }}</b></div>

    <div v-if="running" class="ae__progress card">
      <div class="ae__progressriver"><div class="ae__progressflow" :style="{ width: progress + '%' }" /></div>
      <span class="num">{{ progress }}%</span>
    </div>

    <!-- 三档对比图 -->
    <template v-if="runs.length">
      <div class="section-head"><span class="section-head__zh">三档对比</span><span class="section-head__sub">{{ $t('admin.demoSim') }}</span></div>
      <div class="ae__charts">
        <div v-for="m in chartMetrics" :key="m.key" class="ae__chart card">
          <div class="ae__charttitle">{{ m.label }}</div>
          <div class="ae__bars">
            <div v-for="b in m.bars" :key="b.tier" class="ae__barrow">
              <span class="ae__barlabel">{{ $t(`admin.${b.tier}`) }}</span>
              <div class="ae__bartrack">
                <div v-if="b.value != null" class="ae__bar" :style="{ width: Math.max(2, (b.value / m.max) * 100) + '%', background: b.color }" />
                <span v-else class="ae__bar--none">未跑</span>
              </div>
              <span class="ae__barvalue num">{{ b.value != null ? b.value : '—' }}</span>
            </div>
          </div>
        </div>
      </div>

      <!-- 最近一次明细 -->
      <template v-if="latest && latest.metrics">
        <div class="section-head"><span class="section-head__zh">{{ $t(`admin.${latest.tier}`) }} · 明细</span></div>
        <div class="ae__kpis">
          <div class="ae__kpi card"><span>{{ $t('admin.fabrication') }}</span><b class="num">{{ latest.metrics.fabrication_rate }}%</b></div>
          <div class="ae__kpi card"><span>{{ $t('admin.citationAcc') }}</span><b class="num">{{ latest.metrics.citation_accuracy }}%</b></div>
          <div class="ae__kpi card"><span>{{ $t('admin.constraintViol') }}</span><b class="num">{{ latest.metrics.constraint_violation }}%</b></div>
          <div class="ae__kpi card"><span>{{ $t('admin.p95') }}</span><b class="num">{{ latest.metrics.p95_ms }}ms</b></div>
        </div>
        <div class="ae__items card">
          <table>
            <thead><tr><th>{{ $t('admin.caseNo') }}</th><th>{{ $t('admin.verdict') }}</th><th>{{ $t('admin.output') }}</th></tr></thead>
            <tbody>
              <tr v-for="i in latest.items" :key="i.case_no">
                <td class="num">{{ i.case_no }}</td>
                <td><span class="tag" :class="verdictCls[i.verdict]">{{ $t(`admin.${i.verdict}`) }}</span></td>
                <td>{{ i.output }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </template>
    <p v-else class="ae__none">选择档位并点击「运行」，跑批结果将出现在这里。</p>
  </div>
</template>

<style scoped>
.ae__runbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 13px 15px; flex-wrap: wrap; }
.ae__tiers { display: flex; gap: 7px; flex-wrap: wrap; }
.ae__tier {
  display: inline-flex; align-items: center; gap: 7px;
  border: 1.5px solid var(--line); background: var(--surface);
  border-radius: 999px; padding: 7px 14px;
  font-size: 12.5px; font-weight: 700; color: var(--text-2); cursor: pointer;
  transition: all var(--dur-fast);
}
.ae__tierdot { width: 9px; height: 9px; border-radius: 50%; }
.ae__dataset { font-size: 11.5px; color: var(--text-3); margin: 10px 2px 14px; }
.ae__dataset b { color: var(--amber-deep); }
.ae__progress { display: flex; align-items: center; gap: 12px; padding: 12px 15px; margin-bottom: 14px; }
.ae__progressriver { flex: 1; height: 7px; background: var(--paper-2); border-radius: 5px; overflow: hidden; }
.ae__progressflow { height: 100%; background: repeating-linear-gradient(90deg, var(--jade-500) 0 14px, var(--jade-300) 14px 28px); background-size: 28px 100%; animation: river-flow 0.8s linear infinite; transition: width 0.2s; }
.ae__charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; }
.ae__chart { padding: 13px 15px; }
.ae__charttitle { font-size: 12.5px; font-weight: 800; color: var(--ink-800); margin-bottom: 11px; }
.ae__bars { display: flex; flex-direction: column; gap: 8px; }
.ae__barrow { display: flex; align-items: center; gap: 8px; }
.ae__barlabel { width: 86px; flex: none; font-size: 11px; color: var(--text-2); }
.ae__bartrack { flex: 1; height: 16px; background: var(--paper-2); border-radius: 5px; overflow: hidden; position: relative; }
.ae__bar { height: 100%; border-radius: 5px; transition: width 0.6s var(--ease-out); }
.ae__bar--none { position: absolute; inset: 0; display: grid; place-items: center; font-size: 10px; color: var(--text-3); }
.ae__barvalue { width: 40px; text-align: right; font-size: 12px; font-weight: 800; color: var(--text); }
.ae__kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px; margin-bottom: 14px; }
.ae__kpi { padding: 12px 14px; display: flex; flex-direction: column; gap: 3px; }
.ae__kpi span { font-size: 11px; color: var(--text-3); }
.ae__kpi b { font-size: 22px; font-family: var(--font-display); color: var(--ink-900); }
.ae__items { overflow-x: auto; padding: 0; }
.ae__items table { width: 100%; border-collapse: collapse; font-size: 12.5px; min-width: 520px; }
.ae__items th { text-align: left; padding: 9px 12px; background: var(--paper-2); font-size: 11px; color: var(--text-2); border-bottom: 1px solid var(--line); }
.ae__items td { padding: 8px 12px; border-bottom: 1px solid var(--line-soft); }
.ae__none { color: var(--text-3); font-size: 13px; padding: 20px 2px; }
</style>