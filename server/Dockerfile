# 智游东盟 API 镜像（§14.1：不在 2C2G 云上构建，本地/CI 构建后 push）
#
# 构建（本地或 CI，必须显式指定 linux/amd64，云主机是 x86）：
#   docker buildx build --platform linux/amd64 -t <registry>/zhiyou-api:v1 ./server
#
# 关键约束：
# - 分两段 COPY：先依赖后代码，改代码不会让 pip 层缓存失效；
# - **绝不 COPY . .**：server/ 下有 .env.local（含真实 LLM key）、.venv（454MB）、
#   .mypy_cache、.devpg（本地 PG 数据目录），全都会被打进镜像。用 .dockerignore 兜底 +
#   显式白名单 COPY 双保险；
# - 以非 root 运行（appuser），容器被拿下时不能直接改代码/读宿主；
# - 装 tzdata：clock.py 需要 Asia/Shanghai，缺 IANA 库会退化到固定 UTC+8
#   （结果一致，但显式装更稳，避免依赖 zoneinfo 回退路径）。

FROM python:3.11-slim

# - tzdata：见上；
# - curl：HEALTHCHECK 用（slim 镜像不自带）；
# - libgomp1 / libstdc++6：ortools 原生扩展的运行时依赖（缺 libgomp 会 ImportError）。
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tzdata curl libgomp1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# ① 依赖层：只依赖 requirements.txt，改业务代码时本层命中缓存
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# ② 代码层：显式白名单，不写 COPY . .
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
COPY data ./data
COPY scripts ./scripts

# 非 root 运行（镜像内无需写文件；如后续要写日志目录，再加 chown）
RUN useradd --create-home --shell /bin/bash appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# /api/v1/health 会探 PG/Redis 连通性；/api/v1/healthz 只探进程存活。
# 用 healthz 做容器级探活：依赖故障时不应反复重启 api（会把 SSE 连接一起掐断）。
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/v1/healthz || exit 1

# Redis 横切落地前必须单 worker；FIX-06/08 完成后可恢复多 worker（同步修改此处与 compose）
# --limit-concurrency 200：SSE 长连接会长期占用 worker 并发额度，设上限避免突发连接打满内存。
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--limit-concurrency", "200"]
