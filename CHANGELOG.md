# CHANGELOG

> 按时间倒序记录**实际发生**的变更；未验证项不写成"已完成验收"。

## 2026-12-21 · 交付缺口收口（P0-1 / P0-2 / P1-1 / P1-2 / P2）

按审查确认的缺口逐项处置。**本轮挖出并修掉 1 个交付级缺陷**（P2 压测暴露）。
完整实测数据见 `docs/交付验证报告_2026-12-20.md`。

### P0-1 git 交付缺口 ✅
158 项改动未提交（含 7 MB RAG 数据集、迁移 0006/0007、47 脚本、34 测试），
换机 clone 会全丢。分 9 批按类别提交，`git status` 归零。
全新 `git clone` 验证：关键文件全在、无密钥泄漏。

`.gitignore` 补排除运行产物与向量索引重建产物。
**过程中误提交 `server/.preflight_pg/`（1399 个 PG 数据文件），已撤回并忽略。**

### P0-2 泰语检索 54.2% → 66.7% ✅
根因不是数据量：`build_rag_index.py` 的锚点只拼 `poi_name_zh + poi_name_en`，
**非中文语种没有本语种名锚点**——泰语用户说泰语景点名，索引里只有中文名。

修法：th/vi 锚点改为「本语种名前置 + 原 zh+en 兜底」；
**zh/en 锚点一行不改**（试过"优化"，中文从 84% 掉到 74%/68%，
因 `pois.name_zh` 大量空串会清空锚点）。

大样本探针（120 条 × 60 景点）：Top1 54.2% → **66.7%**（+12.5pp）。
官方集：v2 模板集 **100%**（未回退）、v3-real 合计 **80%**（th 89%）。

### P1-1 补齐 th 译文 733 → 813 ⚠️
98 条缺失全是 `hours`：Google 泰语把 `10:00` 译成 `10.00`（泰语点号分隔时分），
数字守卫严格比对字符串 → 整条被拒。

修法：`apply_post_fix` 把泰语 `HH.MM` 还原成 `HH:MM`，**不改数字守卫**。
正则带前后断言，实测不误伤 `3.5 กม.` / `3.1415`。

结果 731 → **813**（+82）。目标 ≥820，**差 7 条**。
剩余 16 条原因逐条记录在 `server/data/th_backfill_gaps.json`：
12 条中文月份/品牌数字被意译成泰语文字、2 条年份被改写佛历、2 条数字格式错乱。
**保持缺失是有意为之**——补齐等于把错误数据写进台账。

新增 `scripts/backfill_th.py`（只补缺失语种，不覆盖已有译文）。

### P1-2 closed_days ✅
**任务给的规则用不上**：说「全天开放 → none」，实测 0 条符合（214 条全有具体时段）。

实际判据（都有 source_quote 佐证）：原文「全年开放」→ none、「周一闭馆」→ mon。
预填 **3 条**，note 记录原文片段可核对。unknown 217 → 214。

第一次跑 0 条的两个坑：只查 `status='active'`（大量 unknown 是 `review`）；
正则只匹配「周X闭馆」，实际原文是「**周一闭馆**」（星期在前）。

问答提示：`qa_tools._closed_days_caveat` 对 hours/ticket 类事实、
POI 开放日 unknown 时追加四语「以现场公示为准」。
必须容错——测试桩与 SQLite 不支持 `::text`，异常时返回空串不拖垮主流程。

### P2 预发验证：修掉 SSE 事务污染（交付级）✅
独立 PG 16.2（全新 initdb + 端口 54999）+ pgvector 0.6.2 + 真实 Redis。

**干净建库**：alembic 0001→0007 全成功，20 表 / 49 索引 / 版本 0007。

**压测暴露缺陷**：32 并发 → `ok=46 fail=18`，p95 **43.6s**，max 137.5s。
根因：`run_stream` 三处 `except Exception`（结构化记忆、审计 trace、记忆保存）
只记日志不 rollback。它们是可选旁路，但 PG 里语句失败会把事务置 aborted，
后续 `commit_state` 全报 `InFailedSqlTransaction`。

修法：三处补 `db.rollback()`。

| 指标 | 修复前 | 修复后 |
|---|---|---|
| 32 并发 ok/fail | 46 / 18 | **64 / 0** |
| p95 | 43578 ms | **7016 ms** |
| max | 137531 ms | 8313 ms |

p95 改善 **6.2 倍**。64 并发 128/128 成功（p95 5.5s、串话 0）；
长跑 3 分钟 19/19（延迟漂移 +0.0%）；压测后连接回落 11（无泄漏）。

**容量结论**：SSE 占用 DB 连接直到流结束，并发上限 ≈ 池大小。
当前 10+20=30 实测承载 64 并发零失败。4 实例 × 30 = 120 > PG 默认 100，
必须调大 `max_connections` 或降池。

### 验证
- 后端全量 **1450 passed / 0 failed**（1404 → +46）
- `ruff` 全过
- `git status` 干净

### 未验证（如实记录）
1. P1-1 差 7 条未达 820（16 条需人工翻译）
2. P2 仍单机同 OS，未覆盖跨主机延迟 / PG 主从 / 容器网络
3. 未测真实 LLM 长耗时（压测走规则路径）
4. v3-real 的 th 仅 9 条样本，统计意义弱（已用 120 条探针补充）
5. 向量索引未入库（重建产物），换机需跑 `build_rag_index.py`
6. 新增 82 条 th 译文未过翻译质量评测

## 2026-12-20（十补）· 文档体系完善

### 新增 `docs/文档导航.md`
21 份文档此前没有统一入口，新人不知道先读哪个。新导航按**「什么时候读」**分类：
接手项目 / 部署交付 / 改代码 / 跑评测 / 动数据 / 查历史决策，
并给出「先读这三份」的明确顺序。

附「文档维护约定」5 条（CHANGELOG 只写实际发生的、未验证项集中记在一处、
改代码分类后同步更新架构导航、新增环境变量同时更新三处、新增脚本登记两处）。

附「当前文档健康度」：标注哪些与代码同步、哪些是历史记录不需更新、
哪些需人工确认（设计文档与 openapi 是业务契约真源，代码演进后可能未同步）。

### 修正 README 的过时数据

| 项 | 原值 | 实际 |
|---|---|---|
| 测试文件数 | 71 | **99** |
| 测试基线 | 1037 passed | **1404 passed** |
| 迁移范围 | 0001~0005 | **0001~0007** |
| 目录结构 | 缺 slot_extraction / slot_parsing / clarify_policy / prep_check / confirm_gate / memory_suggest / translation_eval / services/itinerary 拆分 | 已补全 |
| 文档索引 | 缺 7 份新文档 | 已补全并分类 |

新增「验收脚本」表（10 个脚本的用途）。

### 补齐 `docs/部署运维手册.md` 的三节关键内容

原文档停留在 12-09，缺本轮修复的三个交付级事项：

- **4.1 数据库连接池**：4 个环境变量的含义与容量公式、多实例约束，
  附历史教训（原 `5+5=10` 让 8 并发打挂服务）
- **4.2 迁移链注意事项**：7 个迁移线性无分叉、0001 探测 `pg_trgm` 的原因、
  已有库升级的三步流程（`check_schema_drift` → `stamp` → `upgrade`）
- **4.3 上线前跑验收**：preflight / 干净建库 / 压测三条命令

### 补齐 `docs/环境变量逐项说明.md`
新增 4 个连接池变量（`DB_POOL_SIZE` / `DB_MAX_OVERFLOW` / `DB_POOL_TIMEOUT` /
`DB_POOL_RECYCLE`）的逐项说明。

### 验证
- **链接有效性**：文档导航 / 架构导航 / README 的全部相对链接**全部有效**
- **数字准确性**：测试文件 99、基线 1404、迁移 7 与代码实际值**全部一致**
- **脚本存在性**：文档提到的脚本路径全部存在

## 2026-12-20（九补）· 翻译评测真实跑通 + 修掉 3 个评测器缺陷

用智谱 `glm-4-flash`（`server/.env.local` 里的 key）真实跑了裁判自检与批量评测。

### 真实跑通的结果

| 环节 | 结果 |
|---|---|
| 裁判自检（4 条黄金样本） | **accuracy = 1.00**，4/4 全部正确识别 |
| 批量评测（20 条 vi-VN） | 15 pass / 5 fail，均分 -1.25 |

### 评测抓到的真实问题（不是误判）

5 条 fail 中至少 4 条是**同一类真实缺陷**：中文的 `约 45m`（45 分钟）被直接搬进
越南语译文成 `khoảng 45m`——越南读者会理解为 **45 米**（`m` = mét）。

**全库 17 条事实**有这种 `Xm` 缩写。数字对但单位歧义，是真实的本地化问题。

### 修掉 3 个评测器自身缺陷（都是实测暴露的）

**缺陷 1：裁判把「中文→英文」当参考标准**
初版提示词下，裁判判越南语译文「应该用 travel time / approximately」——
**要求越南语用英文词**。20 条里 3 条全是这种误判。

修法：提示词加「最重要的前提」段，明确：
- 译文用目标语言表达是**正确的**；
- 判错标准是**信息对不对**，不是「用词像不像中文或英文」；
- 列出「不是错误」的四类（本地化表达/音译/单位本地化/语序差异）
  与「才是错误」的四类（数字不一致/信息增删/指错地方/未译）。

修复后同一批样本误判从 3 条降到 **0 条**。

**缺陷 2：verdict 阈值与台账场景不匹配**
提示词包原规则是「major≥2 才 fail」，但台账一条事实往往只有一两句话——
「票价 60 元→600 元」这种硬错只算 1 个 major，按原规则被判 **pass**。
实测 7 条用例里 4 条真错全被埋掉（裁判的 explain 明明写出了错在哪）。

修法：`decide_verdict(..., strict=True)` 为默认——有参照维度 major≥1 即 fail；
`strict=False` 保留提示词包原规则（适合长文本）。经用户确认采用严格阈值。

**缺陷 3：裁判漏判「该译而未译」**
原文原样抄进译文时，glm-4-flash **抓不到**（7 条用例里唯一漏项）——
两句一样，模型容易认为"没问题"。

修法：新增 `detect_untranslated()` 确定性检查——
译文与原文完全相同，或原文中文片段（≥3 字）有 ≥60% 被保留 → 判 critical + fail。
这是纯字符串比对能 100% 判准的，不该交给模型。

> 第一版用「译文 CJK 字符占比 > 50%」是错的：实测「门票 60 元/人」的 CJK
> 占比只有 0.44（数字和符号占多数），会漏判。改为比对"原文片段被保留多少"。

### 修复后验证：7/7 = 100%

| 用例 | 期望 | 结果 |
|---|---|---|
| 正确译文-高铁（tàu cao tốc） | pass | ✅ pass |
| 正确译文-票价（nhân dân tệ） | pass | ✅ pass |
| 真错-数字（60→600） | fail | ✅ fail |
| 真错-城市（柳州→Hà Nội） | fail | ✅ fail |
| 真错-时间（08:00→10:00） | fail | ✅ fail |
| 真错-未译（原样抄） | fail | ✅ fail |
| 边界-音译（湘桂线→Hồ Nam-Quảng Tây） | pass | ✅ pass |

