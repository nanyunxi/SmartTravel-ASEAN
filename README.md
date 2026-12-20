# 智游东盟 · SmartTravel ASEAN（H5）

面向东盟入境游客的桂林—阳朔行程智能体。用户多为境外用户，常处弱网/离线，语言非中文。
核心链路：**选来源与偏好 → AI 对话生成行程 → 时间轴/日程查看与调整 → 中文对照卡 → 分享 / 离线**。

模式：Operate（访客可先体验，登录后保存与同步）。语言：`zh-CN / en / vi-VN / th-TH` 四语。

## 技术栈

| 层 | 技术 |
|---|---|
| 前端 | Vue 3 + TypeScript + Vite、Vant 4、Pinia、vue-i18n 9；本地打包、无 CDN、前端不持任何 key |
| 后端 | Python 3.11 + FastAPI + SQLAlchemy 2.0 + Alembic + PostgreSQL + Redis |
| 求解 | OR-Tools 9.14（两阶段 Routing：分日聚类 → 每日时间窗/步行/预算 → 全局复核） |
| 模型 | OpenAI 兼容协议（`llm/agent.py`，pydantic-ai Agent）；默认 DeepSeek，改 `DEEPSEEK_BASE_URL/MODEL/KEY` 即可换智谱 GLM 等厂商，无需改代码 |
| 部署 | Docker Compose（nginx / api / scheduler / pg / redis 五容器） |

## 智能体架构（双轨 → 单一 Agent 主控）

对话理解已从「FSM 主控 + 问答旁路」重构为 **单一 LangGraph 对话 Agent 主控 + 确定性规划服务**：

```
用户消息 ──▶ 单一 LangGraph 对话 Agent（dialogue_graph.py，独占对话状态）
              │  · 意图理解 / 追问 / 纠正 / 指代消解 / 多语
              │  · ReAct 循环自主选择工具
              ├─ 结构化 PlanningBrief ──▶ 确定性规划服务（services/planning.py）
              │                              solve() / validate() / plan()（无状态、可并发）
              └─ 只读工具集（qa_tools 事实/天气/推荐/检索 + entry_guide 入境游）
                                        │
                                        ▼
                          SSE 适配层（sse_adapter.py）──▶ 前端（11 种事件不变）
```

- **对话状态只有一份**，全部在 Agent 的 graph state（`DialogueRuntime`）；规划服务是纯函数，不读写会话状态。
- **铁律靠架构隔离**：LLM 只能通过工具拿到数字，规划交接只走强约束的 `PlanningBrief`（`schemas/brief.py`）。
- **灰度开关 `AGENT_V2`**：默认 `false` 走旧 FSM（行为完全不变，可一键回滚）；`true` 走新链路。
  编排入口统一在 `agent/dispatcher.py`，前端零改动（11 种 SSE 事件契约不变）。
- 多语：`agent/glossary.py` 按 `zh-CN / en / vi-VN / th-TH` 维护签证/支付/交通/应急/货币术语，
  `agent/entry_guide.py` 提供带出处与查询时点的入境游实时信息工具。

视觉世界：海盐青蓝 `#0C6E75`、浅档 `#2FA4B0`、珊瑚橙 `#FF7A59`（仅 logo 描边与小面积印章）、冷白底 `#F8FAF9`、正文 `#14313A`、次要文字 `#5C6C68`、警告 `#C97B2E`、危险 `#C0453C`、成功 `#1F9D74`；圆角 16、轻阴影、卡片间距 12。

## 目录结构

