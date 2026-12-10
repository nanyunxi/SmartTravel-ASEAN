"""API / scheduler 容器启动入口：等依赖就绪 → 迁移 → 种子 → 交给主进程。

为什么要有这个文件：
- 设计文档 §14.2 第 6 条要求"首次启动自动执行 `alembic upgrade head` 与种子导入"，
  但 compose 里 api 与 scheduler **共用同一个镜像**，如果把迁移写进 Dockerfile 的
  ENTRYPOINT，scheduler 也会跑一遍（两个进程同时迁移会抢 alembic 版本表锁）；
  所以迁移只在 api 侧做，由 `--role` 区分。
- 迁移失败必须让容器**启动失败**（非 0 退出），而不是带着旧表结构对外提供服务。
- 种子是幂等的（已存在的账号跳过），可以每次启动都跑。

用法：
    python -m scripts.entrypoint --role api          # 迁移 + 种子 + uvicorn
    python -m scripts.entrypoint --role scheduler    # 不迁移，只起调度器
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path


def _log(msg: str) -> None:
    print(f"[entrypoint] {msg}", flush=True)


def _run(cmd: list[str], *, check: bool = True) -> int:
    _log("exec: " + " ".join(cmd))
    proc = subprocess.run(cmd, check=False)  # noqa: S603 - 命令全部由本文件硬编码
    if check and proc.returncode != 0:
        _log(f"命令失败（exit={proc.returncode}）：{' '.join(cmd)}")
        sys.exit(proc.returncode)
    return proc.returncode


def wait_for_postgres(timeout_s: int = 60) -> None:
    """等 PG 可连接。compose 的 healthcheck 已保证顺序，这里兜住"已启动但未 ready"。"""
    from sqlalchemy import create_engine, text

    url = os.environ.get("DATABASE_URL", "")
    if not url:
        _log("DATABASE_URL 未设置，跳过 PG 等待")
        return

    deadline = time.monotonic() + timeout_s
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            engine = create_engine(url, pool_pre_ping=True)
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            engine.dispose()
            _log("PG 已就绪")
            return
        except Exception as exc:  # 连接失败属预期，重试
            last_err = exc
            time.sleep(2)
    _log(f"等待 PG 超时（{timeout_s}s）：{last_err}")
    sys.exit(1)


def _alembic_cmd() -> list[str]:
    """定位 alembic 可执行文件，且**必须与当前解释器同环境**。

    为什么不能写裸 `alembic`：它走 PATH，本机实测解析到了
    D:\\CloudMusic\\Scripts\\alembic.exe（另一个 Python 环境），
    用它迁移会连到错误的依赖栈。

    为什么不能用 `python -m alembic`：alembic 没有 `__main__`，
    实测报 "No module named alembic.__main__"（这也是
    docs/design/FIX-20-21_mypy基线与CI_PR说明.md 写"用可执行文件"的原因）。

    所以：取当前解释器所在目录下的 alembic（Windows 是 alembic.exe，
    Linux 容器里是同目录的 alembic 脚本），找不到再退回 PATH。
    """
    bindir = Path(sys.executable).parent
    for name in ("alembic.exe", "alembic"):
        candidate = bindir / name
        if candidate.exists():
            return [str(candidate)]
    return ["alembic"]


def migrate() -> None:
    """执行 alembic upgrade head（迁移失败必须让容器启动失败）。"""
    _run([*_alembic_cmd(), "upgrade", "head"])


def seed() -> None:
    """写入演示账号。幂等：已存在则跳过。

    种子失败不阻断启动：没有演示账号不影响真实用户注册登录，
    但迁移失败必须阻断（表结构不对会让所有接口 500）。
    """
    rc = _run([sys.executable, "-m", "app.core.seed"], check=False)
    if rc != 0:
        _log(f"种子导入失败（exit={rc}），继续启动；可稍后手动重跑 python -m app.core.seed")


def main() -> None:
    parser = argparse.ArgumentParser(description="智游东盟容器入口")
    parser.add_argument("--role", choices=["api", "scheduler"], default="api")
    args = parser.parse_args()

    wait_for_postgres()

    if args.role == "api":
        migrate()
        seed()
        _run([
            "uvicorn", "app.main:app",
            "--host", "0.0.0.0", "--port", "8000",
            "--workers", "1",              # Redis 横切落地前必须单 worker
            "--limit-concurrency", "200",  # SSE 长连接占额度，设上限防打满内存
        ])
    else:
        _run([sys.executable, "-m", "app.scheduler.main"])


if __name__ == "__main__":
    main()