**既能放过正确译文，又能抓住真错误**——这是修提示词后最关键的验证。

### 验证
- 后端全量 **1393 passed / 0 failed**；`ruff` 全过
- 翻译评测测试 **60 例**（原 50 + 新增 10：strict 阈值、未译检测）
- 真实评测报告：`translation_eval_run.json`

### 待办
- **5 条 fail 需人工确认**后再决定是否重译（评测器不写台账）
- 建议先用 `retranslate_google.py` 修 `Xm` 这类单位歧义（17 条）
- 黄金样本建议越南语母语者复核（当前是我人工构造的）

## 2026-12-20（八补）· 翻译质量评测落地（东盟本地化）

依据用户提供的《东盟本地化翻译评测提示词包》实现。

### 背景：此前完全没有翻译质量评估
台账 **831 条事实**的译文全部是机器翻译（`engine=google`、`status=machine`），
覆盖 vi-VN 824 / en 753 / th-TH 733。既有 `translate.py` 只有**数字守卫**
（数字不一致回退中文），没有任何质量评估。

### 新增模块

| 文件 | 职责 |
|---|---|
| `app/facts/translation_eval_prompts.py` | 四份提示词（裁判自检 / GEMBA-MQM / 文化细则 / Pairwise）+ 组装函数 |
| `app/facts/translation_eval.py` | 计分、verdict、聚合、离群剔除、多数投票、模型分离校验 |
| `scripts/eval_translation.py` | CLI：`selfcheck` / `run` / `pairwise` |
| `docs/翻译质量评测使用说明.md` | 完整使用文档 |
| `tests/test_translation_eval.py` | 50 个用例 |

### 三条纪律全部**代码强制**（不靠自觉）

| 纪律 | 实现 |
|---|---|
| `temperature=0` | `make_judge()` 写死，调用方无法覆盖 |
| 裁判模型 ≠ 被评模型 | `check_model_separation()`，同模型**直接拒绝执行**；同系列放行但警告 |
| 跑 10 次剔除 >2σ | `aggregate_scores()`；Pairwise 用 `majority_vote()` |

### 关键设计：分维度，B/C 不进 Score

`Score = max(-25, -25×critical - 5×major - 1×minor)` **只统计 A 准确性 + D 忠实度**。

B 流畅性 / C 本地化单独报数（`fluency_major` / `localization_major` …）。
理由：这两项没有客观参照，混进总分会让「译得漂亮但数字错」的译文看起来及格。

verdict：A/D 有 critical 或 2 个 major → `fail`；C 有 2 个 major →
`need_human_review`（不直接 fail，交人工）。

### 评测器**不写台账**
结果只出 JSON 报告。质量差的译文要**人工确认**后才改
`fact_records.translations`——评测本身可能误判（尤其文化适配），
自动覆盖会让事实表悄悄变差。

### 一个防口径漂移的细节
`eval_one` **不采信模型自报的 `score`**，用本地公式从 `errors` 重算。
实测：模型可能返回 `{"errors":[], "score":-99}` 自相矛盾的结果。

### 验证
- 后端全量 **1393 passed / 0 failed**（1344 → +49）；`ruff` 全过
- CLI `--help` / 纪律2 拒绝 / 样本加载 均实测通过
- 新增 `tests/test_translation_eval.py`（50 例）

### 待办（需 API key 与人工判断）
- **裁判能力自检尚未真实跑过**——需要可用的裁判模型（≠ google 翻译引擎）；
- 黄金样本（`GOLDEN_VI` / `GOLDEN_TH`）是我人工构造的，建议本地母语者复核；
- 真实评测跑完后，`fail` 清单需人工确认再决定是否重译。

## 2026-12-20（七补）· 代码分类重构 + 架构导航文档

目标：让下一位开发者与智能体能**快速知道整体框架**，不再面对几个超大文件。

### 后端拆分

| 原文件 | 行数 | 拆成 | 现状 |
|---|---|---|---|
| `agent/fsm.py` | 3206 | `fsm.py`(2399) + `slot_extraction.py`(426) + `slot_parsing.py`(146) | ✅ |
| `services/itinerary.py` | 1240 | `itinerary/{build,replan,conflict,present}.py`（最大 674） | ✅ |

- `slot_extraction.py`：规则抽取（不调 LLM 的快速通道），含 `extract_slots_rules` /
  `apply_bare_answer` / `looks_like_slot_answer` / `find_supplement_pois` / `city_options`
- `slot_parsing.py`：数字/日期/时刻的底层解析（纯函数，可单测）
- `itinerary/build.py`：生成链路；`replan.py`：局部重排；`conflict.py`：冲突方案；
  `present.py`：序列化
- **全部通过 `__init__.py` re-export**，`from app.services.itinerary import X` 零改动

### 前端拆分

| 原文件 | 行数 | 拆成 | 现状 |
|---|---|---|---|
| `api/types.ts` | 758 | `types/{core,plan,itinerary,catalog,chat}.ts`（最大 228） | ✅ |

`types/index.ts` re-export 全部 74 个类型，`from '@/api/types'` 照旧可用。

### 新增 `docs/架构导航.md`
一份读完就知道「代码在哪、改哪里会踩坑」的文档：
- 目录地图（后端 7 个模块 + 前端 6 个目录）
- 一次对话的完整链路图
- **改代码前必读的 6 个坑**（JSONB 原地改、测试 patch 路径、延迟导入遮蔽参数、
  求解池锁残留、Windows 进程池、模板禁数字）
- 智能体快速定位表（"想知道什么 → 看哪里"）

### 重构中踩到并修掉的 5 个真实问题

1. **重写 ≠ 搬家**：第一版按理解重写了日期/时刻解析，行为漂移导致 **14 个测试失败**。
   改回原样搬运后立刻全绿。教训：重构只搬不改。
2. **循环依赖**：`build → conflict → build`。用函数内延迟导入打破。
3. **延迟导入遮蔽同名参数**：`to_detail(conflict_options=...)` 里导入同名函数 →
   返回值塞进函数对象 → `PydanticSerializationError`。已加注释警告。
4. **测试 patch 路径失效**：函数搬家后 `monkeypatch.setattr("app.agent.fsm.X")` 打空。
   改为通过包模块间接调用（`_pkg().X`），旧 patch 继续有效。
5. **多行注释被切碎**：`/* ... */` 块切分时丢了起始行 → TS 语法错误。重写切分逻辑。

### 验证
- 后端全量 **1344 passed / 0 failed**；`ruff`（全项目）全过
- 前端 `vue-tsc --noEmit` **0 错误**；`npm run build` 通过
- `check-locales`（四语 1042 key）、`check-i18n-keys`（527 key）全过

### 仍待拆分（风险较高，留待后续）
- `agent/fsm.py::_run_inner`（446 行）可拆成独立 handler
- `web/src/api/http.ts`(881) 与 `client.ts`(799) 可拆成 `http/` 与 `endpoints/`

## 2026-12-20（六补）· 端点全覆盖 + 修掉求解池死锁（交付级）

上一轮我如实报了「端点验证覆盖率仅 36%」。本轮补齐 14 个用户端点 + 10 个管理端点，
过程中又挖出 **1 个交付级严重缺陷**。

### 缺陷（最严重）：求解池死锁，`replan` 永远失败
连续调用 `solve_payload` **全部返回 `RATE_LIMITED`（"求解通道繁忙"）**，
导致局部重排 `replan` 永远 `NO_FIT`、用户无法调整行程。

**两个叠加原因**：

1. **锁残留**：`_RedisLock` 用 `SET NX EX 10` 抢锁，持锁进程异常退出时
   `finally` 不执行 → 锁残留最长 10 秒，期间所有求解被拒。
   更糟的是进程内兜底是个**永不超时的布尔量**（`self._local`），一旦卡住永久失效。

2. **进程池 bootstrap 崩溃**：Windows 用 `spawn`，子进程重新导入主模块时抛
   `RuntimeError: An attempt has been made to start a new process before...`，
   原实现没有捕获 → 整个求解链路不可用。

**修法**：
- 锁值带**持有者标识**（`pid-线程-随机`），释放只删自己的；同 pid 残留可接管；
- 进程内兜底改为**带 TTL 的时间戳**，不再是永久布尔量；
- 进程池创建失败 → 返回 None，`solve_queued` **降级为本进程直解**
  （`solve_isolated` 只依赖纯数据，正确性等价，只是少了进程隔离）。

**修复前后**（同一脚本连续 6 次调用）：

| | 结果 |
|---|---|
| 修复前 | 5/5 全部 `RATE_LIMITED` |
| 修复后 | 6/6 成功，锁每次正确释放（`ttl=-2`） |

### 端点覆盖：从 36% → 全绿

新增 `scripts/verify_remaining_endpoints.py`（29 项）：

| 组 | 覆盖 | 结果 |
|---|---|---|
| 认证剩余 | refresh / logout / PATCH me | 4/4 |
| 会话相关 | PATCH 会话 / 消息列表 / segments / timeline / PATCH segment | 6/6 |
| 行程创建 | POST /itineraries（登录直建）/ anonymous（游客）/ claim | 4/4 |
| **replan** | add_poi / 幂等 / version 递增落库 / 缺 Key 拒绝 / suggest-placement / offline-snapshot | **6/6** |
| 管理端 | imports / feedback / facts PATCH·review·offline / pois PATCH / eval runs | 9/9 |

### 验证中澄清的 4 个「假缺陷」（都是测试假设错，不是代码问题）

1. `GET /conversations/{id}` 返回 `{conversation, messages}` **嵌套**结构
2. `claim` 需要 **`X-Guest-Token`** 头（不是 `X-Guest-Id`），值是游客 token 本身
3. `add_poi` 有**严格契约**：默认「加新点不丢旧站」，第 1 天排满就 `NO_FIT`，
   需带 `allow_day_fallback` 才允许换天——这是设计行为
4. 超长消息返回 **422** 是 schema 的 2000 字符上限（正确校验）

### 规则生效的实证
加「龙脊梯田」（距市区 80km）被拒，`errors` 给出：
```
MAX_DRIVE_EXCEEDED: 第 2 日乘车 268 分钟超上限 180
```
—— 这正是上一轮补的规则在真实链路上生效。

### 新增工具
- `scripts/audit_endpoint_coverage.py`：端点验证覆盖率审计
- `scripts/verify_remaining_endpoints.py`：29 项剩余端点验证
- `scripts/verify_replan_jsonb.py`：replan + JSONB 落库专项

### 验证
- 后端全量 **1344 passed / 0 failed**（1334 → +10）
- `ruff`（全项目）全过
- 端点验证 **29/29**
- 业务矩阵 **34/34**
- 新增 `tests/test_solver_pool_lock.py`（10 例）

