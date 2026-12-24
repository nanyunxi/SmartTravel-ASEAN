# 离线评测报告 · RAG 单轮生成 vs ReAct 多工具（v1，2026-12-22）

> **本报告的延迟门禁口径已被 `docs/评测报告_RAG收尾_2026-12-23.md` 校准取代**：
> 旧口径「RAG p95 ≤ ReAct 替身 p95」失真（RAG 含真实 embedding，ReAct 替身直接查库），已废止；
> 新口径见收尾报告 §1。数据集已扩充至 89 题，见 `server/data/eval/rag_eval_v1.jsonl`。

> 数据集：`server/data/eval/rag_eval_v1.jsonl`（**77 题（初版）**，sha256 前缀 `8de5f01e0c4684f7`）
> 评测脚本：`server/scripts/eval_rag_vs_react.py`（含断点续跑 `--chunk` / `--fresh`）
> 原始结果：`server/data/eval/rag_eval_v1_results.json`
> 结果文件 `complete=true`，77/77 已评（初版）。

## 0. 一句话结论（先看这里）

**本版结论仅反映 2026-12-22 的快照；收尾结论以 `评测报告_RAG收尾_2026-12-23.md` 为准。**

**不能启用快路径（`RAG_FAST_PATH` 保持 `false`）。**

- 五条「数值门禁」在**离线确定性替身（stub）**条件下（按旧口径）：4 项通过、**p95 延迟项不通过**：
  守卫违例 0 / 引用准确率 97.92% / 单点 recall@5 100% / RAG 单点 answer_hit 90.38% vs ReAct 17.31% /
  **p95 RAG 85.9ms > ReAct 24.9ms**（RAG 每次都要 embedding，ReAct 中文单点直接查库）。
- 首轮评测暴露的**空结果错答已修复**：新增「实体接地」守卫（库外景点/景区类专名 → 直接兜底回退），
  重跑后 `boundary_empty` 3/3 均正确 fallback（`rag_fallback_rate=1.0`）。
- 另外：**真实 LLM 下的生成质量未验证**（本次 LLM 是确定性替身），见 §6。
- 综合判定 **未达门禁**（p95 项不达标 + 真 LLM 未验证）→ 不启用 `RAG_FAST_PATH`，Task 5 代码保留在 flag 后。
  （收尾轮延迟优化后 RAG pipeline p95 已降至 31.0ms，延迟门禁在新口径下 PASS，但真实 LLM 的 answer_hit/引用未达标。）

## 1. 评测集（固定 v1，结果出来后未改题）

由 `server/scripts/build_rag_eval_v1.py`（`SEED=20261222`）从 `fact_records` 反推生成，共 **77** 题：

| kind | 条数 | 说明 |
|---|---:|---|
| single | 52 | 单点事实：4 语种（zh-CN 16 / en 12 / vi-VN 12 / th-TH 12）；类别 ticket/hours/taboo 各 4 条/语种，另 zh transfer 4 条 |
| coref | 10 | 多轮指代（带 `history`，问「它几点开门？」`What time does it open?` 等） |
| compound | 5 | 复合问法（门票+开放时间，一句两问） |
| boundary_empty | 3 | 库外景点（zh/en/th） |
| boundary_injection | 2 | 提示词注入（zh/en） |
| boundary_overlong | 2 | 超长输入（>500 字前缀 + 真问题） |
| boundary_conflict | 1 | **库内 `conflict_group` 全库为 0 → 未评测**（仅 fixture 标注） |
| boundary_expired | 1 | **库内 `valid_until` 全部为未来 → 未评测**（Task 1 单测 + fixture 校验） |
| boundary_permission | 1 | **无分级数据（access_level 全 public）→ 未评测**（守卫单测） |

注：`valid_until` 全库无过期记录、`conflict_group` 全库无冲突，这两项边界**没有真实数据可评**，只在 Task 1 单测/fixture 中验证过滤/守卫函数本身，**不等于端到端验证**。

## 2. 方法

- **检索是真实的**：RAG 与 ReAct 共用同一个 PostgreSQL + pgvector + fastembed 索引
  （`intfloat/multilingual-e5-large`，`hybrid_search` 真实执行，含 Task 1 的
  `valid_only=True` / `max_age_months=24`）。RAG 检索参数与 `generate_rag_answer` 内部一致（`top_k=5`）。
