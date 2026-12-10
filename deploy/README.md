# 部署说明（Docker Compose）

> 配套设计文档 §14.2。本文件记录**实际可执行**的步骤与本次修复的部署缺陷。
> 环境：单机 2C2G，5 容器（nginx / api / scheduler / pg / redis）。

## 1. 构建（本地或 CI，不在 2C2G 上做）

```bash
# 后端镜像
docker buildx build --platform linux/amd64 -t <registry>/zhiyou-api:v1 ./server

# 前端镜像（可选：也可以只构建 dist 让 nginx 挂载，见第 3 节）
docker buildx build --platform linux/amd64 -t <registry>/zhiyou-web:v1 ./web

docker push <registry>/zhiyou-api:v1
```

## 2. 配置

```bash
cd deploy
cp .env.example .env
```

**必须改的项**（不改会启动失败或行为错误）：

| 变量 | 说明 |
|---|---|
| `APP_SECRET` | 必须 32 字节随机值，占位符在 `APP_ENV=prod` 时拒绝启动 |
| `PG_PASSWORD` | 必填，compose 用 `${PG_PASSWORD:?err}` 引用，缺失直接启动失败 |
| `DATABASE_URL` | 密码必须与 `PG_PASSWORD` 一致 |
| `DEEPSEEK_API_KEY` | 真实模型 key；占位符会导致抽取全部走规则兜底 |
| `APP_ENV` | 生产填 `prod`；非 prod 且 `CORS_ORIGINS` 为空时会放行 localhost:5173 |

生成随机值：

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"   # APP_SECRET
python -c "import secrets; print(secrets.token_urlsafe(24))"   # PG_PASSWORD
```

## 3. 启动

```bash
# 若用 nginx 直接挂载静态文件（默认方式），先构建前端产物：
cd ../web && npm ci && npm run build && cd ../deploy

docker compose -f docker-compose.yml up -d
docker compose -f docker-compose.yml ps        # 全部应为 healthy
```

**首次启动顺序**（由 healthcheck + depends_on 保证）：

```
pg/redis 健康 → api 启动
   └─ entrypoint: 等 PG → alembic upgrade head → 种子 → uvicorn
scheduler 启动（不跑迁移，避免与 api 抢 alembic 版本表）
nginx 等 api healthy 后才启动
```

迁移失败时 api 容器会**启动失败并退出非 0**，不会带着旧表结构对外服务。

## 4. 常用运维命令

```bash
# 查看日志（已配置轮转：10MB × 3）
docker compose -f docker-compose.yml logs -f api

# 只重跑种子（幂等，已存在则跳过）
docker compose -f docker-compose.yml exec api python -m app.core.seed

# 手动迁移
docker compose -f docker-compose.yml exec api alembic upgrade head

# 备份
docker compose -f docker-compose.yml exec pg pg_dump -U zy -Fc zhiyou > backup-$(date +%F).dump

# 健康检查（health 会探 PG/Redis；healthz 只探进程）
curl -s localhost/api/v1/health
```

## 5. 本次修复的部署缺陷

| # | 问题 | 影响 | 修复 |
|---|---|---|---|
| 1 | `Dockerfile` 用 `COPY . .` | **`server/.env.local` 里的真实 LLM key 会被打进镜像**；同时带入 `.venv`（454MB）、`.mypy_cache`（142MB）、`.devpg`（46MB） | 改为白名单 COPY + 新增 `.dockerignore` |
| 2 | 无 `.dockerignore` | 同上，且镜像体积约 650MB | 新增 `server/.dockerignore` |
| 3 | api 与 scheduler 共镜像但都要迁移 | 两容器同时跑 `alembic upgrade head`，抢版本表锁 | 新增 `scripts/entrypoint.py --role`，迁移只在 api 侧 |
| 4 | 设计文档要求"首次启动自动迁移+种子"但未实现 | 部署后必须手工进容器执行，漏了就是 500 | 入口脚本自动执行 |
| 5 | `alembic` 走 PATH | 本机实测解析到 `D:\CloudMusic\Scripts\alembic.exe`（另一个 Python 环境） | 锁定为当前解释器同目录的 alembic |
| 6 | `python -m alembic` 不可用 | alembic 无 `__main__`，报 `No module named alembic.__main__` | 用可执行文件（与 FIX-20/21 文档一致） |
| 7 | nginx 缺 `server{}` 块 | 原文件直接写 `location`，依赖 `conf.d` 被 include，但缺 `server_name`/`client_max_body_size` 等 | 补完整 server 块 |
| 8 | SSE 只匹配 `/api/v1/conversations/` | replan 等流式端点未关缓冲，流式退化成一次性 | 前缀扩为 `(conversations|itineraries)` |
| 9 | 无日志轮转 | json-file 无限增长，2C2G 机器几天撑爆磁盘 | 全部服务 `max-size: 10m, max-file: 3` |
| 10 | 无 healthcheck / 无 depends_on 条件 | api 可能在 PG 未 ready 时启动失败；nginx 在 api 未起时 502 | 补 healthcheck + `condition: service_healthy` |
| 11 | `deploy/.env.example` 缺 6 个变量 | `GUEST_BURST_PER_MIN` 等未配置时用代码缺省值，生产行为不可见 | 补齐（`check_deploy.py` 会校验） |
| 12 | compose YAML 中 `${PG_PASSWORD:?err: ...}` 含 `: ` | 标准 YAML 解析器报错（`docker compose` 能容忍，CI/IDE 不能） | 去掉消息里的冒号 |
| 13 | 镜像以 root 运行 | 容器被拿下后可改代码 | 新增 `appuser` 非 root |

## 6. 静态校验（本机无 Docker 时）

```bash
cd server && python scripts/check_deploy.py
```

校验：compose 结构完整（五服务 / mem_limit / restart / 日志轮转）、挂载路径存在、
`.env.example` 覆盖全部环境变量、`.dockerignore` 排除密钥与超大目录、
Dockerfile 无 `COPY . .`、nginx 含 SSE 关缓冲与 SPA 回退。

## 7. 未验证项（如实说明）

本次在**无 Docker 的 Windows 开发机**上完成，以下项目**未实际执行**：

- `docker build` / `docker compose up` 全链路（本机无 Docker 命令）；
- `nginx -t` 配置语法检查（无 nginx 二进制）；
- `docker compose config` 变量插值展开（无 compose）。

已做的等价验证：

- `scripts/entrypoint.py` 的三个步骤在**真实 PostgreSQL** 上跑通：
  `wait_for_postgres` 成功、`migrate` 在缺 `pg_trgm` 时**正确失败并退出 1**、
  `seed` 成功且**重复执行幂等**；
- `--role scheduler` 启动成功，APScheduler 注册 2 个任务；
- api 角色经 uvicorn 起服务后 `/api/v1/healthz` 返回 200、
  `/api/v1/health` 返回 `{"status":"ok","pg":true,"redis":true}`。

本机 pgserver 是精简版 PG，缺 `pg_trgm` contrib 扩展，因此迁移无法在本机完整跑完；
CI 与生产使用 `postgres:16` 官方镜像自带该扩展（CI 里还有专门的可用性断言）。