## 2026-12-20（五补）· 后端业务完整收尾：3 个新缺陷 + 全链路验证

系统扫了一遍 JSONB 风险 + 跑了 34 项业务矩阵，又发现 **3 个真实缺陷**。

### 缺陷 1：行程锁定不生效（JSONB 原地修改，第 2 处）
`itinerary.py` 里三处：
```python
slots = it.request_json          # JSONB，拿到引用
slots["must_visit"] = [...]      # 原地改
it.request_json = slots          # 赋同一引用 → 不生成 UPDATE
```
**锁定点了，刷新就没了。** 改为 `slots = dict(it.request_json or {})`。

### 缺陷 2：`request_json` 接口不返回
`to_detail()` 不输出 `request_json`，前端拿不到"锁了哪些点"，
刷新后无法恢复锁定状态。已补 `"request": itinerary.request_json or {}`。

### 缺陷 3：日期追问被默认值吞掉（最隐蔽）
用户说「从桂林出发玩2天，两个大人，**下午三点出发**」——
明确给了**时间**但没说**哪天**，系统**不追问日期**，直接按今天排。

根因：`start_date` 缺失时会被默认填成今天，而 `_has_date()` 只判断
"有没有值" → 判定"日期已知" → 不追问 → **用户永远没机会说明是哪天**。

修法：
1. `_has_date()` 区分「用户明说/确认」与「系统默认填充」；
2. `needs_clarify()` 新增 `assumed_fields` 参数；
3. FSM 把 `slot_policy.assumed_slots()` 结果传进去；
4. `fsm_helpers.drain_extra_asks` 支持跳过 `start_date`（测试用）。

### 新增验证工具
- `scripts/audit_jsonb_mutation.py`：静态扫 JSONB 原地修改（会误报，仅作线索）
- **`scripts/verify_jsonb_persistence.py`**：**运行时**验证保留键真落库（可靠）
- **`scripts/verify_business_matrix.py`**：34 项业务场景矩阵（真实 HTTP+SSE）

### 业务矩阵（34 项全通过）

| 组 | 覆盖 | 结果 |
|---|---|---|
| A. 认证 | 注册/登录/重复注册/错误密码/未登录/伪造token/获取用户 | 7/7 |
| B. 多轮规划 | 追问链→生成→详情/导出/本地卡/分享/撤销/锁定/解锁/锁定落库 | 10/10 |
| C. 问答轨 | 问候/事实查询/准备清单/闲聊 | 4/4 |
| D. 依赖追问 | 缺日期/带老人/同城冲突 | 3/3 |
| G. 边界 | 不存在资源/空消息/超长消息(上限内+超限) | 6/6 |
| H. 多语种 | zh-CN/en/vi-VN/th-TH | 4/4 |

### 运行时持久化验证
```
[OK] _confirmed / _assumed / _awaiting_ask / _ask_counts / _lodging_reco
结论：全部保留键正确落库 ✅
```

### 验证
- 后端全量 **1334 passed / 0 failed**（1324 → +10）
- `ruff`（全项目）全过
- 业务矩阵 **34/34**
- 新增 `tests/test_clarify_default_date.py`（10 例）

## 2026-12-20（四补）· 修掉阻塞交付的对话死循环（3 个叠加缺陷）

端到端实测发现：用户回答「09:00」后，系统**无限重复追问「几点出发？」**，
用户无法继续、永远生成不了行程。查下来是 **3 个缺陷叠加**。

### 缺陷 1（根因）：JSONB 原地修改不落库
`Conversation.slots` 是 **JSONB 列且没有 `MutableDict` 包装**，
SQLAlchemy 追踪不到字典的**原地修改**。原代码有 **10 处**这种写法：

```python
raw["_awaiting_ask"] = slot
self.conv.slots = raw          # ← 同一个对象引用，不生成 UPDATE
```

后果：这些保留键（`_awaiting_ask` / `_assumed` / `_ask_counts` /
`_trip_decision` / `_lodging_reco` / `_last_task`）**永远不会落库**。

**为什么 `_confirmed` 看起来正常**：它走 `_save_slots`，那里是
`self.conv.slots = merged`（**新字典**），能被追踪。两者差异正是定位突破口。

**修复**：新增 `_patch_slots(**updates)` 统一走「构造新字典再赋值」，
传 `None` 表示删除键；把 10 处原地修改全部改为走它。

### 缺陷 2：`apply_bare_answer` 不认 `HH:MM`
原先只匹配纯数字（`"9"` → `09:00`），用户答 `"09:00"` 时正则不匹配 →
抽取返回 None → 判成"没听懂" → 再问一遍。

**修复**：`start_time` 额外接受 `HH:MM` / `H:MM` / 全角 `９：００`，
并校验范围（`25:00` / `09:99` 拒绝）。

### 缺陷 3：附加项追问下「就按这个生成」无法脱身
该确认语原先只在 `confirm` / `add_more` 追问下被识别。
实测卡在 `meal_pref` 追问时答「就按这个生成」，被判成"没听懂"再问一遍——
而附加项本来就是「可跳过」的，用户明确要求生成时继续追问就是骚扰。

**修复**：扩展到 `slot_policy.ASKABLE_EXTRA` 全集；命中后先按默认值
`_mark_assumed` 补齐，再进生成。

### 修复前后对比（同一脚本、同一环境）

| 轮次 | 修复前 | 修复后 |
|---|---|---|
| 1 | ask: days | ask: days |
| 2 | ask: party | ask: party |
| 3 | ask: start_time | ask: start_time |
| 4（答 09:00） | **ask: start_time（循环）** | **ask: lodging_area** ✅ |
| 5 | 循环… | 住宿推荐 |
| 6 | 循环… | ask: meal_pref |
| 7（就按这个生成） | **ask: meal_pref（循环）** | **★ PLAN itinerary_id=181** ✅ |

### 顺带发现并修掉
`_clear_awaiting_ask` 原先在抽取后**无条件调用**，导致「本轮没落定就清掉」。
改为**只有本轮真的落定了该槽位才清**。

### 验证
- 后端全量 **1324 passed / 0 failed**（1312 → +12）
- `ruff`（全项目）全过
- 端到端：7 轮对话成功生成行程（真实 HTTP+SSE）
- 新增 `tests/test_slot_persistence.py`（12 例）：锁住"必须赋新字典"、
  "HH:MM 格式"、"附加项确认语可脱身"

### 我的判断
**这个缺陷会阻塞交付**——用户在「几点出发」这一步直接卡死。
之前 1324 个单测全绿却没发现，因为测试用桩对象的 `slots` 是普通 dict，
赋值即"落库"，**掩盖了 JSONB 不追踪原地修改这个真实行为**。
教训：涉及 ORM 变更追踪的逻辑，必须用真实 DB 做集成测试。

## 2026-12-20（三补）· 预发验收包：把复测做成一条命令

上一轮建议「在预发环境重跑压测与迁移验证」，但预发环境不在我手上。
本轮把它做成**交付方可重复执行的验收包**。

### 新增 `scripts/preflight.py`（交付验收唯一入口）
一条命令跑完 5 组检查，输出通过/失败清单，**任何失败都给出修复建议**：

| 组 | 检查内容 |
|---|---|
| A.环境与依赖 | `fastembed`/`ortools`/`langgraph`/`redis`/`psycopg` 是否装全；连接池容量 ≥30 |
| B.数据库 | 连通性、`alembic_version`、三个热路径索引、数据量 |
| C.服务健康 | `/health`（含 pg/redis）、`/meta/config` |
| D.容量 | 并发 N 用户 ×2 轮、长跑 M 分钟、**延迟漂移** |
| E.功能冒烟 | 问候/事实问答/准备清单/依赖追问（真实 HTTP+SSE + **SSE 契约校验** + **耗时上限**） |

```bash
python scripts/preflight.py --base https://staging.example.com/api/v1
python scripts/preflight.py --base ... --with-load --users 16 --minutes 3
```
退出码 0 = 全通过，1 = 有失败（CI 可直接用）。

### 新增 `docs/预发验收指南.md`
首次部署顺序、已有库升级路径、并发容量换算公式、
生产限流配置方式（压测别改生产 `.env`）、报告产物说明。

### 补 `deploy/.env.example`
此前**缺连接池配置**——运维不知道要调，也就不会调。
已补 `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` / `DB_POOL_TIMEOUT` / `DB_POOL_RECYCLE`，
并写明容量估算与 PG `max_connections` 约束。

### 顺带修正 preflight 自身的一个误判
初版把「生产 APP_SECRET 检查」建在**本进程**的 `app_env` 上——但 preflight
常常和被测服务不同进程/不同机器，读自己的 env 没有意义。已改为只在
本进程确实是 prod 且设了 `APP_SECRET` 时才检查，避免误报。

### 本机实测
```
[A.环境与依赖]  8/8 通过
[B.数据库]      7/7 通过   version=0007_hot_path_indexes
[C.服务健康]    5/5 通过
[E.功能冒烟]    5/5 通过
结论：全部 25 项通过 ✅
```

### 顺带发现的性能事实（记录，不改）
「准备清单」类问题实测 **10–16 秒**：11 次台账预取在同一秒内完成，
**时间几乎全花在 LLM 生成**（要输出 8–10 条建议，`max_tokens=700`）。
这不是缺陷，但已给 preflight 加耗时上限（25s），
超出会显式报「⚠ 超过预期」——让"慢"可见，而不是混在"通过"里。

### 验证
- 后端全量 **1312 passed / 0 failed**（1292 → +20）
- `ruff`（全项目）全过
- 新增 `tests/test_preflight.py`（20 例）：锁住关键检查项覆盖、
  失败必须如实报告、退出码语义、配套脚本与部署模板齐全

## 2026-12-20（补）· 修通 alembic 迁移链（交付阻塞项清除）

上一轮报告列出的「`alembic_version` 表不存在、新环境部署会失败」已解决。
**现在「干净环境从零建库」实测通过。**

### 根因（比原先判断的更精确）
不是迁移链断了——0001→0007 线性完整、无分叉。真正的问题是：

1. **0001 硬建 `CREATE EXTENSION pg_trgm`**，而嵌入式 PG（pgserver 精简版）
   **根本没有这个扩展**（只有 `plpgsql` 和 `vector`）→ 第一条迁移就崩；
2. 现有库是 `create_all` 建的，`alembic_version` 表不存在 → alembic 不知道进度；
3. `pg_trgm` 其实是**无用依赖**：全项目没有任何 `gin_trgm` 索引或
   `similarity()` 调用，模型里声明的 `ix_poi_name_trgm` 在开发库一直被跳过。

### 修复
1. **0001 改为探测后降级**：先查 `pg_available_extensions`，不可用就跳过
   `ix_poi_name_trgm`（`LIKE '%x%'` 退化为顺序扫描，检索正确性不受影响）。
   与 `scripts/dev_pg.py::TRGM_INDEXES` **同口径**——此前两套建库路径行为不一致。