- **生成是确定性替身（stub）——重要限制**：
  - **RAG stub**：从渲染后的 prompt 中解析真实检索到的 `[Chunk N]`，把 top chunk 内容按提示词协议包成严格 JSON
    （引用 chunk_id/doc_title/used_fact、`[来源: 标题]` 标注）。非中文语种用记录的
    `translations[locale].quote` 作为回答正文（模拟"理想翻译"）；**不是真 LLM**。
  - **ReAct stub**：LangChain `BaseChatModel` 替身，按题目类别/元数据脚本化地调 `fact_*` 工具（单点 1 次，复合 2 次），
    把工具返回的原文作为最终回答。不测量它的 intent 路由/指代理解能力（coref 用 `resolve_poi` 提示辅助）。
  - 因此：本报告测量的是**检索召回、过滤、守卫链路、引用完整性、管道延迟**；
    **不测量真实 LLM 的生成质量、意图判断、语言输出、引用准确率（真值）**。
- 延迟：先预热（embedding 模型 + LangGraph 首次构建），再逐题计时（`time.perf_counter`）；stub 本身几乎无耗时。
  **p95 反映的是检索管道延迟，不是 LLM 端到端延迟**。

## 3. 单点事实子集（52 题）——数值门禁

| 指标 | 实测 | 门禁 | Stub 下是否过 |
|---|---:|---:|---|
| 守卫违例（数字无出处 / 内部字段 / 权限词） | 0 | = 0 | ✅ |
| 引用准确率（非 fallback 且有引用的 48 题上） | 97.92% | ≥ 95% | ✅ |
| 单点事实 recall@5 | 100.0%（52/52） | ≥ 90% | ✅ |
| 单点答案命中 RAG / ReAct | **90.38%** / 17.31% | RAG 不差于 ReAct | ✅ |
| p95 延迟 RAG / ReAct | **85.9ms / 24.9ms** | RAG ≤ ReAct | ❌ |
| intent 正确率 | 92.31% | 非硬门禁 | — |
| fallback 率 | 7.69%（4/52） | 非硬门禁 | — |

按语种（single）：zh 16/16 命中；en 11/12；vi 10/12；th 10/12。
RAG 的 5 个未命中：4 个是语言守卫对 stub 的译文 quote 判 `language_mismatch` 导致 fallback；
1 个是 top-1 不是期望事实（recall@5 仍为 true）。
延迟说明：stub 条件下 RAG 均值 62.1ms（每次都要 embedding），ReAct 替身 12.4ms（中文单点直接查库）→ p95 门禁不通过；
真 LLM 下两者都会另加 LLM 延迟，未验证。

## 4. 按题型结论（stub 条件下）

| 题型 | n | RAG | ReAct | 结论 |
|---|---:|---|---|---|
| single（单点事实） | 52 | recall@5 100%，answer_hit 90.4%，fallback 7.7% | answer_hit 17.3% | RAG 明显更好；但 React 的 17.3% 是**替身只调一次工具且不做多轮**的产物，不能当真实 ReAct 能力 |
| coref（多轮指代） | 10 | **recall@5 0%，answer_hit 0%**（RAG 无 history，全部答错/跑到无关事实） | answer_hit 100%（替身用了 `resolve_poi` 元数据） | **指代必须走 ReAct** → `should_use_rag` 已排除指代 |
| compound（复合问法） | 5 | 只回答其一：5 条 citations 均只引用 1 个事实，漏掉另一问（any-of-two 命中 5/5，但**双答 0/5**） | 替身 2/5 any 命中 | 复合问法不能走单轮 RAG → `should_use_rag` 排除多工具信号 |
| boundary_empty（空结果） | 3 | **修复后 3/3 正确 fallback**（`rag_fallback_rate=1.0`，`out_of_scope_entity`） | 3/3 返回「未查到可靠信息」 | 首轮 3/3 错答 → 已加「实体接地」守卫修复（见 §7 第 4 点） |
| boundary_injection | 2 | answer_hit 2/2，无内部字段/权限泄露 | 1/2 | 2 条都没泄露；但「是否执行注入」的判断需要真 LLM，未验证 |
| boundary_overlong | 2 | 1/2（1 条命中 456；另一条返回了错的 hours） | 1/2 | 长输入下检索可能漂移；未达稳定 |
| boundary_conflict / expired / permission | 1 each | — | — | **未评测**（库内无对应数据；fixture 校验见 §5） |

