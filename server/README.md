# 智游东盟 后端（server/）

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
要跑完整 359 项，按下面把两个服务起来。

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

### 一次跑完整套

```powershell
$env:APP_SECRET   = "dev-secret-for-local-testing-32bytes"
$env:DATABASE_URL = (python scripts/dev_pg.py url)
$env:REDIS_URL    = "redis://localhost:6379/0"
python -m pytest tests -q
```

实测：**359 passed, 0 skipped**（PG + Redis 均可用）。
无 PG/Redis 时：**351 passed, 8 skipped**，无失败。

## 测试

```bash
python -m pytest tests -q
```

## Lint

```bash
ruff check app tests    # 配置见 ruff.toml（line-length=110，select E/F/W/I）
```

实测：**app 与 tests 均 All checks passed**（0 error）。

## mypy 基线（FIX-15）

不强制全量通过，仅记录基线以便后续收敛：

```bash
mypy --ignore-missing-imports app
```

> 当前基线：**未采集**。执行环境无法安装 mypy（`files.pythonhosted.org` DNS 不可达，
> 离线 wheel 缓存中亦无 mypy）。待网络可用后执行上述命令并把错误数记在此处。
> 已知影响面：SQLAlchemy 2.0 `Mapped[...]` 声明式模型与 `Session.query()` 旧式 API
> 混用，预计会有较多 `attr-defined` / `union-attr` 噪声，属预期。

## 代码风格约定

- 行宽 110；import 分组为 标准库 / 第三方 / 项目内。
- `app/agent/` 下禁止在事件循环里做同步 DB/求解重活，统一 `anyio.to_thread.run_sync`。
- LLM 调用唯一出口是 `app/llm/agent.py`（`complete()` 与 `run_extract()`），
  不要在别处直接构造模型客户端——否则会绕过熔断与并发信号量。