2. **现有库打基线**：先 `scripts/check_schema_drift.py` 做双向 diff
   （表/列/索引），确认**列级零漂移**后才 `alembic stamp 0006`，再 `upgrade head` 跑 0007。
3. **新增 `scripts/verify_fresh_migration.py`**：建一个空库、跑 `upgrade head`、
   对比 schema 与模型、跑完删库。**这是交付验收的硬门槛。**

### 实测结果
```
[1/4] 已建空库 zhiyou_migration_check
[2/4] 执行 alembic upgrade head …  OK
[3/4] 对比 schema 与模型 …  表: 模型 19 / 库 19，schema 与模型一致
[4/4] 清理测试库 …  已删除
结论：干净环境可从零建库 ✅
```
当前库版本：`0007_hot_path_indexes (head)`。

### 顺带处理
- `app/facts/vector.py` 去掉未使用的 `rank_facts` 导入；
- `ruff.toml` 排除 `scripts/_*.py`（一次性临时脚本，下划线前缀 = 草稿）：
  并行工作反复留下 `_batch_tr.py` / `_batch_tr2.py` 这类零引用草稿，
  强制其合规会拖慢排查。**长期脚本请去掉下划线前缀。**
- 新增 `tests/test_migration_chain.py`（11 例）：锁住"链不断/无分叉/无孤儿"、
  "0001 必须探测 pg_trgm"、"0007 必须幂等"、"两个运维脚本必须存在"。

### 验证
- 后端全量 **1292 passed / 0 failed**
- `ruff`（全项目）全过
- 干净环境从零建库通过

### 交付状态
上一轮列的 3 项环境问题，**第 1 项（alembic）已清除**。剩余两项仍是产品决策：
- 并发上限由 SSE 长连接决定（30 连接 ≈ 30 并发用户）——需确认预期量级；
- 生产限流阈值未改（压测时只临时放宽）——真实用户分散 IP，不受影响。

## 2026-12-20 · 交付前容量验证：修掉 3 个交付阻塞项

按"要交付"的要求，对并发 / 长跑 / 数据量增长做了真实压测。
**压测直接打出了 3 个单测永远发现不了的交付阻塞项。**

### 阻塞项 1（最严重）：连接池只有 10 个，8 并发就打挂服务
压测 8 个并发 SSE 请求时，服务**整体不可用 30 秒**，日志：
```
QueuePool limit of size 5 overflow 5 reached, connection timed out, timeout 30.00
```
根因：`make_engine` 硬编码 `pool_size=5, max_overflow=5`。
SSE 是长连接，**每个在途请求占用一个连接直到流结束**——10 个连接 = 约 10 个并发用户上限。

修复（`app/core/db.py` + `app/core/config.py`）：
- `pool_size=10` / `max_overflow=20`（合计 30），全部可通过
  `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` / `DB_POOL_TIMEOUT` / `DB_POOL_RECYCLE` 配置；
- `pool_timeout` **从 30s 降到 10s**：池满时快速失败，让用户看到"稍后重试"，
  而不是干等 30 秒后拿到 500（等待比失败更伤体验）；
- 新增 `pool_recycle=1800`，避免拿到被服务端/防火墙掐断的坏连接。

**修复前后对比（同一台机器、同一压测脚本）**：

| 并发 | 修复前 | 修复后 |
|---|---|---|
| 8 用户 ×2 | 服务挂死 30s | 16/16 成功，p95 4.9s |
| 24 用户 ×2 | — | 48/48 成功，p95 4.4s |
| 40 用户 ×2 | — | 80/80 成功，p95 4.7s |
| 64 用户 ×1 | — | 64/64 成功，p95 5.1s |

### 阻塞项 2：6 个核心查询全是全表扫描
`scripts/check_scale.py` 实测：按 POI 名查、按 POI 取事实、按用户取记忆等
**全部 Seq Scan**。当前数据量小（pois 833 行）耗时仅 0.3ms 看不出来，
但这些是**随数据线性劣化**的——涨到几万行后每次问答都会明显变慢。

补齐三个索引（`alembic/versions/0007_hot_path_indexes.py`）：
- `ix_pois_name_zh`：按景点名定位（每轮问答都调）
- `ix_fact_poi_cat_status(poi_id, category, status)`：`fact_*` 工具主路径（最高频）
- `ix_user_memory_user`：记忆召回按用户查

验证：修复后这 3 个查询的执行计划已从 `Seq Scan` 变为 `Index Scan`。
剩余 3 个仍全扫的是 `LIKE '%x%'` 模糊匹配——btree 索引本就无法优化它，
且那条路径有 `jieba` + `search_tokens` 的正规检索兜底，不加索引是**刻意选择**。

### 阻塞项 3：`fastembed` 不在 requirements.txt
环境里装了（0.10.0）但没写进依赖 → 生产部署会**静默降级为纯词法**
（不报错、只变差，最难排查）。已补进 `requirements.txt` 并注明降级行为。

### 顺带修掉的真 bug
- `scripts/upgrade_locate_status.py` 引用了**从未定义**的 `VERIFY_M`，
  执行到该分支必 `NameError` 崩溃（ruff F821 抓到）。按语义补上 `VERIFY_M = 500.0`。
- `scripts/` 下 13 个 ruff 问题全部清零（`app/` 与 `tests/` 本来就是干净的）。

### 长跑稳定性
5 分钟持续请求（间隔 6s，接近真实节奏）：**33/33 成功，延迟漂移 +3.0%**
（首 3194ms → 末 3289ms）——**无内存泄漏、无连接泄漏**。

### 新增工具（可复用）
- `scripts/load_test.py`：并发 / 长跑压测，输出 p50/p95/max、串话检测、延迟漂移
- `scripts/check_scale.py`：数据量体检（表规模、核心查询耗时、索引覆盖、全扫检测）

### 验证
- 后端全量 **1281 passed / 0 failed**（1264 → +17）
- `ruff` 全过（含 `scripts/`）
- 新增 `tests/test_db_pool_capacity.py`（10 例）、`tests/test_hot_path_indexes.py`（7 例）

### 仍存在的交付注意事项
1. **`alembic_version` 表不存在**：当前库是用 SQLAlchemy `create_all` 建的，
   不是 alembic 迁移链建起来的。新环境执行 `alembic upgrade head` 会先失败在
   0001 的 `CREATE EXTENSION pg_trgm`（嵌入式 PG 无此扩展）。
   **本次索引是直接执行的，与 alembic 链路无关**——部署到干净环境前需要先
   把迁移链修通（stamp 基线 + 处理 pg_trgm 依赖）。
2. **压测时临时放宽了限流阈值**（`GUEST_SESSION_PER_HOUR` / `ANON_IP_DAILY` 等），
   生产默认值未改。真实用户分散在不同 IP，不受影响。
3. **SSE 长连接是并发上限的决定因素**：30 个连接 ≈ 30 个同时在线提问的用户。
   若需更高并发，要么加 `DB_POOL_SIZE`（受 PG `max_connections` 约束），
   要么让 SSE 在流式期间不持有 DB 连接（架构级改动，本次未做）。

## 2026-12-19（五补）· 补齐剩余缺口：覆盖率 67% → 96%

在四补（84%）基础上，把剩余可修缺口全部补完。

### 新增三条规则
- **`poi_type_repeated`**（人工 3 处，soft）：同一天连看同主题景点（两个溶洞/两个博物馆）
  → 审美重复提示。跨天不判（多日行程每天看一个溶洞是正常节奏）。
  依赖新增 `PoiInput.theme` 字段（已从 `pois` 表透传到 plan）。
- **`daytime_idle`**（人工 1 处，soft）：一天只排 1 个景点且跨度 <4 小时 → 白天空置提示。
  空天（0 站）仍由既有 `EMPTY_DAY` 管，不重复报。
- **`walk_cap_exceeded`**（人工 2 处，**hard**）：validator 早就算 `day_walk` 并报
  `WALK_CAP_EXCEEDED`，但**没映射成 ruleId**，前端看不到。现在暴露出来。
  定 hard：走不动的行程是真的不可执行。**不加自动修复**（不用删站点糊弄）。

### 数据链路补齐
- `PoiInput` 新增 `theme` / `advance_booking` 字段
- `_build_plan` 把两者写进 plan 站点
- `services/itinerary.py` 新增 `_needs_advance_booking()`：
  按 `tags`/`theme`/名称里的「预约|限流|抢票|竹筏|游船|漂流」确定性判定

### 顺带修掉两个测试缺陷
1. **`test_walk_cap_not_mapped_to_max_drive`**：原断言"完全不在映射表里"，
   但那会让规则对前端不可见。改为断言真正要防的东西——**不映射成
   `max_drive_per_day`**（防止修复器把步行问题当乘车问题去删站点）。
2. **`test_probes_setting_improves_recall`**：原实现比
   `count(*) from (… limit 200)`，但 `count(*)` 统计的是索引扫描返回的全部行数，
   与 probes 无关（实测两种 probes 都是 1780）。且旧断言方向反了——
   probes=1 与 probes=10 的 Top-K **本就该不同**，重合度高反而说明 SET 没生效。
   现改为断言"两者不完全重合且不为空"。

### 最终覆盖率（`scripts/eval_external_coverage.py`）

| 阶段 | 覆盖 | 缺口 |
|---|---|---|
| 基线 | 35/52（67%） | 17 |
| 四补后 | 44/52（84%） | 8 |
| **五补后** | **50/52（96%）** | **2** |

剩余 2 处是「商业软文」——**内容审核问题，不是排程问题，刻意不做成 ruleId**。

### 验证
- 后端全量 **1264 passed / 0 failed**（1254 → +10）；`ruff` 全过
- `tests/test_external_eval_rules.py` 扩到 21 例

## 2026-12-19（四补）· 外部人工审核行程 → 评测基准 + 补两条规则

收到人工审核的 **20 条真实公开行程**（小红书/抖音/携程/去哪儿/同程/广西新闻网），
每条含逐日动线 + 人工逐条批判（「合理评判」/「不合理批判理由及建议」）。
这是项目一直缺的 ground truth。

### 1. 建成评测基准
- 新增 `server/data/eval/external_trips_v1.jsonl`（20 条结构化记录）
  + `external_trips_stats.json`
- 新增 `server/scripts/import_external_eval.py`（xlsx → JSONL，含问题标签确定性打标）
- 分布：桂林 4 / 北海 3 / 南宁 3 / 柳州 3 / 崇左 3 / 河池 2 / 钦州 2；
  人工判定「较合理」12 条、「部分合理」8 条；共 **52 处人工批判**

### 2. 覆盖率评测（`scripts/eval_external_coverage.py`）
把 52 处人工批判映射到负责的 ruleId，量化「校验器能覆盖多少」：

| 指标 | 补规则前 | 补规则后 |
|---|---|---|
| 已有规则覆盖 | 35/52（**67%**） | 44/52（**84%**） |
| 真缺口 | 17/52（32%） | 8/52（15%） |

