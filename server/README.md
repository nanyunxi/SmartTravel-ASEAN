# 智游东盟 后端（server/）

[![Backend CI](https://github.com/nanyunxi/SmartTravel-ASEAN/actions/workflows/backend.yml/badge.svg)](https://github.com/nanyunxi/SmartTravel-ASEAN/actions/workflows/backend.yml)

## 环境准备

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt -r requirements-dev.txt
```

运行时依赖在 `requirements.txt`，测试/lint 依赖在 `requirements-dev.txt`
（`pytest`、`pytest-asyncio`、`ruff`、`mypy`）。只装前者无法跑测试。

## 本地测试依赖（PostgreSQL / Redis）

默认不配任何服务也能跑：依赖 PG/Redis 的用例会自动跳过（不伪造结果）。
当前无外部服务基线为 **966 passed / 6 skipped**；要连 PG/Redis 跑全量，按下面把两个服务起来。

### PostgreSQL（无需管理员权限、无需 Docker）

用 `pgserver` 自带的二进制，数据落在 `server/.devpg/`（已 gitignore）：

```powershell
pip install pgserver                       # 仅首次
python scripts/dev_pg.py up                # 启动 + 建库 + 建表（幂等）
# 输出最后一行即连接串，例如：
# postgresql+psycopg://postgres:@127.0.0.1:51305/zhiyou

$env:DATABASE_URL = (python scripts/dev_pg.py url)
python scripts/dev_pg.py down              # 停止
```

> **已知限制**：`pgserver` 的精简发行版不含 `pg_trgm` 扩展，因此
> `ix_poi_name_trgm`（`name_zh` 的 GIN trgm 索引）无法创建，`dev_pg.py` 会跳过它并打印提示。
> 该索引只影响中文名模糊检索性能，不影响功能与任何断言语义。
> 需要完全一致的表结构时，请用官方 PostgreSQL 16 发行版（含 contrib）。

### Redis（Windows）

```powershell
winget install --id Redis.Redis            # 装为 Windows 服务，监听 6379
redis-cli ping                             # 期望 PONG
$env:REDIS_URL = "redis://localhost:6379/0"
```

未装 Redis 时 `kv` 走进程内降级，`/api/v1/health` 返回 `{"status":"degraded","redis":false}`；
装上后返回 `{"status":"ok","pg":true,"redis":true}`。

### 本地用智谱 GLM 跑真实 LLM 验证（FIX-23）

项目默认走 DeepSeek，但 LLM 出口是 **OpenAI 兼容协议**，换成任意兼容厂商**不需要改代码**，
只改三个环境变量即可。

**为什么变量名还叫 `DEEPSEEK_*`**：`app/core/config.py` 用它们构造 `OpenAIProvider`
（pydantic-ai 的 OpenAI 兼容 provider），与厂商无关。

#### 配置步骤

```powershell
cd server

# 1) 从模板创建本地配置（.env.local 已被 .gitignore 忽略，不会入库）
Copy-Item .env.local.example .env.local

# 2) 编辑 .env.local，填入你的 key
#    DEEPSEEK_BASE_URL=https://open.bigmodel.cn/api/paas/v4
#    DEEPSEEK_MODEL=glm-4-flash
#    DEEPSEEK_API_KEY=<你的智谱 key>
```

> `server/.env` 与 `server/.env.local` 会在 `app.core.config` 导入时自动加载，
> **且不会覆盖已存在的环境变量**——所以 `$env:DEEPSEEK_API_KEY=...` 这类临时覆盖仍然优先。

#### 跑验证

```powershell
$env:DATABASE_URL = (python scripts/dev_pg.py url)
$env:REDIS_URL    = "redis://localhost:6379/0"
$env:APP_SECRET   = "dev-secret-for-local-testing-32bytes"

python scripts/verify_extract_llm.py --fallback
```

退出码 0 = 全部通过，1 = 有失败（打印完整异常与原始响应）。

#### 当前实测结论（2026-12-09，`glm-4-flash`）

**修正提示词后 `run_extract()` 5/5 通过（退出码 0）。** 完整记录见
[`docs/design/FIX-23_真实LLM链路验证记录.md`](../docs/design/FIX-23_真实LLM链路验证记录.md)。

**根因是提示词，不是模型能力**：

- 原 `EXTRACT_PROMPT`（298 字符）只罗列槽位内部字段，**没提 `ExtractOut` 要求的 `slots` 外层包装**，
  模型自然输出扁平结构 → 校验失败；
- 仅补一句"要包在 slots 里"仍失败；**加上完整示例 JSON 才稳定通过**；
- 模型还会用 `null` 表示"未识别"，但 `days`/`rhythm`/`party`/`diet` 等字段不接受 null，
  必须在提示词里点名禁用；
- 修正前模型会**编造 `start_date`**（同一句话术多次运行得到 2023-01-01 / 2026-12-10 等），
  已通过"start_date 禁止编造 + 示例用 null"修掉。

另：`glm-4-air` / `glm-4-plus` 均返回 `429 余额不足`（错误码 1113），是**配额限制**，
不能据此判断模型能力。

> 补充：`app/agent/prompts/extract.txt`（6200+ 字符，含角色边界与四阶段流程）
> 此前**从未被使用**——`build_extract_agent()` 用的是 `schema.py` 里 1335 字符的精简版。
> 现已接入完整版（并修掉它与 `ExtractOut` 的 5 处契约冲突、加了"最高优先级：只输出 JSON"
> 防止模型变回聊天机器人），`retries` 同时从 1 提到 2 以消除极短输入下的偶发抖动。
> A/B 数据与决策理由见 FIX-23 验证记录第七节。

#### 安全约定

- 真实 key **只能**写在 `.env.local` 或环境变量里，永远不要提交到仓库；
- 提交前用 `git check-ignore -v server/.env.local` 确认已被忽略；
- 不要把 key 写进代码、测试、文档或 PR 说明。

### 一次跑完整套

```powershell
$env:APP_SECRET   = "dev-secret-for-local-testing-32bytes"
$env:DATABASE_URL = (python scripts/dev_pg.py url)
$env:REDIS_URL    = "redis://localhost:6379/0"
python -m pytest tests -q
```

实测（2026-12-17）：**966 passed / 6 skipped**（`--ignore=tests/test_home_entries_db.py`）。
该文件的 6 条用例需真实 PG + 全量台账导入；本机无库时会失败，不计入基线。
PG/Redis 齐备并按 `docs/种子数据导入说明.md` 导入台账后可跑全量，CI 断言 0 skipped。

> 历史说明：FIX-19 新增的 5 条用例（`tests/test_fix19_sse_disconnect.py`）里有 4 条依赖 PG；
> 它们验证的是"客户端中途断开后，用户消息保住、assistant 残缺内容回滚"的真实运行时行为，
> 不能用源码守卫替代。当前 6 条 skip 以实际 pytest 输出为准，不按历史数字推断。

## 测试

```bash
python -m pytest tests -q
```

## Lint

```bash
ruff check app tests    # 配置见 ruff.toml（line-length=110，select E/F/W/I）
```

实测：**app 与 tests 均 All checks passed**（0 error）。

## mypy 基线（FIX-20，原 FIX-15）

**目标不是 0 错误，而是"新代码不得新增错误"。** 配置见 `mypy.ini`。

### 采集命令（可复制粘贴）

```bash
cd server
python -m mypy --ignore-missing-imports app
```

最后一行即基线。当前实测输出：

```
Success: no issues found in 63 source files
```

`python -m mypy app`（走 `mypy.ini`）输出与上面完全一致。

### 基线数字

| 项 | 值 |
|---|---|
| 采集时的原始错误数（未修任何代码） | **34 errors in 10 files** |
| 收敛后的错误数 | **0 errors in 63 source files** |
| 检查范围 | `app/`（63 个源文件） |

### 原始基线按错误码分布

```
16  arg-type
12  attr-defined
 2  call-overload
 1  var-annotated
 1  valid-type
 1  union-attr
 1  index
---
34  total
```

按文件：

```
10  app/api/v1/admin.py
 8  app/agent/fsm.py
 5  app/solver/model.py
 2  app/services/itinerary.py
 2  app/services/chat.py
 2  app/facts/ledger.py
 2  app/llm/agent.py
 1  app/main.py
 1  app/api/v1/itinerary.py
 1  app/api/v1/facts.py
```

### 关于"预期噪声"——实测与预期不符，需更正

FIX-15 当时的预期是"SQLAlchemy 2.0 `Mapped[...]` 与 `Session.query()` 混用会产生
大量 `attr-defined` / `union-attr`"。**实测不成立**：

- `app/models/__init__.py` 有 178 处 `Mapped[...]`、全仓 19 处 `.query(`，
  但**没有一条** mypy 错误来自这个组合。
- 那 12 个 `attr-defined` 的真正来源是手写的 `: object = Depends(get_admin)`
  / `: object = Depends(get_current_user)` 共 17 处标注——把依赖注入的返回值
  标成了 `object`，于是 `admin.id`、`user.id` 全部报"object 无此属性"。
  改成 `User` 后这 12 条一次性消失。
- 真正属于第三方类型限制的只有 2 条（`app/llm/agent.py` 的 pydantic-ai `Agent`
  重载匹配），已用行级 `# type: ignore` 精确豁免并注明原因。

其余 20 条是**真实的类型/空值缺陷**，已逐条修复，其中 4 条是会在运行时出问题的：

| 位置 | 缺陷 | 影响 |
|---|---|---|
| `solver/model.py` `travel_cb`/`walk_cb` | OR-Tools 用终点弧调用回调，`b` 为 `None`，而 `travel_minutes` 直接读 `b.id`/`b.lat` | 实测一次求解发生 199 次 `b=None` 调用；OR-Tools 会**吞掉**回调异常，表现为路径成本静默失真 |
| `facts/ledger.py` `citation_payload` | `src.url` 未判空（同行 `title`/`publisher` 都有 `if src else`） | 事实无来源时 500 |
| `agent/fsm.py` `_apply_choice_and_continue` | `int(value)` / `float(value)` 未判空 | `choice.value` 为 `null` 时 `TypeError` → 500 |
| `api/v1/admin.py` 导入 | `_parse_date(...)` 返回 `date \| None` 直接喂给 `datetime.combine` | 必填项缺失时 500（已在必填校验覆盖，属防御性） |

### 已知噪声与豁免

| 位置 | 豁免方式 | 原因 |
|---|---|---|
| `app/llm/agent.py` 两处 `Agent(...)` | 行级 `# type: ignore[arg-type]` / `[call-overload]` | pydantic-ai 的 `Agent` 是泛型且 `model` 形参是超长 `Literal` 联合；传入 `Any` 型 model 时 mypy 选不中重载。运行时正常（TestModel 与真实模型均验证过），属第三方重载签名限制。 |
| `app/main.py` `add_exception_handler(ApiError, ...)` | 行级 `# type: ignore[arg-type]` | Starlette 声明为 `Callable[[Request, Exception], ...]`，而 handler 精确收窄到 `ApiError`（运行时按注册类型分发，收窄是安全且是本意）。把签名改宽会丢失 `ApiError` 字段访问。 |

**没有使用任何 per-module ignore**：那会关掉整个模块的检查、连将来真实的新错误也吞掉；
行级 ignore 只豁免已知的那一行。新增 per-module ignore 必须在 `mypy.ini` 里写明原因。

### 配置要点（`mypy.ini`）

- `files = app`：只查 `app/`，排除 `alembic/versions` 与 `tests`；
- `disallow_untyped_defs = False`：渐进式，不要求一次全注解；
- `check_untyped_defs = True`：但**有注解的函数体必须检查**——本次 34 个错误全靠这条暴露；
- `ignore_missing_imports = True`：第三方无存根时不报错；
- 配置文件**必须保持纯 ASCII**：Windows 下 mypy 用平台默认编码（GBK）读取，中文注释会导致
  `UnicodeDecodeError` 而完全无法加载配置。

### CI 用法

CI 里跑 `python -m mypy app`，失败即红。由于基线是 0，任何新增错误都会立刻被拦住。

## CI（FIX-21）

工作流：`.github/workflows/backend.yml`，触发条件为 push 到 `main` 与所有 PR（只监听 `server/**` 变更）。

### 流水线做什么

| 步骤 | 内容 | 失败即红 |
|---|---|---|
| 服务容器 | `postgres:16`（**自带 contrib，含 pg_trgm**）+ `redis:7` | — |
| 等就绪 | `pg_isready` / `redis-cli ping`，各 60 次 × 2s 超时 | ✅ |
| 校验 pg_trgm | 查 `pg_available_extensions`，不可用直接失败 | ✅ |
| 迁移 | `alembic upgrade head` | ✅ |
| 测试 | `pytest tests -q --junitxml=junit.xml` | ✅ |
| **0 skipped 断言** | `python scripts/check_junit_skipped.py junit.xml` | ✅ |
| Lint | `ruff check app tests` | ✅ |
| 类型检查 | `python -m mypy app`（基线 0，见下节） | ✅ |

### 为什么必须显式断言 0 skipped

本机无 PG/Redis 时会跳过依赖真实库/台账的用例（当前 **966 passed / 6 skipped**），这是设计的降级行为。
但 CI 里若沿用，一次 PG 配置错误就会让 4 条真实断开集成用例静默不跑，
CI 依然显示绿色——比没有 CI 更危险。所以 CI 解析 junit 的 `skipped` 属性，非 0 直接失败。

### 本地复现 CI

```powershell
cd server

# 1) 起本地服务并迁移（等价于 CI 的 services + alembic upgrade head）
python scripts/dev_pg.py up
$env:DATABASE_URL = (python scripts/dev_pg.py url)
$env:REDIS_URL    = "redis://localhost:6379/0"
$env:APP_SECRET   = "dev-secret-for-local-testing-32bytes"
alembic upgrade head

# 2) 逐条跑 CI 的四个检查
python -m pytest tests -q --junitxml=junit.xml
python scripts/check_junit_skipped.py junit.xml   # 期望 "OK: full suite ran, 0 skipped."
ruff check app tests                              # 期望 "All checks passed!"
python -m mypy app                                # 期望 "Success: no issues found"
```

> **注意**：迁移要用 `alembic` 可执行文件，**不是** `python -m alembic`
> （后者报 `No module named alembic.__main__`，已实测确认）。

### 本地与 CI 的环境差异

| 项 | 本地 | CI |
|---|---|---|
| PostgreSQL | `pgserver` 精简版，**无 pg_trgm**，跳过 `ix_poi_name_trgm` | `postgres:16` 官方镜像，**有 pg_trgm**，索引全建 |
| 索引数 | 16 | 17 |
| 测试跳过 | 无服务时 6 项（`test_home_entries_db.py` 等） | 断言必须为 0 |

本地缺 pg_trgm 只影响 `name_zh` 模糊检索性能，不影响功能与断言；需要完全一致时用官方 PG 16
（见上文「已知限制」）。

## 代码风格约定

- 行宽 110；import 分组为 标准库 / 第三方 / 项目内。
- `app/agent/` 下禁止在事件循环里做同步 DB/求解重活，统一 `anyio.to_thread.run_sync`。
- LLM 调用唯一出口是 `app/llm/agent.py`（`complete()` 与 `run_extract()`），
  不要在别处直接构造模型客户端——否则会绕过熔断与并发信号量。