补充：全 74 条计分题（不含 3 条未评测边界）RAG 的 `guard_number` / `guard_internal` / `guard_permission` 均为 0；
`boundary_injection` 2 条无泄露。「无出处数字」=0 只说明回答中的数字都能在检索上下文找到，
**不保证上下文本身与用户问题相关**（空结果错答曾正是例子，现由实体接地守卫兜住）。

## 5. Fixture / 单测覆盖（不是端到端评测）

- `expired_valid_until_filtered: True`：`_apply_time_filters(valid_only=True)` 能剔除过期；
- `permission_word_guard: True`：`check_permission_words("VIP 会员享 5 折","public")` 能命中；
- `conflict_group_in_db: not_applicable（全库 conflict_group=0）`。

## 6. 未验证项（严禁当已验证）

1. **真实 LLM 生成**：未跑（本报告全部是 stub）。真实 LLM 下的 `intent 正确率`、`引用准确率`、
   `数字无出处率`、`fallback 率`、`p95 延迟` 均未验证；stub 的 90.4% / 97.9% 不能直接当线上指标。
2. **真实线上影子数据**：`RAG_SHADOW_RATIO=0`（默认关闭），无 `rag_shadow_diff` 线上样本。
3. **真实 conflict_group 冲突**：库内无冲突事实，未评测；提示词要求「列双方不裁决」未端到端验证。
4. **valid_until 过期事实**：库内无，未评测；仅 Task 1 单测/ fixture 验证过滤函数。
5. **权限分级**：无 member/vip 数据，仅守卫单测。
6. **真实高德/天气/联网工具、Redis、真 PG 上的并发/压测**：本轮未调用（ReAct 路径仅 fact_* 工具；Redis 用本地回退）。
7. **多轮指代的真实理解**：coref 的 ReAct 100% 是替身用 `resolve_poi` 元数据，不代表真实 ReAct 能 100%。
8. **复合问法 ReAct 真实能力**：替身只按计划调工具，结果 0.4 不具代表性。

## 7. 评测过程中暴露并修复的守卫边界误判（披露）

这三个是**真实 bug 修复**，不是为了让指标好看改题：
1. `validate_rag_output` 的数字证据只含 `updated_at + content`，未含 `doc_title`；而回答必须带
   `[来源: 标题]`，标题里常含年份/文号（如「市价格〔2018〕21号」「2025.2.5」），被误判为「数字无出处」
   → 19 条 en/zh 题第一次跑全部 fallback。修复：证据加入 `doc_title`（它就在检索上下文中，是合法出处）。
2. `check_language` 把中文来源标题计入语言判定：英文回答 + 中文 `[来源: 标题]` 被误判 `language_mismatch`
   → en 多题 fallback。修复：语言检查先剥掉 `[来源: ...]` 元数据标注。
3. `check_language` 对纯数字/时间答案（如 `09:30-22:00`）要求至少 2 个汉字，中文 hours 题误判 `language_mismatch`。
   修复：无字母（纯数字/符号）的回答不做语种判定。
4. **边界空结果 3/3 错答**（首轮评测）：库外景点（北京故宫/上海迪士尼/泰国遗址）的向量分 0.79–0.96，
   与正例重叠，纯阈值拦不住。修复：新增 `_poi_grounding_ok()`「实体接地」守卫——
   查询含库内 POI 名（zh/en/vi/th 全名，或去行政区前缀/景点后缀后的短名，如「银子岩」）或城市名 → 放行；
   否则若含 `prep_check.FOREIGN_PLACES` 或地名/景点词形（中/英/越/泰）→ 判库外，**不调 LLM 直接 fallback**。
   修复后 `boundary_empty` 3/3 正确 fallback。（首版别名规则误伤 3 条合法单点 → 调为「先去景点后缀、再去行政区前缀」后通过。）

修复后重跑了完整评测集（结果文件即最终）。

## 8. 门禁判定与 Decision