### 3. 补两条规则（人工提及最集中的"排了但没法执行"）
- **`return_anchor_missing`**（4 处）：最后一天有站点却无返程段 → 提示补充
- **`advance_booking_missing`**（5 处）：站点需预约/抢票但未提示 → 提示补充
- 两条都定 **soft**（用户可自行补，不阻塞交付）
- 新增 `tests/test_external_eval_rules.py`（11 例）

### 4. 顺带修掉一个真实 bug
`normalize_issues` 的 level 判定失效：`Issue.from_dict` 默认给 `"hard"`，
导致「按 ruleId 查 `RULE_LEVELS`」的分支永远不触发——**soft 规则被误判成 hard**，
会把整份行程打成 degraded。已改为"原始数据没显式给 level 时一律查表"。

### 剩余缺口（8/52，明确不做或待数据）
- 景点类型重复（3 处）：需 POI 主题标签做序列去重，属产品策略
- 商业软文（2 处）：内容审核问题，不是排程问题，**不做成 ruleId**
- 步行量过大（2 处）：validator 已算 `walk_cap` 并报 `WALK_CAP_EXCEEDED`，
  但未映射成独立 ruleId（可后续暴露）
- 白天空置（1 处）：需"每日最少站点数"策略，属产品决策

### 验证
- 后端全量 **1254 passed / 0 failed**（1235 → +19）；`ruff` 全过

## 2026-12-19（三补）· 向量召回接入问答轨 + 收敛护栏

并行工作已实现 `app/facts/vector.py`（两段式：向量召回 → `rank_facts` 精排），
但 **`qa_tools` 从未调用它**——功能是孤岛，跨语言提问仍然查不到。

### 接入（不破坏现有精确检索）
- `qa_tools._answer_by_fact`：POI 名能解析时**仍走精确过滤**（比向量可靠）；
  只有解析不到（典型：越南语/泰语提问对不上中文 POI 名）时才走 `_vector_fallback`
- 新增 `_vector_fallback`：向量召回 → 按 category 过滤 → `rank_facts` 精排

### 收敛护栏（实测驱动）
实测越南语问「西街门票」，向量 Top5 **全是南宁/北海景区**（分数 0.82–0.84，
彼此差 <0.02）——语义上都是"景区门票"，但不是用户问的那个。直接作答会让用户
以为西街门票 65 元。

- 判据：**Top 结果必须收敛到同一 POI**（同 POI ≥2 条才采纳），
  收敛不了返回空 → 由调用方说"查不到"
- 这与项目"宁可查不到也不答错"的纪律一致

### 验证
- 后端全量 **1235 passed / 0 failed**；`ruff` 全过
- 新增 `tests/test_vector_wiring.py`（7 例）：收敛采纳/分散拒绝/精确优先/异常吞掉

### 部署提醒
`fastembed`（0.10.0）**不在 `requirements.txt` 里**。当前环境已装、功能可用，
但生产部署需显式加入，否则向量召回会静默降级为纯词法（不报错、只变差）。
建议后续补进 requirements 或改为可选 extra。

## 2026-12-19（再补）· 准备清单强制带出处 + 修 fact 工具类别串味

真实浏览器链路实测发现：准备类问题**零出处**（8 条建议全是常识）、
且 `fact_hours`/`fact_ticket` 返回的是 taboo 内容。

### 缺陷1（最严重）：事实工具**类别串味**
`qa_tools._answer_by_fact` 的答案缓存键是 `f"{keyword}|{poi_hint}"`——**没带 category**。
问「遇龙河」的 taboo 与 hours 用同一个键，先查的 taboo 结果被写进缓存，
之后问开放时间/票价**全部命中那条 taboo**。表现为「问门票答出限乘人群」。

- 修复：缓存键改为 `f"{category}|{keyword}|{poi_hint}"`

### 缺陷2：准备清单零出处（提示词管不住）
提示词写了"必须调工具、每件附出处"，实测模型仍凭常识作答。

- 新增 `qa_graph.prefetch_prep_facts()`：**确定性预取**，调模型前先查台账
  （taboo → hours → ticket → transfer），把命中事实注入提示词
- 地点解析三级兜底：原话具体景点 → 城市 → 该城热门景点
- **城市映射修正**：库里阳朔的景点 `city='桂林市'`（实测 `city='阳朔县'` 有 0 条），
  必须映射到地级市；并优先同区县景点（「阳朔」→ 漓江景区，不是独秀峰）
- `travel_chat` 路径不再吞掉准备类问题（此前「去桂林玩要准备什么」走对话轨，不查台账）
- 提示词改为"必须基于预取的台账事实作答"

### 实测结果（真实 HTTP+SSE 链路）
| 场景 | 出处条数 | 幻觉地名 | 空话 |
|---|---|---|---|
| 下周带爸妈去阳朔，我该准备什么 | **5** | 无 | 无 |
| 去桂林玩要准备什么 | **2** | 无 | 无 |

### 验证
- 后端全量 **1213 passed / 0 failed**；`ruff` 全过
- 新增 `tests/test_prep_prefetch.py`（11 例）、`test_hallucination_guard.py`（13 例）

## 2026-12-19（补）· 任务4 补全：写操作发起路径 + 前端 diff 卡

上一轮交付后发现两个真实缺口，本轮补齐。

### 缺口1：`save_pending` / `build_confirm_payload` **没有调用方**
`confirm_gate` 建好了暂存与卡片构造，但 FSM 里没有任何地方**发起**重排意图——
diff 卡永远不会出现，任务4 实际只完成了消费端。

- `fsm.py` 新增 `_looks_like_replan()`：只认明确调整句式（改成N天/加X/去掉X/换X/不要X了），
  正常排程与问答不会被误拦
- 新增 `_propose_replan()`：算预览 → `confirm_gate.save_pending` → 下发 diff 卡
  （**此时数据库一行没改**）；无 DB / 无行程时静默放行，交给正常流程
- 新增 `_parse_replan_change()`：只解析确定性可解析的变更，解析不出返回 None（不猜）
- `services/itinerary.py::replan_structural` 新增 `change_days` 分支：
  走 `generate_itinerary`（复用既有求解，`persist=False`），此前该类型直接
  `INVALID_CHANGE_TYPE`

### 缺口2：前端没渲染 diff 卡
`AskCard.vue` 只认槽位追问，`confirm_replan` / `confirm_memory` 的新字段被丢掉。

- `types.ts`：新增 `ReplanDiff`，`AskSummary` 补 `preview` / `diff` / `token` / `suggestion`
- `AskCard.vue`：新增 diff 卡渲染（`+`/`−` 标记、预算变化、影响天数），
  以及偏好建议卡（`confirm_memory`）
- 四语 i18n 补 `chat.diffDay` / `chat.diffBudget`（th-TH 同步）

### 验证
- 后端全量 **1181 passed / 0 failed**（1161 → +20）
- `ruff` 全过；前端 `vue-tsc --noEmit` 通过、`npm run build` 通过
- `check-locales`（en/vi/zh 各 1042 key、th 735）、`check-i18n-keys`（527 key）全过
- 新增 `tests/test_replan_proposal.py`（20 例）

## 2026-12-19 · Agent 产品化：会记 / 会问 / 会确认 / 会反馈（六任务全量落地）

按《智游东盟 Agent 产品化优化提示词》完成 6 项改造。**规划轨语义不变、求解器/校验器未改、
SSE 11 种事件契约不变、未引入向量库**。

### 任务1 · 结构化记忆（`app/agent/memory_tools.py` 新增）
旧实现只写一条 `kind='preference'` 摘要字符串，记不住"否决过什么方案、有什么隐含约束"。
- 四类记忆：`explicit_pref` / `constraint` / `rejected` / `goal`
- 每条带证据链：`source_message_id` + `stated_or_inferred`
- **明说可信度恒 1.0，推断封顶 0.7**（不得与用户表态等价）
- 复用既有 `user_memory` 表（不新增列、不改迁移），老数据 `kind='preference'` 自动兼容
- 写入时机：用户消息落库后（规划轨入口），**不在问答轨写**
- P5 注入带 `[约束]`/`（推断）` 标签 + "仅作参考"标注

### 任务2 · 出行准备建议（`app/agent/prep_check.py` 新增）
- 提示词加「准备什么」专项：≥3 件可执行事项、至少用一条记忆、禁通用空话
- 硬验收做成**确定性检查**（不靠模型自觉），结果进 trace、不阻断回答
- 空话黑名单覆盖四语；记忆匹配用 2 字滑窗 + 虚词黑名单（避免"有老/同行"误命中）

### 任务3 · 依赖追问（`app/agent/clarify_policy.py` 新增）
- 只在「缺日期 / 缺行动能力 / 同城冲突 / 指代不明」时问
- `infer_from_memory` 能从记忆推断的不问
- **闸门位置关键**：放在槽位抽取**之后**——放抽取前会漏掉本轮刚抽的字段
  （实测回归："带老人去阳朔两天"被先拦去问行动能力，`days` 没落库）
- 新增 `ask.start_date` / `ask.strength` 四语模板（**无硬编码数字**）

### 任务4 · 写操作确认闸门（`app/agent/confirm_gate.py` 新增）
- diff 卡复用 `ask` 事件（`slot="confirm_replan"`），不新增 SSE 事件名
- 暂存于 `Conversation.slots["_pending_replan"]`，**确认前不写任何行程数据**
- 一次性 token + 30 分钟 TTL：点旧卡（token 不匹配）或过期一律拒绝
- `build_diff` 只报用户关心的（哪天变了、站点增减、预算变化），不逐字段 diff

### 任务5 · 反馈 → 记忆 → 建议闭环（`app/agent/memory_suggest.py` 新增）
- `calibrate` 改为**按反馈关联对象**调权：行程反馈只动 `rhythm/budget/party/access/rest`，
  不再误伤 `diet`（实测 27 条 failed 里 13 条预算超支被误标成时间溢出的同类问题）
- 累计 ≥2 条同类反馈才建议（单次不建议）；已在记忆里的不重复建议
- **建议必须用户点「记住」才写记忆**，系统不自动写
- 建议卡复用 `ask` 事件（`slot="confirm_memory"`）

### 任务6 · 可观测
- `RunTrace.record_tool` 不再丢弃 `data`（此前只记 name/status，记忆/追问/闸门全不可见）
- 新增 `_compact`：字段数 ≤8、字符串 ≤120 字，**不记 prompt 全文/用户原文**
- 问答轨 trace 记录召回了几条记忆、kind 分布、用了哪些工具

### 验证
- 后端全量 **1161 passed / 0 failed**（需 `DATABASE_URL` 指向 54735）
- `ruff` 全过；前端 `vue-tsc --noEmit` 通过
- `check-locales`（en/vi/zh 各 1040 key）、`check-i18n-keys`（525 key）全过
- 新增测试：`test_structured_memory.py`(23) / `test_prep_advice.py`(26) /
  `test_clarify_policy.py`(26) / `test_confirm_gate.py`(19) /
  `test_memory_suggest.py`(18) / `test_observability.py`(12)