```
SmartTravel-ASEAN/
├─ server/                    # 后端（FastAPI）
│  ├─ app/
│  │  ├─ main.py              # 应用组装、路由注册、错误信封
│  │  ├─ core/                # config / db(连接池) / errors / logging / security / quota / ratelimit
│  │  ├─ api/v1/             # auth / chat / itinerary / facts / admin / share / meta
│  │  ├─ agent/              # 智能体：dialogue_graph(主控) / dispatcher(灰度) / sse_adapter
│  │  │                      #        fsm(旧轨) / slot_extraction(规则抽取) / slot_parsing(数字日期时刻)
│  │  │                      #        slot_policy / clarify_policy(依赖追问) / qa_graph / qa_router / qa_tools
│  │  │                      #        memory / memory_tools / memory_suggest / prep_check(准备清单验收)
│  │  │                      #        confirm_gate(写操作闸门) / context_builder / entry_guide / glossary
│  │  │                      #        runner / session_service / intent_router / locale / tools(+scope_guard)
│  │  ├─ llm/                # agent.py：唯一 LLM 出口（OpenAI 兼容，pydantic-ai，含熔断/并发）
│  │  ├─ solver/             # model / params / pool / replan（确定性求解）
│  │  ├─ validator/          # checker（13 条规则）/ time_chain / verdict / repair
│  │  ├─ facts/             # ledger / search / vector(向量召回) / translate(译文+数字守卫)
│  │  │                      # translation_eval_prompts + translation_eval（翻译质量评测）
│  │  ├─ integrations/       # deepseek / amap / web_search / weather（密钥只从环境变量读）
│  │  ├─ services/          # itinerary/{build,replan,conflict,present} / chat / planning / recommend / lodging
│  │  ├─ models/            # SQLAlchemy 全表（19 张）
│  │  └─ schemas/          # 请求/响应契约：slots / brief / itinerary / admin（与 OpenAPI、前端 types 对齐）
│  ├─ alembic/               # 迁移 0001~0007（0006 POI 标注字段 / 0007 热路径索引）
│  ├─ data/                  # pois_v1.csv / facts_v1.csv / eval/（种子与评测数据）
│  ├─ scripts/               # 运维与验收脚本（见下方「验收脚本」）
│  ├─ tests/                # 99 个测试文件
│  ├─ requirements.txt
│  └─ pytest.ini
├─ web/                       # 前端（Vue3 H5，含 mock 引擎，可切真实后端）
├─ deploy/                    # docker-compose.yml / nginx.conf / .env.example
└─ docs/                     # 设计、评审、计划、交接文档（见下方文档索引）
```

## 快速开始

### 后端

```bash
cd server
python -m venv .venv
# Windows
.venv\Scripts\python -m pip install -r requirements.txt
# Linux/macOS
# .venv/bin/pip install -r requirements.txt

# 配置环境变量（参考 deploy/.env.example）
#  必填：APP_SECRET、DATABASE_URL、REDIS_URL
#  注意：APP_ENV 未设置即按生产对待，APP_SECRET 为占位符（如 .env.example 的模板值）会拒绝启动
#  可选：DEEPSEEK_API_KEY、AMAP_KEY、智能体与压缩相关项、SEED_*_PASSWORD（演示账号口令）

# 建库 + 种子
alembic upgrade head
python -c "from app.core.db import get_engine; from app.models import Base; from app.core.seed import seed_users; from sqlalchemy.orm import Session; Base.metadata.create_all(get_engine()); s=Session(get_engine()); seed_users(s); s.commit()"

# 启动
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
# 调度器（独立进程，记忆整理 + 7 天清理，replicas=1）
python -m app.scheduler.main
```

演示账号（`seed.py`，已存在的账号跳过）：`admin@demo.zhiyou`（admin）、`user@demo.zhiyou`（user）、`user_en@demo.zhiyou`（user）。**没有内置缺省密码**：分别读环境变量 `SEED_ADMIN_PASSWORD` / `SEED_USER_PASSWORD` / `SEED_USER_EN_PASSWORD`；未设置时生成随机密码，并在种子命令输出中**只显示一次**，请立即保存。

### 前端

```bash
cd web
npm install
npm run dev        # http://127.0.0.1:5173
npm run typecheck
npm run build
```

前端默认走本地 mock（`web/src/api/mock/`）；设 `VITE_USE_MOCK=false` 时**整个 H5 走真实后端**（唯一请求核 `web/src/api/http.ts`），不再有模块走 mock。后端无 CORS，开发时需在 `web/.env.local` 同时设 `VITE_API_PROXY=http://127.0.0.1:8000` 把 `/api` 同源代理到后端；详情见 `docs/前后端联调交接说明.md` §1。`VITE_USE_MOCK` 缺省 / `true` 保持 mock，mock 行为零回归。

