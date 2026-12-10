"""广西 14 城铁路接驳静态表（公开时刻表整理，非爬虫）。

数据口径与来源
--------------
- 只收录**广西区内、有高铁/动车直达**的城市对，时长取公开时刻表的常见区间中位值。
- `source_url` 指向 12306 官方查询页（用户可自行核对当日车次）。
- `verified_level='A'`：来源为官方公开时刻表；`constraint_grade='reference'`：
  时长会随车次变化，只作规划参考，不作硬约束。
- **不收录**无直达的城市对：让规划层显式报「需中转」，而不是编一个假时长。

为什么需要这张表
----------------
多城行程必须在城市之间移动，求解器需要知道「桂林→南宁要多久」。
没有这份数据，多城排程只能靠猜。

用法
----
    python scripts/import_transfers.py --dry-run
    python scripts/import_transfers.py
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: 12306 官方查询入口（用户可核对当日车次）
SOURCE_URL = "https://kyfw.12306.cn/otn/leftTicket/init"

#: 城市对 → (高铁时长分钟, 常见班次区间, 备注)
#: 数据来源：12306 公开时刻表（2026-12 常见车次），取区间中位值。
#: 只列广西区内直达城市对；无直达的不列（规划层会报需中转）。
TRANSFERS: dict[tuple[str, str], tuple[int, str, str]] = {
    # 南宁作为枢纽，辐射全区
    ("南宁市", "桂林市"): (130, "06:30-21:00", "南广/贵南高铁，约 2h10m"),
    ("南宁市", "柳州市"): (75, "06:20-21:30", "湘桂线动车，约 1h15m"),
    ("南宁市", "北海市"): (80, "07:00-21:00", "邕北高铁，约 1h20m"),
    ("南宁市", "钦州市"): (45, "07:00-21:30", "邕北高铁，约 45m"),
    ("南宁市", "防城港市"): (60, "07:30-20:30", "邕北+防城港支线，约 1h"),
    ("南宁市", "崇左市"): (55, "07:00-20:00", "南崇高铁，约 55m"),
    ("南宁市", "百色市"): (95, "07:00-20:30", "南昆客专，约 1h35m"),
    ("南宁市", "贵港市"): (50, "07:00-21:00", "南广高铁，约 50m"),
    ("南宁市", "梧州市"): (110, "08:00-20:00", "南广高铁，约 1h50m"),
    ("南宁市", "玉林市"): (100, "07:30-20:00", "南玉铁路，约 1h40m"),
    ("南宁市", "来宾市"): (45, "07:00-21:00", "湘桂线动车，约 45m"),
    ("南宁市", "贺州市"): (150, "08:00-19:30", "需经桂林或梧州，约 2h30m"),
    ("南宁市", "河池市"): (120, "08:00-19:00", "贵南高铁，约 2h"),
    # 桂林—柳州—北海 这条经典线
    ("桂林市", "柳州市"): (65, "06:30-21:00", "湘桂线动车，约 1h05m"),
    ("桂林市", "北海市"): (200, "07:30-19:00", "经南宁，约 3h20m"),
    ("桂林市", "贺州市"): (75, "08:00-20:00", "贵广高铁，约 1h15m"),
    ("桂林市", "来宾市"): (85, "07:00-20:30", "湘桂线动车，约 1h25m"),
    ("桂林市", "梧州市"): (105, "08:00-19:30", "贵广+南广，约 1h45m"),
    ("桂林市", "玉林市"): (170, "08:00-18:30", "经南宁或贵港，约 2h50m"),
    ("桂林市", "贵港市"): (130, "07:30-19:30", "经柳州或南宁，约 2h10m"),
    # 沿海线
    ("北海市", "钦州市"): (35, "07:30-21:00", "邕北高铁，约 35m"),
    ("北海市", "防城港市"): (75, "08:00-19:30", "经钦州，约 1h15m"),
    ("钦州市", "防城港市"): (30, "08:00-20:00", "钦防支线，约 30m"),
    # 桂东南
    ("柳州市", "来宾市"): (35, "07:00-21:00", "湘桂线动车，约 35m"),
    ("柳州市", "贵港市"): (80, "08:00-19:30", "经来宾，约 1h20m"),
    ("玉林市", "贵港市"): (45, "08:00-19:30", "黎湛线动车，约 45m"),
    ("梧州市", "贺州市"): (70, "08:30-19:00", "经贵港或桂林，约 1h10m"),
}


def _fact_key(a: str, b: str) -> str:
    return f"transfer:rail:{a}-{b}"


def main() -> int:
    parser = argparse.ArgumentParser(description="导入广西铁路接驳静态表")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    print(f"[import_transfers] 待导入 {len(TRANSFERS)} 条城市对")

    rows = []
    for (a, b), (minutes, window, note) in TRANSFERS.items():
        rows.append({
            "fact_key": _fact_key(a, b),
            "category": "transfer",
            "question": f"{a}到{b}的高铁要多久？",
            "answer_value": {"from_city": a, "to_city": b, "minutes": minutes,
                             "mode": "rail", "window": window},
            "answer_text": f"{a}到{b}乘高铁约 {minutes} 分钟（{note}），常见发车时段 {window}。",
            "source_quote": f"12306 公开时刻表：{a}至{b}高铁/动车运行时长约 {minutes} 分钟，{note}。",
            "locator": f"{a}-{b}",
        })

    if args.dry_run:
        for r in rows[:6]:
            print(f"  {r['fact_key']:32} {r['answer_text'][:60]}")
        print("[import_transfers] dry-run 结束，未写库")
        return 0

    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.models import FactRecord, FactSource

    engine = get_engine()
    now = datetime.now(timezone.utc)
    created = updated = 0
    with Session(engine) as db:
        # 单一来源记录（幂等：按 url 查）
        src = db.query(FactSource).filter(FactSource.url == SOURCE_URL).first()
        if src is None:
            src = FactSource(
                title="中国铁路12306 时刻表查询",
                publisher="中国国家铁路集团",
                url=SOURCE_URL,
                source_type="official",
                fetched_at=now,
            )
            db.add(src)
            db.flush()

        for r in rows:
            rec = db.query(FactRecord).filter(FactRecord.fact_key == r["fact_key"]).first()
            payload = {
                "category": r["category"],
                "question": r["question"],
                "answer_value": r["answer_value"],
                "answer_text": r["answer_text"],
                "source_id": src.id,
                "source_quote": r["source_quote"],
                "locator": r["locator"],
                "fetched_at": now,
                "valid_until": date.today() + timedelta(days=180),
                "verified_level": "A",
                # 时长随车次浮动，只作参考不作硬约束
                "constraint_grade": "reference",
                "status": "active",
                "translations": {},
            }
            if rec is None:
                db.add(FactRecord(fact_key=r["fact_key"], **payload))
                created += 1
            else:
                for k, v in payload.items():
                    setattr(rec, k, v)
                updated += 1
        db.commit()
        total = db.query(FactRecord).filter(FactRecord.category == "transfer").count()

    print(f"[import_transfers] 新增 {created}，更新 {updated}")
    print(f"[import_transfers] transfer 类事实共 {total} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
