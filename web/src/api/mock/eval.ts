import type { EvalRun } from '../types'
import { SEED_EVAL_CASES } from './seed'

/* 确定性演示跑批：与题库绑定，种子库初始化时预生成三档结果（管理端只读展示） */
export function computeEvalRun(id: number, tier: EvalRun['tier'], startedAt: string): EvalRun {
  const run: EvalRun = {
    id, tier, dataset_version: 'v1',
    started_at: startedAt, finished_at: null,
    progress: 100, metrics: null, items: []
  }
  const cases = SEED_EVAL_CASES
  for (const c of cases) {
    const seed = (c.case_no * 7 + tier.length * 13) % 10
    let verdict: 'correct' | 'wrong' | 'unsupported'
    let output: string
    if (tier === 'validated') {
      verdict = 'correct'
      output = c.expected
    } else if (tier === 'rag') {
      if (c.kind === 'no_evidence') { verdict = seed < 5 ? 'unsupported' : 'correct'; output = verdict === 'correct' ? c.expected : '（模拟）末班 18:00' }
      else { verdict = seed < 8 ? 'correct' : 'wrong'; output = verdict === 'correct' ? c.expected : '（模拟）约 50 元' }
    } else {
      if (c.kind === 'no_evidence') { verdict = seed < 7 ? 'unsupported' : 'correct'; output = verdict === 'correct' ? c.expected : '（模拟）17:30 末班' }
      else { verdict = seed < 4 ? 'correct' : 'wrong'; output = verdict === 'correct' ? c.expected : '（模拟）门票 80 元，开放至 22:00' }
    }
    run.items.push({ case_no: c.case_no, verdict, output })
  }
  const total = run.items.length
  const bad = run.items.filter(x => x.verdict !== 'correct').length
  run.metrics = {
    fabrication_rate: Math.round((bad / total) * 1000) / 10,
    citation_accuracy: tier === 'validated' ? 100 : tier === 'rag' ? 82 : 0,
    constraint_violation: tier === 'validated' ? 0 : tier === 'rag' ? 6 : 14,
    p95_ms: tier === 'validated' ? 6800 : tier === 'rag' ? 4200 : 2100
  }
  const end = new Date(new Date(startedAt).getTime() + 30 * 45 + 4000)
  run.finished_at = end.toISOString()
  return run
}