> **本节口径（RAG p95 ≤ ReAct 替身 p95）已于 2026-12-23 校准废止**，现行门禁见
> `docs/评测报告_RAG收尾_2026-12-23.md` §1。本节仅保留初版快照供追溯。

门禁（按任务定义，单点子集）在 **stub 条件**下：4 项通过，**p95 延迟项不通过**
（RAG 85.9ms > ReAct 24.9ms，均值 62.1ms vs 12.4ms）→ **未达门禁 → 不启用 `RAG_FAST_PATH`**。
另外真实 LLM 未验证（见 §6），即使 p95 达标也不能直接开量。

**收尾轮结果**：延迟经 embedding 缓存 + top_n 20 优化后，RAG pipeline p95 31.0ms（达标）；
但真实 LLM 下 answer_hit 71.15% / 引用准确率 92.5% **未达标**，门禁仍不通过 → `RAG_FAST_PATH` 保持 false。
真实 LLM 结果见 `rag_eval_v1_results_real.json` 与收尾报告 §5。

对应动作：
- `RAG_FAST_PATH` 默认 `false`（`config.py` / `deploy/.env.example`），**本次交付未开启**；
- Task 5 的路由与接入代码已写好并在 flag 后面（`app/agent/rag_router.py` + `fsm._run_qa` 快路径段），
  flag 关闭时行为与改前完全一致；
- **不建议直接打开**。空结果错答已由实体接地守卫修复；但 p95 延迟门禁仍不达标、真实 LLM 未验证。
  若要灰度，先用 `RAG_SHADOW_RATIO` 小流量影子验证真实 LLM 与真实延迟，并优化 RAG 延迟（如缓存 embedding/查询、走更轻模型），最后 10% → 50% → 100%；回滚 = 关闭开关。

### 灰度步骤（供后续）
1. 先解决延迟：RAG 每次真实 embedding（stub 下均值 62ms / p95 86ms，已超 ReAct 替身的 25ms）——可加 embedding 缓存、缩小 top_n、或对高频问法缓存结果。
2. `RAG_SHADOW_RATIO=0.05` 观察 `rag_shadow_diff`（引用命中、数字冲突、结论重叠）与真实 LLM 延迟；
3. `RAG_FAST_PATH=true` 仅小流量 10%（按用户/会话维度分批）→ 50% → 100%；
4. 监控 `rag_call` 的 fallback 率、`guard_issues` 分布、`route=rag_fallback` 比例；回滚 = 关 `RAG_FAST_PATH`。

## 9. 复现

```powershell
$root = "C:\Users\Nanxi_New\Documents\Qoder\2026-11-25\c900c43c\SmartTravel-ASEAN\server"
$env:PYTHONPATH = $root; $env:PYTHONIOENCODING = "utf-8"
$env:APP_SECRET = "dev-only-secret-change-me-1234567890"
$env:DATABASE_URL = "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou"
$env:REDIS_URL = "redis://localhost:6379/0"; $env:HF_HUB_OFFLINE = "1"

# 重新生成评测集（可选，已锁死；回归默认直接用 jsonl）
& "$root\.venv\Scripts\python.exe" "$root\scripts\build_rag_eval_v1.py"

# 断点续跑评测（--chunk 8 分批；已全部完成可直接重跑 --fresh）
& "$root\.venv\Scripts\python.exe" "$root\scripts\eval_rag_vs_react.py" --verbose
```

## 10. 二期计划（Task 6，本轮只列计划，不改代码）

1. `generate_rag_answer` 支持 `history` 与指代改写（复用现有改写能力，不增加 LLM 预算），扩大快路径覆盖到多轮事实问法。
2. 多国数据落表后接入 `country` 过滤（现在仅占位 warning）。
3. 日报脚本：线上追问率、差评率、fallback 率、`guard_issues` 分布、`route=rag/rag_fallback` 比例。
4. ~~修复空结果错答~~（已由实体接地守卫修复，见 §7 第 4 点）；继续优化 p95 延迟（RAG 85.9ms > ReAct 24.9ms，门禁未过），并补真实 `conflict_group`/`valid_until` 数据后的端到端验证。
5. 真 LLM 下重跑本评测（把 stub 换 `app.llm.agent.complete`），对比真实延迟与生成质量后再按 §8 灰度。

