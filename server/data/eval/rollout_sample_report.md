# RAG 灰度监控汇总

- 生成时间：2026-12-23T16:03:41.993283+00:00
- 事件总数：10
- 输入：data\eval\rollout_sample_events.jsonl
- 事件类型分布：rag_call=3, rag_fast_path=3, llm_attempt_failed=1, llm_call=1, rag_reask=1, rag_shadow_diff=1

## Route 分布

| route | 次数 |
|---|---|
| rag | 2 |
| rag_fallback | 1 |
| react | - |

> react 未直接打点（route 分布仅统计命中快路径判定的日志）；对照组可用灰度桶未命中的会话量或 ReAct 入口日志补充

## route=rag 指标（来自 rag_call）

| 指标 | 值 |
|---|---|
| calls | 3 |
| answer_source 分布 | deterministic_rag=1, fallback=1, rag=1 |
| deterministic_share | 0.3333 |
| fallback 率 | 0.3333 |
| guard_issues | LLM 调用失败=1, out_of_scope_entity=1 |
| intent 分布 | 可回答=2, 信息不足=1 |
| confidence | n=3 p50=0.85 p95=0.9 mean=0.583 max=0.9 |
| pipeline_ms | n=3 p50=85 p95=90 mean=71.67 max=90 |
| llm_ms | n=3 p50=4200 p95=10000.0 mean=4733 max=10000.0 |
| LLM 失败 | 1 （0.3333） |
| timeout | 1 （0.3333） |
| timeout→deterministic | 1 （占 timeout 1） |
| 按语言 | en=1, zh-CN=2 |

## route=rag_fallback

- calls: 1；reason 分布：fallback=1

## 用户重问（rag_reask）

| 指标 | 值 |
|---|---|
| 次数 | 1 |
| reask 率（/rag_call） | 0.3333 |
| 命中原因 | similar_query=1 |
| 按上次 answer_source | rag=1 |

## 影子对比（rag_shadow_diff）

| 指标 | 值 |
|---|---|
| samples | 1 |
| route | shadow=1 |
| answer_source | rag=1 |
| fallback 率 | 0 |
| citation_hit 率 | 1 |
| guard_issues | - |
| intent 分布 | 可回答=1 |
| confidence | n=1 p50=0.9 p95=0.9 |
| pipeline_ms | n=1 p50=88 p95=88 |
| llm_ms | n=1 p50=4100 p95=4100 |
| conclusion_match 均值 | 0.6 |
| number_conflict 均值 | 1 |

## LLM attempt（llm_attempt_failed）

- failed=1，其中 timeout=1，retry_count_sum=0