### 过程中修掉的 5 个真实问题
1. `_user_can_remember` 在测试桩上崩溃（无 `db.get`）→ 加容错
2. `calibrate` 跳过空 scope 导致老数据无法校准 → 空 scope 按"通用偏好"处理
3. 模板写 "Dec 20" 违反「模板禁硬编码数字」铁律 → 改写
4. PowerShell 写入带 BOM + 引号转义破坏 JSON → 改用 Python/`.NET` API 写文件
5. 追问闸门初始位置太早，漏掉本轮抽取字段 → 移到抽取之后

## 2026-12-19 · 三项规则决策落地 + 天气方案 B + 早到等待修复

### ① `cross_city_day_trip`：不做自动修复，改冲突选项
自动"住目的地"= 替用户改住宿（涉及钱与偏好）；自动"删远端点"= 删掉用户想去的景点。
两条路都是单方面改变用户意图，与项目纪律冲突。

- `validator/verdict.py`：移除 `cross_city_day_trip → split_cross_city` 映射
- `services/itinerary.py`：新增 `cross_city_options()`，产出 A（住目的地）/ B（只玩附近）两案
- `solver/model.py`：plan 的 stop 补 `city` 字段（跨城判定此前拿不到城市）
- i18n 三语补 `conflict.crossCity.*`

### ② `hotel_anchor_conflict` 降为 soft
项目目前只有 `lodging_area`（区域偏好），没有"每日住宿点"实体；"今天住桂林、明天住阳朔"
是合法过渡日形态，判 hard 会误伤正常多城行程。

### ③ `travel_estimated_long` 确认**不是缺口**
纯提示类规则（soft），修复只能靠换真实路网数据源，属数据问题。代码注释已写明，避免再被当待办。

### ④ 天气适配：方案 B（按天气现象分级，不用降水概率）
高德天气 API **不返回** `precipitation_probability`，与其编造概率，不如用现象做确定性分级。

- `integrations/weather.py`：新增 `severity_of()`，0–4 级（无雨/小雨/中雨/大雨/极端）
- `WeatherResult` 新增 `rain_severity` 字段
- `validator/checker.py`：`validate()` 新增 `weather`/`indoor` 参数；≥3 判 hard 冲突、=2 给 soft 提示
- **数据纪律**：`indoor=unknown` 或缺失**不判冲突**（不误伤）

### ⑤ 修复真实缺陷：早到景区被丢弃导致整天站点全丢
`_build_plan` 把 `arrive < open_min`（08:52 到、09:00 开门）判成时间窗违规**直接丢站**，
而求解器（OR-Tools）允许"早到等开门"。后果：08:30 出发的行程站点全被丢光、0 站、
`add_poi` 永远 NO_FIT。

- `solver/model.py`：改为**等待到开放时刻**，等待时长记入 `wait_minutes`；
  只有离开超过 `entry_cutoff` 才丢弃
- 同步修正 `tests/test_multicity_solver.py` 的用例（原用例把"早到"当超限，期望值本身是错的）
- 修正 `tests/test_replan_relax_e2e.py` 的 fixture 坐标：原 `lat=22.810 + pid*0.001`
  让 1→6 相距 6.5km（路网 29 分钟），6 站数学上排不下，测试必然失败；
  改成小方阵（最大间距 ≈220m）

### ⑥ 修复错误映射：预算超支被当成时间溢出
`LEGACY_CODE_TO_RULE` 早期把 `BUDGET_EXCEEDED → time_overflow`、`WALK_CAP_EXCEEDED →
max_drive_per_day`，会让修复器用 `drop_or_compress`（删站点）去修"钱不够"。
实测 27 条 failed 行程里 13 条 `BUDGET_EXCEEDED` 全被误标。已移除无语义等价的映射，
未映射的 code 保留原名并走 `degraded`。

### 验证
- 后端全量 **1037 passed / 0 failed**（需设 `DATABASE_URL` 到 54735；
  默认 5432 会让 4 个 feedback 用例失败，属环境配置非代码问题）
- `ruff` 全过；前端 `vue-tsc --noEmit` 通过
- `check-locales`（en/vi/zh 各 1040 key）、`check-i18n-keys`（525 key）全过
- 新增 `tests/test_decisions_20261219.py`（22 例）

## 2026-12-18 · 补 taboo 数据 / 修跨语言假阳性 / 接通 verdict 前端 / 补 max_drive 修复

### ① 禁忌（taboo）事实：**0 条 → 19 条**
运行库 `taboo` 类事实此前为 **0**，导致「遇龙河竹筏哪些人不能坐」「老人能不能去」
这类最高频的入境游问题完全答不出——不是路由 bug，是数据缺失。

- 新增 `server/data/facts/taboo_facts_v1.csv`：19 条，覆盖遇龙河/漓江/如意峰/西街/
  银子岩/龙脊梯田/相公山/世外桃源/桂林千古情/北海银滩/涠洲岛/德天瀑布/黄姚古镇/
  通灵大峡谷等高频景点，每条带 `source_quote` 与来源。
- 新增 `server/scripts/import_taboo_facts.py`：幂等 upsert；POI 名解析**限定
  `category='scenic'`**——修掉一个实测错挂：前缀匹配「涠洲岛」曾命中餐厅
  「涠洲岛·春夏·静也海景定制餐厅」，把景点禁忌挂到餐厅上。
- 端到端验证：6 个真实问法 5 个命中，`rank_facts` 遇龙河 taboo 得分 1.00。

### ② 跨语言检索假阳性修复
jieba 是中文分词器，对越南语整句拆成单字符（`Vé vào Tây Ngang bao nhiêu?` →
`['V','é','v','à','o','T',...]`），单字符恰好出现在 `fact_key`（`poi:xijie:ticket`）里，
于是算出 0.47 分"命中"——**理由是垃圾，却带着出处把错误答案给用户**。

- `app/facts/search.py`：新增 `MIN_TOKEN_LEN = 2` 与 `_usable_tokens()`，
  单字符/纯标点 token 不参与匹配；分母同步用过滤后 token 数（避免有效 token 被稀释）。
- 修复后越南语查询 < 0.4 正确不命中；中文查询（0.65/0.73）与英文 `ticket` 命中不受影响。
- 新增 `tests/test_search_cross_language.py`（7 例）。

### ③ verdict 前端接通（此前后端产出但前端看不到）
- `web/src/api/types.ts`：新增 `Verdict` / `VerdictIssue` / `VerdictRepair`，
  `ValidatorReport` 加可选 `verdict`。
- `web/src/api/adapters.ts`：新增 `normalizeVerdict`，`normalizeReport` 现在会读 `verdict`
  （老报告无该字段 → 返回 undefined，按旧口径，不猜）。
- `web/src/views/ItineraryView.vue`：信任详情展示 `degraded` 红标
  「建议方案（未完全校验）」+ 未通过项（ruleId/消息/目标）+ 自动修复记录，
  落实设计文档 §4.1 不变量 6「degraded 时必须展示 issues，不得只显示结论」。
- 三语 i18n 补齐（zh/en/vi，th-TH 走 en fallback）。

### ④ `max_drive_per_day` 补齐修复动作
13 条 ruleId 里此前唯一「无修复动作」但可独立实现的 hard 规则。

- `validator/checker.py`：新增单日乘车时长检查（`MAX_DRIVE_EXCEEDED`，上限 180 分钟；
  与 `WALK_CAP_EXCEEDED` 区分：那条管步行，这条管乘车）。
- `validator/repair.py`：新增 `_drop_farthest`（`drop_farthest` 动作）——按车程贡献
  从大到小删**非锁定、非餐饮**站点，每天至少保留 1 站（删空比超车程更糟）。
- `validator/verdict.py`：`max_drive_per_day → drop_farthest`，并加 `MAX_DRIVE_EXCEEDED`
  的旧 code 映射。
- 新增 `tests/test_max_drive_repair.py`（11 例）。

### 验证
- 全量后端单测 **984 passed / 6 skipped**（原 973，+11，零回归）；`ruff` 全过。
- 前端 `vue-tsc --noEmit` 通过；`check-locales`（en/vi/zh 各 1036 key）、
  `check-i18n-keys`（525 静态 key）全过。
- RAG 数据集已重跑导出：`facts.jsonl` 1642 行（含 19 条 taboo、1197 条译文行）、
  `pois.jsonl` 595、`eval_cases.jsonl` 40。

### 备注
导出脚本与外语名/译文数据由并行的数据团队同步改进（译文 399/445、外语名缺口
从 587 降到 205），本次未覆盖其改动。

## 2026-12-17 · 说明文档：基线校准与索引补齐

- `README.md`：LLM 出口改为 `llm/agent.py`（OpenAI 兼容，可换智谱 GLM 等）；迁移目录补 0002–0005；
  测试基线按实测改为 **966 passed / 6 skipped**（排除需真实库的 `test_home_entries_db.py`）；
  匿名额度改为 10/设备 / 30/IP；文档索引补 12-17 三份新文档与 server/deploy README。
- `server/README.md`：过时的 381/352 项数字改为当前基线；明确 6 skipped 来源；
  历史 FIX-19 说明加注"以实测为准"。
- 未改动：FIX-19/20/23 历史 PR 说明中的当时数字（历史记录，保留原样）。

## 2026-12-17 · 行程可靠性改造：时间链 + 路网自检 + 校验 fail-closed + 修复器

依据 `itinerary-reliability-design.md`（v0.1）实现 P0-b / P0-c，详见
`docs/行程可靠性改造_实施报告_2026-12-17.md`。

### 新增
- `app/validator/time_chain.py`：**时间链计算器**（§5.1）。时间收敛为唯一来源
  `arrive = prev_depart + leg + entry_buffer`、`depart = arrive + stay`；
  提供 `schedule_day` / `verify_chain`（独立重算 → `time_chain_mismatch`）/
  `verify_leg_from`（→ `leg_from_mismatch`）/ `check_leg_sanity`（§5.2 三项阈值
  → `travel_anomaly`）。对应文档缺陷 1/2/3。
- `app/validator/verdict.py`：**Verdict 状态机**（§5.5）。`pass|repaired|degraded`
  + 每条 Issue 带 `ruleId/level/target/message/fixHint`；旧 error code 做了映射，
  旧字段全部保留（向后兼容）。
- `app/validator/repair.py`：**修复器**（§5.6）。实现 `recompute_chain`（幂等）/
  `drop_or_compress` / `fix_label` / `clamp_stay` / `insert_meal`；
  `MAX_REPAIRS=2` + 同 ruleId 防震荡。
- `tests/test_itinerary_reliability.py`（24 例）。

### 修正（单测抓出的真实假阳性）
- `decide_status` 初版「有修复动作且带 fixHint → repaired」等于"有修复动作就算修好"。
  实测修复后错误仍存在却被标 `repaired`，正是文档缺陷 7「校验失效照常出单」的翻版。
  已改为：**只要还有 hard 失败就只能 `degraded`**。

