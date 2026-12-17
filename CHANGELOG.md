# CHANGELOG

> 按时间倒序记录**实际发生**的变更；未验证项不写成"已完成验收"。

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