### 一键部署

```bash
cd deploy
cp .env.example .env   # 填真实值
docker compose up -d   # 五容器；镜像需在本地/CI 构建后推送，云上只 pull（不在 2C2G 上构建）
```

## 测试

```bash
cd server
# 必须先指定数据库地址（见下方「必设环境变量」），否则部分用例连错端口而失败
$env:DATABASE_URL="postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou"
.venv\Scripts\python -m pytest tests/ -q --ignore=tests/test_home_entries_db.py
```

### 必设环境变量（跑测试前）

```powershell
$env:DATABASE_URL = "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou"
$env:APP_SECRET   = "dev-only-secret-change-me-1234567890"
$env:REDIS_URL    = "redis://localhost:6379/0"
```

> **为什么必须设**：`tests/test_feedback_calibration.py` 在模块顶层读
> `os.environ["DATABASE_URL"]`。不设时它会退到默认 `localhost:5432`，
> 而本机嵌入式 PG 在 **54735**——表现为 4 条用例报
> `connection to server at "127.0.0.1", port 5432 failed`。
> **这是环境配置问题，不是代码缺陷**：设对 `DATABASE_URL` 后全绿（1037 passed）。
> 若你的 PG 在 5432，改上面的端口即可。

### 基线

- 纯逻辑（求解器、校验器、台账、模板、FSM、护栏、调度器、智能体落地模块、M8 安全与配额修复、重构后的规划服务/对话 Agent/SSE 适配层、行程可靠性时间链/修复器、结构化记忆/追问闸门/确认闸门/翻译评测）不依赖 PG/Redis，全部单测覆盖。
- 当前基线 **1404 passed / 0 failed**（2026-12-20 实测，需按上方设好 `DATABASE_URL`；命令：`.venv\Scripts\python -m pytest tests/ -q --ignore=tests/test_home_entries_db.py`）。
- `test_home_entries_db.py` 的 6 条用例需真实 PostgreSQL 且需导入全量台账，本机无库时会失败，**不计入基线**；真实环境用 `server/README.md` 的 `dev_pg.py` 起库后跑全量。
- 依赖真实 PostgreSQL 的用例（如 `test_smoke.py` 的注册/导入）在无库时**自动跳过**，如实标注"未验证"，不伪造运行结果。
- **已知测试污染**：`tests/test_replan_relax_e2e.py` 会改写进程级 `Base.metadata` 的列类型
  （SQLite 适配），并在 teardown 还原。若新增用例也改 metadata，务必同样还原，
  否则会连带污染同进程内的其他用例（表现为"单独跑过、全量跑挂"）。

### 验收脚本（交付前必跑）

| 脚本 | 用途 |
|---|---|
| `scripts/preflight.py --base <url>` | **交付验收唯一入口**：环境依赖 / 数据库 / 服务健康 / 容量 / 功能冒烟（25 项） |
| `scripts/verify_fresh_migration.py` | 干净环境从零建库验证（建空库→迁移→比对 schema→删库） |
| `scripts/check_schema_drift.py` | 库与模型的双向 diff（已有库升级前先跑） |
| `scripts/verify_business_matrix.py` | 34 项业务矩阵（认证/规划/问答/追问/边界/多语种） |
| `scripts/verify_remaining_endpoints.py` | 29 项剩余端点（refresh/logout/会话/replan/管理端） |
| `scripts/verify_jsonb_persistence.py` | 会话保留键是否真落库（JSONB 原地修改问题的运行时验证） |
| `scripts/load_test.py` | 并发压测 / 长跑（p50/p95/延迟漂移/串话检测） |
| `scripts/check_scale.py` | 数据量体检（表规模/查询耗时/索引覆盖/全扫检测） |
| `scripts/eval_translation.py` | 翻译质量评测（裁判自检 / 批量评测 / A-B 对比） |
| `scripts/eval_external_coverage.py` | 用 20 条人工审核行程评测校验规则覆盖率 |

### 本地联调（无 PG/Redis/DeepSeek/高德）

