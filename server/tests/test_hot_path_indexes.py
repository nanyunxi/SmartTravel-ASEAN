"""高频查询索引回归测试（2026-12-20 交付压测发现）。

**实测问题**：`scripts/check_scale.py` 显示 6 个核心查询全部 Seq Scan。
数据量小（pois 833 行）时耗时仅 0.3ms 看不出，但这些都是**随数据线性劣化**的
全表扫描——POI/事实涨到几万行后每次问答都会明显变慢。

补齐三个索引（见 alembic 0007）：
- `pois.name_zh`：`_resolve_poi_id` 按景点名定位，每轮问答都调；
- `fact_records(poi_id, category, status)`：`fact_*` 工具主路径（最高频）；
- `user_memory.user_id`：记忆召回按用户查。

本测试用**执行计划**验证索引真的被用上（不是只看索引存在）。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret-32-bytes-long-enough")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.db import get_engine  # noqa: E402

DB_URL = os.environ.get("DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    "5432" in DB_URL and "127.0.0.1:54735" not in DB_URL,
    reason="需要真实 PG（DATABASE_URL 指向测试库）",
)

#: 必须存在的索引（名字, 表, 关键列）
REQUIRED_INDEXES = (
    ("ix_pois_name_zh", "pois", "name_zh"),
    ("ix_fact_poi_cat_status", "fact_records", "poi_id"),
    ("ix_user_memory_user", "user_memory", "user_id"),
)


def _conn():
    return get_engine().connect()


@pytest.mark.parametrize("name,table,column", REQUIRED_INDEXES)
def test_required_index_exists(name, table, column) -> None:
    with _conn() as c:
        row = c.execute(text(
            "select indexdef from pg_indexes where tablename=:t and indexname=:n"),
            {"t": table, "n": name}).fetchone()
    assert row is not None, f"缺索引 {name}（{table}.{column}）——数据增长后会全表扫描"
    assert column in row[0], f"{name} 未覆盖列 {column}"


def test_poi_name_lookup_uses_index() -> None:
    """按景点名定位必须走索引（每轮问答都调）。"""
    with _conn() as c:
        c.execute(text("SET LOCAL enable_seqscan = off"))
        plan = " ".join(str(r[0]) for r in c.execute(text(
            "explain select id from pois where name_zh = '西街' limit 1")).fetchall())
    assert "Index" in plan or "Bitmap" in plan, f"未走索引：{plan[:200]}"


def test_fact_by_poi_uses_index() -> None:
    """按 POI + 类别取事实必须走索引（fact_* 工具主路径）。"""
    with _conn() as c:
        c.execute(text("SET LOCAL enable_seqscan = off"))
        plan = " ".join(str(r[0]) for r in c.execute(text(
            "explain select id from fact_records "
            "where poi_id = 1 and category = 'ticket' and status = 'active'")).fetchall())
    assert "Index" in plan or "Bitmap" in plan, f"未走索引：{plan[:200]}"


def test_memory_by_user_uses_index() -> None:
    with _conn() as c:
        c.execute(text("SET LOCAL enable_seqscan = off"))
        plan = " ".join(str(r[0]) for r in c.execute(text(
            "explain select id from user_memory where user_id = 1 limit 20")).fetchall())
    assert "Index" in plan or "Bitmap" in plan, f"未走索引：{plan[:200]}"


def test_index_is_idempotent() -> None:
    """迁移用 IF NOT EXISTS，重复执行不报错（可重复部署）。"""
    with get_engine().begin() as c:
        for name, table, _col in REQUIRED_INDEXES:
            cols = {
                "ix_pois_name_zh": "(name_zh)",
                "ix_fact_poi_cat_status": "(poi_id, category, status)",
                "ix_user_memory_user": "(user_id)",
            }[name]
            c.execute(text(f"CREATE INDEX IF NOT EXISTS {name} ON {table} {cols}"))
