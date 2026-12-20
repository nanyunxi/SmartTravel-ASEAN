"""P2：起一个**独立** PostgreSQL 实例（独立数据目录 + 独立端口）做预发验证。

与开发库的区别：
- 全新 initdb（不是复用 .devpg/data），验证「干净环境从零建库」
- 独立端口 54999，与开发库 54735 互不影响
- 用真实 PG 16.2 二进制（pgserver 自带）

这不是"嵌入式替身"——就是真实 PostgreSQL 服务进程，只是由脚本管理生命周期。
局限（如实记录）：仍是单机同 OS，未覆盖跨主机网络延迟、PG 主从、容器网络。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

SERVER = Path(r"C:\Users\Nanxi_New\Documents\Qoder\2026-11-25\c900c43c\SmartTravel-ASEAN\server")
PGBIN = SERVER / ".venv" / "Lib" / "site-packages" / "pgserver" / "pginstall" / "bin"
DATA = SERVER / ".preflight_pg" / "data"
PORT = "54999"
LOG = SERVER / ".preflight_pg" / "server.log"


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def main() -> int:
    initdb = PGBIN / "initdb.exe"
    pg_ctl = PGBIN / "pg_ctl.exe"
    psql = PGBIN / "psql.exe"

    if not initdb.exists():
        print(f"找不到 initdb: {initdb}")
        return 1

    # 全新初始化
    if DATA.exists():
        print(f"清理旧数据目录 {DATA}")
        shutil.rmtree(DATA, ignore_errors=True)
    DATA.parent.mkdir(parents=True, exist_ok=True)

    print(f"=== initdb（全新，端口 {PORT}）===")
    r = run([str(initdb), "-D", str(DATA), "-U", "postgres",
             "-E", "UTF8", "--locale=C", "--auth=trust"])
    if r.returncode != 0:
        print("initdb 失败:")
        print(r.stdout[-1500:])
        print(r.stderr[-1500:])
        return 1
    print("  initdb OK")

    print("=== 启动 ===")
    r = run([str(pg_ctl), "-D", str(DATA), "-o", f"-p {PORT}", "-l", str(LOG), "start"])
    print(f"  {r.stdout.strip() or r.stderr.strip()}")
    time.sleep(5)

    print("=== 建库 ===")
    r = run([str(psql), "-h", "127.0.0.1", "-p", PORT, "-U", "postgres",
             "-c", "CREATE DATABASE zhiyou_preflight"])
    if r.returncode != 0:
        print(f"  失败: {r.stderr[:500]}")
        return 1
    print("  zhiyou_preflight 已建")

    print("=== 装 pgvector（向量召回需要）===")
    r = run([str(psql), "-h", "127.0.0.1", "-p", PORT, "-U", "postgres",
             "-d", "zhiyou_preflight", "-c", "CREATE EXTENSION IF NOT EXISTS vector"])
    if r.returncode != 0:
        print(f"  pgvector 不可用: {r.stderr[:300]}")
        print("  （将影响向量检索验证，其余不受影响）")
    else:
        print("  pgvector OK")

    print("=== 版本确认 ===")
    r = run([str(psql), "-h", "127.0.0.1", "-p", PORT, "-U", "postgres",
             "-d", "zhiyou_preflight", "-tAc", "select version()"])
    print(f"  {r.stdout.strip()[:90]}")

    print()
    print(f"DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:{PORT}/zhiyou_preflight")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