本机没有 PG/Redis/LLM/高德 key 时，可用仓库内的 SQLite + 测试替身启动器跑**真实后端代码**做前后端联调：

```bash
# 终端 1：本地真实后端（http://127.0.0.1:8000），注意非生产栈
PATCH_TEARDOWN=1 server/.venv/Scripts/python.exe web/scripts/real_backend.py
# 终端 2：前端 HTTP 模式
cd web && VITE_USE_MOCK=false VITE_API_PROXY=http://127.0.0.1:8000 npm run dev
```

`web/scripts/real_backend.py`（被 gitignore）用 SQLite(WAL) 代替 PG、无 Redis/LLM/高德走降级路径，此前为绕过两个 P0 打的补丁已随缺陷修复移除，现在**直接跑仓库真实代码**。联调口径与结果见 `docs/前后端联调交接说明.md` §8：**不是生产栈**，不能替代真实 PG/Redis/LLM/高德验证。

## 核心设计原则（六条铁律，写进代码评审）

1. **求解与校验永不经过 LLM**：任何进入 `plan_json` 的时间、价格、时长、顺序，必须由求解器或数据库产生。
2. **LLM 不产出数字**：解释文本中的数字由模板槽位从 `plan_json`/`facts[]` 注入，不经模型生成。
3. **无出处不输出**：数值断言在台账找不到对应表述时，替换为"暂无公开依据，建议现场确认"。
4. **校验器独立重算**：不复用求解器中间结果，逐项重算（时间链、时间窗、步行、预算、引用）。
5. **所有外部调用必须可降级**：LLM/高德/Redis/求解池缺失或超时均有降级路径（见 `docs/design/设计文档_智游东盟_H5_v1.0.md` §13）。
6. **译文只译措辞，不改数字**：译文数字与中文原文逐一比对，不一致即回退原文并标"译文待校对"。

补充（双轨各自的白名单，目的相同——杜绝"模型自己排行程、自己报价格"）：
- 旧 FSM 轨（`AGENT_V2=false`）：模型仅可调 `search_facts` / `get_poi`，求解/校验/渲染由编排器在确定性阶段调用。
- 新 Agent 轨（`AGENT_V2=true`）：模型可调 8 个**只读**事实/推荐工具（`fact_hours/ticket/taboo/transfer`、`weather`、`recommend_pois`、`poi_search`、`web_search`）与 `entry_guide` 入境游工具；**规划数字一律走无状态的确定性规划服务**（`services/planning.py`），工具调用有次数上限、失败返回空不编造。求解/校验始终不经 LLM。

## 环境变量

完整清单见 `deploy/.env.example`。关键项：