### 接入
- `services/itinerary.py::generate_itinerary`：`run_validate` 之后新增 fail-closed 段
  （修复器 ≤2 轮、不调 LLM；修好记 `repaired`，修不好记 `failed` 并返回 issues）。

### 未做（依赖人工，按约定保留）
天气降水概率阈值（高德天气无该字段）、POI `indoor` 字段与数据、住宿锚点切换/
跨城 A/B 方案、评测集标注、前端降级展示。详见实施报告 §3。

### 验证
- 全量后端单测 **966 passed / 6 skipped**（改造前 942，+24，零回归）；ruff 全过。
- 已知：`test_replan_relax_e2e` 偶发失败（求解器时序敏感，单独复跑通过），既有问题。

## 2026-12-17 · 行程动线合理化：闭环 + 跨城过渡日 + 报告人性化

### 问题（用户实测反馈）
生成的线路是"一条射线"：每天从出发地出发，在**最后一个景点凭空结束**，用户看完还得自己
想办法回住处；报告里既没有返程段，也不符合「从哪开始就到哪结束」的直觉。且第 2 天起仍从
最初的出发地出发（"瞬移回原点"），无法表达"今天桂林玩到阳朔，直接搭车去柳州"这类过渡日。

### 改造（对齐公开行程报告的通行写法）
参考多份公开攻略的共同方法论——**「不走回头路」+ 按落脚地锚定每日终点 + 城市过渡日**：

- `solver/model.py` 新增 `DayAnchor` 与 `day_anchors()`：
  - **起点锚点**：第 1 天=用户出发地；之后每天=**前一天落脚点**（不再瞬移回原点）；
  - **终点锚点**：单城=该城中心（回到城区/住处）；**过渡日=下一城中心**——
    当天玩完就动身过去，这样"桂林玩到阳朔、直接搭车去柳州"当天就落脚柳州，
    而不是第二天凭空出现在柳州；
  - 起止同城 → `loop=True`（闭环）；跨城 → `transition=True`（过渡日）。
- `split_days` 城市顺序改为**优先按用户声明的 `slots.destination` 原序**：
  原先按候选数量从多到少排，用户说"先去桂林再去柳州"可能被翻转成柳州→桂林。
  新增 `destination_order` 字段承载该顺序。
- `_route_one_day` / `_build_plan` 的**起点弧与终点弧改为按锚点计费**：
  原先终点弧直接返回 0（这就是"不闭环"的技术根因），现在末站→终点锚点的返程接驳
  真实计入时间维与成本。
- `_build_plan` 每天输出 `day_start` / `day_end` / `loop` / `transition` / `return_leg`，
  返程段对用户可见（`explain.return_leg*` 四语模板）。
- `build_payload` 随 payload 传 `city_centers`（求解器是纯计算模块，进程池里无 DB、
  不 import agent 层），并新增 `close_loop` 开关（默认开，可回滚到旧"射线"行为）。

### 验证
- 新增 `tests/test_loop_and_transition.py`（10 例）：锚点链式推进、单城闭环、跨城过渡日、
  当天换城即落脚下一城、空天原地不动、无城市坐标时退化、`return_leg` 可见、
  `close_loop=False` 回滚。
- 端到端（真实求解器，三城）：
  - 桂林→阳朔：Day1 桂林玩完当天搭车 40 分钟去阳朔落脚；
  - 阳朔→柳州：Day2 阳朔玩完当天搭车 90 分钟去柳州落脚；
  - Day3 柳州闭环（返程 21 分钟回落脚点）。
- 全量后端单测 **942 passed / 6 skipped**（无回归；`test_home_entries_db.py` 需真实库，单独忽略）。

## 2026-12-17 · 智能体架构重构：FSM 主控 → 单一 LangGraph 对话 Agent + 确定性规划服务

### 架构（重构提示词 Stage 0–5）
- **对话状态唯一化**：新增 `agent/dialogue_graph.py`（LangChain `create_react_agent` 主控），
  独占意图理解 / 追问 / 纠正 / 指代消解 / 多语；不再把规划外提问当槽位抽取。
- **确定性规划服务**：新增 `services/planning.py`（`solve` / `validate` / `plan`），
  无状态、可并发；`validate()` 独立重算，校验不通过按 **3 轮修复上限**，仍失败明确告知、不静默交付。
- **结构化交接**：新增 `schemas/brief.py` 的 `PlanningBrief`（包裹而非修改 `SlotsIn`）；
  `origin` 无默认值，未确认不得进入求解（红线 1）。
- **SSE 适配层**：新增 `agent/sse_adapter.py`，把 Agent/工具事件收敛为既有 **11 种事件**，
  前端零改动；先写 golden 测试锁定契约。
- **灰度开关**：新增 `agent/dispatcher.py` 与 `AGENT_V2`（默认 `false` 走旧 FSM，可一键回滚）；
  `services/chat.py` 的 `run_stream` 改为统一走控制器，旧/新轨持久化与补发逻辑复用。
- **入境游专项（Stage 5）**：新增 `agent/glossary.py`（zh/en/vi/th 四语签证/支付/交通/应急/货币术语）
  与 `agent/entry_guide.py`（联网实查、带出处与查询时点）。
- 扩展 `services/itinerary.py`：`generate_itinerary` 支持 `relax_budget/relax_walk`（修复循环用），
  `run_validate` 支持预加载候选/事实（独立重算，不读求解器中间结果）。

### 测试与验证
- 新增 `tests/test_agent_v2.py`（契约 golden、schema 快照、规划服务、Agent 工具、灰度链路、预算兜底）与
  `tests/test_stage5_multilingual.py`（四语术语 + 入境游工具 + Agent 集成）。
- 全量后端单测 **932 passed / 6 skipped**（基线 880 + 52 新增，无回归；`test_home_entries_db.py` 需真实库，单独忽略）。
- **未验证**：`AGENT_V2=true` 在真实 PG/Redis/DeepSeek/高德下的端到端对话效果（灰度默认关闭，
  待真实环境开启后按 DoD 复验）；FSM 旧轨代码按"灰度稳定后再清理"的纪律暂保留，作为回滚路径。

### 文档
- `README.md`：新增"智能体架构"章节与目录/环境变量更新，测试基线改 898/6。
- `deploy/.env.example`、`docs/环境变量逐项说明.md`：新增 `AGENT_V2`。

## 2026-12-06 · 联调缺陷修复：前后端自测（智能体范围外）

### 后端修复（在代码中，非临时补丁）
- **P0 SSE 落库**：`core/db.py` 新增 `new_session()`；`api/v1/chat.py` 的 SSE 生成器自开会话，流结束 commit/close——修复 FastAPI 依赖收尾先于流生成器导致会话槽位/标题/状态不落库、消息留在未提交事务的问题。
- **P0 `Conversation.locale`**：`services/chat.py` 三处改用 `(conv.slots or {}).get("locale")`（模型无 `locale` 列），不再每条消息抛 `AttributeError`、返回空 event-stream。
- **P0 官方 CSV 导入**：`api/v1/admin.py` 仅当 `source_url` 非空且相同时才算重复跳过；同键异源进冲突组照常入库。实测官方 `facts_v1.csv` 从 `error_count:6 / ok_count:0` 变为 `ok_count:22 / error_count:0`。
- **P1 timeline**：`services/chat.py` 落库 assistant 消息写 `kind="plan"`，`timeline_nodes` 对历史消息按 `plan` 字段兜底派生——不再恒空。
- **P1 匿名认领**：`api/deps.py` 新增 `guest_id_from_header` 读 `X-Guest-Token`，`api/v1/itinerary.py` 的 claim 改用它——带 access token + X-Guest-Token 认领返回 200。
- **P2 业务错误 4xx**：locks 两处捕获 `ValueError`；`INVALID_CHANGE_TYPE`（422）/ `INFEASIBLE`（409）加入 `ERROR_CATALOG`；建会话边界显式校验 locale（422）——不再冒 500。
- `web/scripts/real_backend.py`（gitignore）移除 `patch_known_backend_bug()` / `PATCH_TEARDOWN` 两个临时补丁，直接跑仓库真实代码。

### 验证（非生产栈：本地真实后端代码 + SQLite + 测试替身，无 PG/Redis/DeepSeek/高德）
- 后端 API **19/19 通过**（httpx 脚本，逐项覆盖上述缺陷 + SSE 落库 + 事件序列 + 4xx 映射）。
- 后端单测 **202 passed / 2 skipped**（无回归）。
- 前端 HTTP 全流程通过（登录 → SSE 出行程 → 行程页 → 导出 → 分享 → 离线快照 → replan → 后台 → th-TH 提示条），`pageErrors: []`；`npm run typecheck` + `npm run build` 通过。
- **未验证**：`locale`/`conflict` 事件在真实后端触发；生产栈（PG/Redis/LLM/高德）；联调文档 §5.2 剩余项 #9–#13。

### 文档
- `README.md`：更正"VITE_USE_MOCK=false 仍走 mock"的过时说法；新增本地联调（无 PG/Redis）启动方式；测试基线改 202/2。
- `docs/前后端联调交接说明.md`：§5 拆为"已修复 / 仍未修复"，§7/§8 更新为本轮无补丁复测结果。
- `docs/HANDOFF_2026-12-05_后端与智能体.md`：§2 进度、§5 未验证项、§6 待办 #8/#9/#10 标记完成。

## 2026-12-06 · 前端：全模块接真实后端 + 泰语内容标注

### 任务 1 · 前端全部模块接真实后端（上线准备清单 #9）
- `VITE_USE_MOCK=false` 时整个 H5 走真实后端（`web/src/api/http.ts`）；缺省 / `true` 保持 mock，mock 行为零回归。
- 新增 `api/adapters.ts`（纯映射）、`api/httpMirror.ts`（服务端数据响应式镜像）、`api/sse.ts`（SSE 解析，按 `event` 分发）。
- `api/client.ts` 逐模块分流：会话（列表/创建/详情/改名归档、消息 SSE、segments、timeline）、行程（生成、匿名、claim、replan + Idempotency-Key、locks、offline-snapshot、export、local-card、share）、POI/事实检索、反馈、admin；auth/meta 语义不变。
- SSE 契约：按 `event` 分发（固定 11 种），不解析文本判断阶段；`ask`/`conflict` 后收到 `done{awaiting_user:true}` 即结束并关流；`plan` 先于 `done`；重连带 `Last-Event-ID`（服务端只补发 30 秒窗口，前端最多重连 2 次）；流内 `error` 按 code 走 i18n；HTTP 401 用 refresh token 刷新重试一次（SSE 路径同样覆盖）。
- 后端不可达时明确提示（顶部持久横幅 `role="alert"`），不静默吞错、不自动回退 mock，提示里给出切回 mock 的方法。
- `vite.config.ts` 改为函数式配置，`VITE_API_PROXY` 有值时把 `/api` 同源代理到后端（后端无 CORS）。
- 错误归一化：识别 FastAPI 默认 `{detail:...}`（400/422 → `VALIDATION_ERROR`，404 → `NOT_FOUND`）。

