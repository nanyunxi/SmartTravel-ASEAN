# -*- coding: utf-8 -*-
"""本地 PostgreSQL 测试实例（pgserver 自带二进制，无需管理员权限、无需 Docker）。

数据目录固定 <server>/.devpg/data；端口由 pgserver 首次启动时分配并持久化。

用法：
    python scripts/dev_pg.py up      # 启动 + 建库 + 建表（幂等），打印 DATABASE_URL
    python scripts/dev_pg.py down    # 停止
    python scripts/dev_pg.py url     # 仅打印连接串

测试用法（PowerShell）：
    $env:DATABASE_URL = (python scripts/dev_pg.py url)
    python -m pytest tests

已知限制：pgserver 的精简发行版不含 pg_trgm，因此 ix_poi_name_trgm（GIN trgm 索引）
无法创建。该索引只影响 name_zh 的模糊检索性能，不影响任何功能与断言语义；
本脚本会跳过它并明确提示，不静默吞掉其他失败。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pgserver

ROOT = Path(__file__).resolve().parents[1]
# 直接执行 scripts/dev_pg.py 时，server/ 不在 sys.path，导入 app.* 会失败
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PGDATA = ROOT / ".devpg" / "data"
DB_NAME = "zhiyou"

# 依赖 pg_trgm 扩展的索引（精简版 PG 无此扩展）
TRGM_INDEXES = {"ix_poi_name_trgm"}


def _server() -> pgserver.PostgresServer:
    PGDATA.parent.mkdir(parents=True, exist_ok=True)
    return pgserver.get_server(str(PGDATA), cleanup_mode=None)


def _ensure_db(srv: pgserver.PostgresServer) -> None:
    """确保 zhiyou 库存在（幂等）。先查 pg_database，避免 CREATE 失败把错误打到 stderr。"""
    try:
        out = srv.psql(f"SELECT 1 FROM pg_database WHERE datname = '{DB_NAME}';")
        if "1" in str(out):
            return
        srv.psql(f"CREATE DATABASE {DB_NAME};")
    except Exception:
        pass  # 并发/已存在，忽略


def sqlalchemy_url(srv: pgserver.PostgresServer) -> str:
    uri = srv.get_uri(database=DB_NAME)
    return uri.replace("postgresql://", "postgresql+psycopg://", 1)


def _has_trgm(engine) -> bool:
    from sqlalchemy import text

    with engine.connect() as c:
        return bool(c.execute(text(
            "SELECT 1 FROM pg_available_extensions WHERE name = 'pg_trgm'"
        )).scalar())


def _create_schema(url: str) -> tuple[int, int, list[str]]:
    """按 app.models 的 metadata 建表建索引。返回 (表数, 索引数, 跳过项)。"""
    import sqlalchemy as sa
    from sqlalchemy import create_engine
    from sqlalchemy.dialects import postgresql

    from app.models import Base

    engine = create_engine(url)
    dialect = postgresql.dialect()
    has_trgm = _has_trgm(engine)
    skipped: list[str] = []

    if has_trgm:
        with engine.begin() as c:
            c.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))

    n_tables = 0
    for t in Base.metadata.sorted_tables:
        sql = str(sa.schema.CreateTable(t).compile(dialect=dialect))
        try:
            with engine.begin() as c:
                c.execute(sa.text(sql))
            n_tables += 1
        except Exception as exc:
            if "already exists" not in str(exc):
                raise

    n_indexes = 0
    for t in Base.metadata.sorted_tables:
        for idx in t.indexes:
            if not has_trgm and idx.name in TRGM_INDEXES:
                skipped.append(idx.name)
                continue
            sql = str(sa.schema.CreateIndex(idx).compile(dialect=dialect))
            try:
                with engine.begin() as c:
                    c.execute(sa.text(sql))
                n_indexes += 1
            except Exception as exc:
                if "already exists" not in str(exc):
                    raise

    engine.dispose()
    return n_tables, n_indexes, skipped


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "url"

    if cmd == "down":
        srv = _server()
        srv.cleanup()
        print("[dev_pg] stopped")
        return 0

    srv = _server()
    _ensure_db(srv)
    url = sqlalchemy_url(srv)

    if cmd == "up":
        print(f"[dev_pg] pid={srv.get_pid()}")
        print(f"[dev_pg] datadir={PGDATA}")
        n_tables, n_indexes, skipped = _create_schema(url)
        print(f"[dev_pg] tables={n_tables} indexes={n_indexes}")
        if skipped:
            print(f"[dev_pg] skipped indexes (need pg_trgm, unavailable in this build): {skipped}")
            print("[dev_pg]   -> 仅影响 name_zh 模糊检索性能，不影响功能与测试断言")

    print(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