| 变量 | 说明 |
|---|---|
| `APP_SECRET` / `DATABASE_URL` / `REDIS_URL` | **必填**，缺失启动即失败；生产环境（`APP_ENV` 未设或为 `prod`）下 `APP_SECRET` 为占位符同样拒绝启动 |
| `SEED_ADMIN_PASSWORD` / `SEED_USER_PASSWORD` / `SEED_USER_EN_PASSWORD` | 演示账号口令（可选；留空则随机生成并打印一次） |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` | 模型接入（密钥只从环境变量读，绝不进浏览器） |
| `AMAP_KEY` / `AMAP_DAILY_BUDGET` | 高德地图（配额守卫，缺失走估算降级） |
| `AGENT_V2` | 架构灰度开关：`true` 走单一 LangGraph 对话 Agent 新链路，`false`（默认）走旧 FSM，可一键回滚 |
| `TRAVEL_AGENT_*` / `TRAVEL_CONTEXT_COMPRESSION_*` / `TRAVEL_MEMORY_*` | 智能体执行预算、摘要压缩、记忆（见 §17.1） |
| `ANON_*` | 匿名试用护栏（每设备 10 次/日、每 IP 30 次/日、全局 200 次 LLM/日）；"每日"按项目时区 Asia/Shanghai 换日，计数落 Redis |

## 文档索引

### 先读这三份

| 文档 | 内容 |
|---|---|
| `docs/架构导航.md` | **下一位开发者/智能体的入口**：目录地图、对话链路图、改代码前必读的 6 个坑、定位表 |
| `docs/design/设计文档_智游东盟_H5_v1.0.md` | **主设计文档**：架构、求解器、校验器、错误码、部署、验收（业务契约真源） |
| `docs/design/openapi_智游东盟_v1.0.yaml` | **接口契约**（后端与前端共同遵守） |

### 交付与验收

| 文档 | 内容 |
|---|---|
| `docs/预发验收指南.md` | 预发环境怎么跑验收（preflight / 压测 / 干净建库） |
| `docs/交付验证报告_2026-12-20.md` | 并发 / 长跑 / 数据量增长 / 端点覆盖的实测报告 |
| `docs/翻译质量评测使用说明.md` | 东盟本地化译文质量评测（GEMBA-MQM + 文化适配 + 三条纪律） |
| `docs/真实环境验证交接记录.md` | PG/Redis/LLM/高德/压测补验后的状态更新处（未验证项唯一记录处） |
| `docs/部署运维手册.md` | 2C2G swap、容器内存上限、健康检查、日志、SSE 部署、镜像构建发布 |

### 数据与评测

| 文档 | 内容 |
|---|---|
| `docs/数据库数据字典.md` | 19 表的字段/约束/索引与 ER 图（由 ORM 生成） |
| `docs/种子数据导入说明.md` | POI/事实台账 CSV 导入路径与校验规则 |
| `docs/RAG数据集交付说明_切分与索引_2026-12-20.md` | RAG 数据集切分口径与索引构建 |
| `docs/RAG向量索引_实施记录_2026-12-19.md` | 向量召回两段式实现与降级 |
| `docs/RAG数据采集提示词_2026-12-18.md` | 事实台账采集提示词 |

### 设计与实施记录

| 文档 | 内容 |
|---|---|
| `docs/智能体落地设计_按蓝图实现.md` | 智能体落地设计（架构、工作流、约束、记忆、提示词） |
| `docs/行程可靠性改造_实施报告_2026-12-17.md` | 时间链计算器 / Verdict 状态机 / 修复器（含未做项） |
| `docs/浏览器抽象测试问题记录_2026-12-17.md` | 19 个提问角度的 SSE 抽象测试：数据层根因与 P0–P3 问题清单 |
| `docs/前后端联调交接说明.md` | mock → 真实后端切换与 SSE 契约核对 |
| `docs/环境变量逐项说明.md` | 所有环境变量的逐项含义与默认值 |
| `docs/HANDOFF_2026-12-05_后端与智能体.md` | 后端+智能体交接（历史进度与待办） |
| `docs/HANDOFF_2026-11-25.md` | 前端交接（页面、SSE 事件、mock 落点） |
| `docs/后端开发报告_阶段1-4_2026-12-05.md` | 后端 M2–M5 四阶段开发报告 |
| `docs/审计报告_仓库资产与敏感信息_2026-12-04.md` | 仓库资产与敏感信息审计 |
| `docs/design/multi-step-qa-track.md` | 多步事实问答链路追踪与修复记录 |
| `docs/plan/M1~M4_*.md` | 四个里程碑的计划与验收项 |
| `docs/plan/M5_收口.md`、`M6_智能体落地.md`、`M7_接线验证.md` | 后续阶段计划与接线验证约定 |
| `CHANGELOG.md` | 变更记录（按实际发生，未验证项不写成已验收） |
| `server/README.md` | 后端环境、PG/Redis 本地起法、真实 LLM 验证、mypy/CI 基线 |
| `deploy/README.md` | Docker 镜像构建、部署步骤与已修复的部署缺陷 |

> 业务口径冲突时以设计文档为准；落地架构、会话机制、约束工程化、系统提示词以智能体落地设计为准。

## 约束

- Vue 3 + TS + Vite、Vant 4、Pinia、vue-i18n 9；本地打包、无 CDN、前端不持任何 key。
- 镜像不在云上构建（`ortools` 与 `vite build` 在 2C2G 上会 OOM），构建在本地或 CI 完成后推镜像，云上只 pull。
- 密钥只从后端环境变量读取，不进代码、不进浏览器。
