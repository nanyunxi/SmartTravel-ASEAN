# CHANGELOG

> 按时间倒序记录**实际发生**的变更；未验证项不写成"已完成验收"。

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