### 任务 2 · 泰语界面标注"泰语内容暂未提供"（清单 #11）
- 新增 `components/ContentLocaleNotice.vue`：`auth.isTh` 时在内容区顶部展示持久提示条（`role="status"`，非 toast、不阻塞），文案走四语 key `content.thFallbackNotice`。
- 接入 `ChatWindow.vue`（有内容时）与 `ItineraryView.vue`（`.itin__notice`，在导出图区域之外）；`LocalCardView` 按设计不加。
- `App.vue` 的 `CONTENT_ROUTES` 让内容层视图不再显示全局提示条（对照卡抽屉随之不再显示）。
- 新增 `tools/check-locales.mjs` 轻量校验（en/vi-VN/zh-CN key 全等、th-TH ⊆ en、界面层命名空间 th-TH 齐全），串入 `npm run typecheck`，另加 `i18n:check`。

### 回归收尾修复（前端缺陷，非后端）
- `ShareView.vue`：`loading` 初始 `true`，mock 同步分支未复位 → 分享页一直骨架屏；已补 `loading.value = false`。
- `ShareView.vue` + `stores/plan.ts`：`api.getByShareToken(...)` 被挪到 `try` 之外，mock 同步抛错逃出 `load()`/`run()` 崩掉视图 `mounted`；改为传 thunk，在 `run` 内捕获。

### 验证
- `npm run typecheck`（vue-tsc + check-locales）通过；`npm run build` 通过。
- mock 回归（浏览器）：首页 → 新建会话 → 示例 → 出发地/追问/冲突 → 行程卡片 → 行程页 → 导出（单次点击单次下载、抽屉关闭）→ 对照卡 → 分享（复制/换发/撤销/分享页）→ 我的/行程列表；无运行时错误。
- th-TH 提示条（浏览器实测）：行程页、对话页、分享页、离线页（有快照时）顶部均出现持久提示条；对照卡页 `/itinerary/:id/local-card` 无提示条（设计例外）；首页显示应用级 `th-notice`，内容路由不重复。
- 真实后端（本地真实后端代码 + SQLite 测试替身，无 PG/Redis/DeepSeek/高德，且绕过两个 P0，**非生产栈**）：登录、会话 SSE 两轮事件序列（与契约一致，plan 先于 done）、行程页、导出、分享、离线快照、replan（unlock_day 成功）、后台、th-TH 提示条、后端不可达横幅、SSE 路径 401 刷新重试，均通过。
- **未验证**：`locale`/`conflict` 事件在真实后端的触发；生产栈（PG/Redis/LLM/高德）行为。详见 `docs/前后端联调交接说明.md` §3/§8。

### 后端缺陷（只记录，未改后端）
- 见 `docs/前后端联调交接说明.md` §5（含本轮新实测的 replan 业务态 `INFEASIBLE` 被映射为 HTTP 500）。

## 2026-12-05 · 后端 M8：安全与配额修复

### 修复（代码审查发现的 9 项）
- **P0 refresh token 可吊销**：登录/注册签发时把 jti 写入新增列 `users.refresh_jti`（迁移 `0002_users_refresh_jti`）；
  `/auth/refresh` 只接受与库中 jti 一致的 token；`/auth/logout` 清空该列即吊销。每个账号同一时间只有一个有效 refresh token。
- **P0 每日配额时区绕过**：新增 `app/core/clock.py`，"每日"统一按项目时区 Asia/Shanghai，日键与 Redis TTL 同一口径
  （原先日键用本地日期、TTL 按 UTC 零点，北京时间 08:00 会被重置）；进程内降级计数换日清空。
- **P0 高德日预算多 worker 失效**：计数由进程内变量改为 Redis（`quota.daily_incr`，键 `amap:calls:<日期>`）；
  Redis 连接失败不再缓存到进程结束（否则各 worker 各算各的），恢复后回灌降级期间的计数。
- **P1 分享链接可撤销**：新增 `GET/POST/DELETE /itineraries/{id}/share`（查看状态 / 换发令牌 / 撤销）；
  `share.py` 说明改为实际语义（返回当前 `plan_json`，实时联动，不是快照）。
- **P1 APP_SECRET 占位符**：生产环境（`APP_ENV` 未设或为 `prod`）检测到占位符拒绝启动；非生产告警。
- **P1 演示账号弱口令**：`seed.py` 不再内置弱口令，口令读 `SEED_*_PASSWORD`，未设置则随机生成并在生成处输出一次；
  显式设置的弱口令会被拒绝。种子邮箱改为文档约定的 `*@demo.zhiyou`（旧裸用户名过不了登录接口的 `EmailStr` 校验）。
- **P1 时区混用**：FSM、服务层、事实台账、后台的"今天"以及路径缓存时段分桶统一走项目时区。
- **P2 鉴权依赖裸 except**：`get_owner` 只兜令牌解码异常，数据库异常向上抛；
  顺带修复过期/伪造令牌返回 500 的问题（现为 401 `AUTH_INVALID` / `GUEST_INVALID`）。
- **P2 500 无日志**：未处理异常写结构化日志，`request_id` 与错误信封、`X-Request-ID` 一致；不记异常消息与请求内容。

### 测试
- 新增 `tests/test_m8_refresh_revocation.py`、`test_m8_daily_quota.py`、`test_m8_hardening.py`（桩在 `tests/m8_fakes.py`），
  全量 **198 passed, 2 skipped**。
- 反向验证：这批新用例在修复前的代码上 66 失败 / 22 通过（通过项为 `clock.py` 自身单测与"行为不变"回归守卫）。
- `tests/test_smoke.py`：邮箱域由 `.test` 改为 `example.com`——`.test` 与 `.local` 同为 RFC 6761 保留域，会被 `EmailStr` 判 422。

### 未验证
- 迁移 `0002` 只离线渲染了 SQL，未在真实 PostgreSQL 执行；Redis 共享计数、refresh 吊销落库、容器内拒绝启动均未在真实环境跑通。
- 详见 `docs/HANDOFF_2026-12-05_后端与智能体.md` 第 5 节。

## 2026-12-05 · 前端：深蓝底文字统一为白色

### 变更
- `web/src/styles/base.css`：`.btn--primary`、`.btn--seal`、`.van-button--primary`、`--van-button-primary-color` 四处蓝底黑字改为白字（`var(--text-inverse)`）。
- `web/src/components/ChatWindow.vue`：用户消息气泡 `.cw__user`、发送按钮 `.cw__send` 改白字。
- `web/src/views/LocalCardView.vue`：导出按钮 `.lc__export` 改白字。
- 原因：蓝底（`#1467e6`）配深墨黑字（`#0a1722`）对比度约 3.55:1，低于 WCAG AA 4.5:1；配白字约 5.1:1，达标。此前全站蓝底文字有两套（白/黑）并存，不统一。
- 未改：浅蓝底（`.tag--info`/`.tag--jade` 等）与珊瑚橙印章（`.seal`/`.cite__seal`）保持深色字，符合对比度与视觉规范。

### 验证
- `npm run typecheck` 通过；`npm run build` 通过。

## 2026-12-05 · 后端 M2–M5 + 智能体落地

### 新增
- **后端计算内核接线**（阶段 1）：`app/facts/{ledger,search,translate}.py`（保守交集、票价分组、词法检索、译文数字守卫）、`app/integrations/amap.py`（路径缓存+配额守卫+估算降级）、`app/services/itinerary.py`（生成/重排/冲突两方案）、`app/schemas/`（请求响应契约）。
- **智能体编排**（阶段 2）：`app/agent/fsm.py`（状态机+规则抽取兜底）、`locale.py`（语种检测）、`tools/`（10 工具）、`prompts/`（模板+三阶段提示词）。
- **业务端点**（阶段 3）：`app/api/v1/chat.py`（会话 CRUD+SSE）、`share.py`（免登录分享）、`app/core/quota.py`（匿名护栏）；`itinerary.py`/`facts.py`/`admin.py` 补齐匿名/认领/快照/导出/对照卡/锁定/反馈/后台全量。
- **收口**（阶段 4）：`app/scheduler/main.py`（独立调度器）、`alembic/versions/0001_init_schema_*.py`（19 表 init 迁移）、19 条冒烟映射。
- **智能体落地模块**（M6）：`app/llm/`（适配层+fallback）、`agent/{runner,session_service,intent_router,memory,compression}.py`、`agent/tools/scope_guard.py`。
- **接线验证**（M7）：`tests/test_m7_wiring.py`（5 项）防"只建不接"。
- **交接文档**：根 `README.md`、`docs/HANDOFF_2026-12-05_后端与智能体.md`、前后端联调/真实环境验证/部署运维/数据字典/种子导入/环境变量说明、`docs/plan/M5~M7_*.md`。

### 变更
- `requirements.txt`：修正 `ortools==9.14.6204`→`9.14.6206`（PyPI 无该版本）；补 `email-validator==2.2.0`；新增 `pytest-asyncio`。
- `app/models/__init__.py`：`conversations` 补 `slots/ask_round/guest_id/session_generation/session_state_version/active_state` 列；`user_id` 改为可空以支持匿名会话（`ck_conv_owner` 保证归属）。
- `app/solver/model.py`：适配 OR-Tools 9.14（`RoutingIndexManager` 新签名、`GetDimensionOrDie`）；新增路径矩阵与放宽参数；修复 `split_days` 的 `placed` 未绑定 bug。
- `app/validator/checker.py`：扩展时间窗/预算/锁定/餐窗/引用独立重算。
- `app/core/config.py`：补智能体/压缩/记忆/多渠道配置项。
- `app/core/errors.py`：补 `SESSION_STATE_CONFLICT`。
- `deploy/docker-compose.yml`：scheduler 由占位 sleep 改为 `python -m app.scheduler.main`。
- `deploy/.env.example`：补智能体全部配置项。
- `tests/test_smoke.py`：DB 依赖用例加 skip 守卫（无 PG 时如实跳过）；修正 `.local` 保留域邮箱为 `.test`（M8 更正：`.test` 同为保留域，已改为 `example.com`）。

### 测试
- `server/tests/` 共 **110 passed, 2 skipped**（纯逻辑；2 项 skip 因本机无 PostgreSQL，已如实标注未验证）。
- 应用启动正常（50 条路由）。
- **未验证**：真实 PG/Redis/DeepSeek key/高德 key、并发压测、云部署、前端联调（见 `docs/真实环境验证交接记录.md`）。

## 2026-11-25 · 前端与项目初始化（历史）

- `2c308c8` 补齐后端服务、前端完整页面与设计资产。
- `5110531` H5 前端完整实现（Vue3+Vant4+四语+SSE mock 引擎+离线+后台）。
- `1af487d` 归档设计文档 v1.0、OpenAPI 契约、三轮评审与阳朔点位溯源资料。

> 更早记录见 git log。本文件只记录对交接有意义的关键变更，不逐条罗列每次编辑。
