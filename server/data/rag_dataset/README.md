# RAG 数据集

> **生成时间**：见 `stats.json` 的 `generated_at`
> **数据来源**：本地 PostgreSQL `postgresql://postgres@127.0.0.1:54735/zhiyou`
> （表 `fact_records` / `pois` / `fact_sources` / `eval_cases`）
> **生成脚本**：`server/scripts/export_rag_dataset.py`（可重跑）
> **完整交付说明**：`docs/RAG数据集交付说明_切分与索引_2026-12-20.md`（含切分与建索引指引）
> **任务依据**：`docs/RAG数据采集提示词_2026-12-18.md`

## 文件清单

| 文件 | 内容 | 当前状态 |
|---|---|---|
| `README.md` | 本说明 | — |
| `facts.jsonl` | **事实语料（RAG 主数据）** | **3209 行** = 831 条事实 × 多语 |
| `pois.jsonl` | 景点与餐饮语料（仅 `status='active'`） | 595 条，译名 595/595/595 |
| `eval_cases.jsonl` | 评测集（四类） | 147 条（v2=39 / v3-real=49 / v1-itin=40 / v1-golden=19） |
| `taboo_facts.csv` | 禁忌事实（供导入） | 19 条，全部带真实出处 |
| `poi_names_i18n.csv` | 多语名采集表 | 494 行 |
| `stats.json` | 统计快照 | 见文件 |

## 语种分布（facts.jsonl）

| locale | 行数 |
|---|---|
| zh-CN | 831 |
| vi-VN | 824 |
| en | 821 |
| th-TH | 733 |

## 重新生成

```powershell
$root = "C:\Users\Nanxi_New\Documents\Qoder\2026-11-25\c900c43c\SmartTravel-ASEAN\server"
$env:PYTHONPATH = $root
$env:PYTHONIOENCODING = "utf-8"
& "$root\.venv\Scripts\python.exe" "$root\scripts\export_rag_dataset.py"
```

`export_rag_dataset.py` 覆盖 `facts.jsonl` / `pois.jsonl` / `eval_cases.jsonl` / `stats.json`。

## 本轮补齐（2026-12-20）

| 项 | 做法 | 结果 |
|---|---|---|
| **事实覆盖率** | `gen_hours_facts.py` 从 `pois.open_windows` 生成 hours 事实（出处：标注包 / 高德） | 35% → **100%**（439 → 831 条事实） |
| **口语变体** | `gen_search_tokens.py` 写入 `search_tokens`（确定性规则，非 LLM） | **804 条** |
| **反馈闭环** | 后端新增 `POST /feedback`（fact_id 可空）+ 前端改用 | `fact_feedback` 0 行 → 可写入 |

## 评测基线

| 评测集 | 结果 |
|---|---|
| 模板集（v2，39 条） | **97%** |
| 真实口语（v3-real，49 条） | **67%**（zh 74 / en 83 / vi 67 / th 33） |

**模板集 97% 是虚高的**（查询与索引锚点字面重合），真实可用度看 67%。

## 已知缺口

| 缺口 | 数量 | 说明 |
|---|---|---|
| `closed_days` unknown | 326/595 | 需人工查证 |
| th 译文缺 | 98/831 | 机翻失败 |
| en/vi 译文缺 | 10 / 7 | 极少数 |
| 真实口语泰语 | 33% | 需换模型或查询改写 |

## 关键纪律

- **`source_quote` 不可为空**——全部 3209 行都满足；
- **不替换现有检索链路**——向量只做跨语言召回，可信度判定归 `rank_facts()`；
- **不要用 `rank_facts()` 直接精排向量结果**——会砍掉向量召回的第 1 名（见交付说明 §8）；
- **`ivfflat.probes` 必须设 ≥10**——默认 1 会严重漏召回。
