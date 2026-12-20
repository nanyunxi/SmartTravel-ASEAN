"""数据量增长验证：核心查询在数据量放大后的耗时。

回答"数据量增长后会不会变慢"。当前库规模：
- pois 833（active 595）
- fact_records 445
- rag_embeddings 1780

做法（不造假数据，只用真实查询 + 规模化探测）：
1. 测核心查询在当前数据量下的耗时；
2. 用 `EXPLAIN` 看是否走索引（没索引的查询在数据增长后必然劣化）；
3. 报告缺失的索引。
"""
import os
import sys
import time

ROOT = r"C:\Users\Nanxi_New\Documents\Qoder\2026-11-25\c900c43c\SmartTravel-ASEAN\server"
sys.path.insert(0, ROOT)
os.environ.setdefault("APP_SECRET", "x" * 32)
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from sqlalchemy import text  # noqa: E402

from app.core.db import get_engine  # noqa: E402


def timed(conn, sql: str, params=None, n: int = 5) -> float:
    """跑 n 次取中位数（毫秒）。"""
    times = []
    for _ in range(n):
        t0 = time.perf_counter()
        conn.execute(text(sql), params or {}).fetchall()
        times.append((time.perf_counter() - t0) * 1000)
    times.sort()
    return times[len(times) // 2]


def main() -> None:
    e = get_engine()
    with e.connect() as c:
        print("=" * 74)
        print("当前数据量")
        print("=" * 74)
        for tbl in ("pois", "fact_records", "rag_embeddings", "itineraries", "messages", "conversations"):
            try:
                n = c.execute(text(f"select count(*) from {tbl}")).scalar()
                print(f"  {tbl:<20} {n}")
            except Exception as exc:
                print(f"  {tbl:<20} (不可读: {type(exc).__name__})")

        print()
        print("=" * 74)
        print("核心查询耗时（中位数，毫秒）")
        print("=" * 74)
        QUERIES = [
            ("按 POI 名精确查", "select id from pois where name_zh = '西街' limit 1"),
            ("按 POI 名模糊查", "select id from pois where name_zh like '%西街%' limit 10"),
            ("按城市+类别筛 POI",
             "select id from pois where city='桂林市' and category='scenic' "
             "and status='active' limit 50"),
            ("按 POI 取全部事实",
             "select id from fact_records where poi_id=1 and status='active'"),
            ("按类别取事实",
             "select id from fact_records where category='ticket' and status='active' limit 50"),
            ("事实关键词检索",
             "select id from fact_records where answer_text like '%门票%' "
             "and status='active' limit 50"),
            ("取会话最近消息",
             "select id from messages where conversation_id=1 order by id desc limit 20"),
            ("按用户取记忆",
             "select id from user_memory where user_id=1 limit 20"),
            ("向量近邻（top20）",
             "select ref_id from rag_embeddings where source='fact' "
             "order by embedding <=> (select embedding from rag_embeddings "
             "where source='fact' limit 1) limit 20"),
        ]
        for label, sql in QUERIES:
            try:
                ms = timed(c, sql)
                flag = "慢" if ms > 50 else ("偏慢" if ms > 20 else "OK")
                print(f"  [{flag:>4}] {label:<22} {ms:>7.2f} ms")
            except Exception as exc:
                print(f"  [ERR ] {label:<22} {type(exc).__name__}: {str(exc)[:60]}")

        print()
        print("=" * 74)
        print("索引覆盖检查（数据增长后的关键）")
        print("=" * 74)
        CHECKS = [
            ("pois", "name_zh"),
            ("pois", "city"),
            ("pois", "category"),
            ("pois", "status"),
            ("fact_records", "poi_id"),
            ("fact_records", "category"),
            ("fact_records", "status"),
            ("messages", "conversation_id"),
            ("user_memory", "user_id"),
        ]
        for tbl, col in CHECKS:
            hit = c.execute(text(
                "select indexdef from pg_indexes where tablename=:t "
                "and indexdef ilike :c limit 1"),
                {"t": tbl, "c": f"%{col}%"}).fetchone()
            mark = "有" if hit else "**缺**"
            print(f"  [{mark:>5}] {tbl}.{col}")
            if hit:
                print(f"          {hit[0][:100]}")

        print()
        print("=" * 74)
        print("慢查询全扫检测（seq scan on 大表 = 数据增长后会劣化）")
        print("=" * 74)
        for label, sql in QUERIES[:6]:
            plan = c.execute(text("explain " + sql)).fetchall()
            plan_txt = " ".join(str(p[0]) for p in plan)
            if "Seq Scan" in plan_txt:
                print(f"  [全扫] {label}")
                print(f"         {plan_txt[:150]}")
            else:
                print(f"  [索引] {label}")


if __name__ == "__main__":
    main()
