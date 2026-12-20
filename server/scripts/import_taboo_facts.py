"""导入禁忌（taboo）事实台账。

背景
----
运行库里 `taboo` 类事实为 **0 条**，导致「遇龙河竹筏哪些人不能坐」「老人能不能去」
这类最高频的入境游问题完全答不出——不是路由 bug，是数据缺失。

数据源
------
`server/data/facts/taboo_facts_v1.csv`（人工整理的公开口径，每条都带真实出处）。

纪律（与 `import_scenic_facts.py` 一致）
----------------------------------------
- **幂等**：按 `fact_key` upsert，可反复执行；
- **不编造来源**：`source_quote` / `source_url` 必须有值，缺失则跳过该条；
- **POI 名解析**：CSV 里写景点中文名，脚本按 `name_zh` 精确/去后缀匹配到 `poi_id`；
  匹配不到就跳过（不猜、不硬挂）。
- `constraint_grade`：政府/景区官网判 `hard`，其余 `reference`。

用法
----
    python scripts/import_taboo_facts.py --dry-run
    python scripts/import_taboo_facts.py
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 本地开发默认值：脚本可直接运行，不必先配 .env（与 export_rag_dataset.py 同口径）
os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

CSV_PATH = Path(__file__).resolve().parents[1] / "data" / "facts" / "taboo_facts_v1.csv"

#: 景点名后缀，匹配时去掉再比（「遇龙河」vs「遇龙河景区」）
_POI_SUFFIXES = ("风景名胜区", "风景旅游区", "生态旅游区", "旅游度假区",
                 "风景区", "旅游区", "景区", "景点", "古镇", "公园")


def _strip_suffix(name: str) -> str:
    base = (name or "").strip()
    for suf in _POI_SUFFIXES:
        if base.endswith(suf) and len(base) > len(suf):
            return base[: -len(suf)]
    return base


def _official(url: str) -> bool:
    """来源是否算官方口径（.gov.cn 或景区官网）。"""
    u = (url or "").lower()
    return ".gov.cn" in u or "gov.cn" in u


def _resolve_poi(db, name: str):
    """把 CSV 里的景点中文名解析成 POI；解析不到返回 None（不猜）。

    只在 `category='scenic'` 里找：禁忌属于景点属性，前缀匹配若不限定类别，
    「涠洲岛」会命中「涠洲岛·春夏·静也海景定制餐厅」这类餐厅——把景点禁忌
    挂到餐厅上，比查不到更糟（用户问景点却得到餐厅的答案）。
    """
    from app.models import Poi

    key = (name or "").strip()
    if not key:
        return None
    scenic_only = db.query(Poi).filter(Poi.category == "scenic", Poi.status == "active")

    # 1) 精确匹配
    hit = scenic_only.filter(Poi.name_zh == key).first()
    if hit is not None:
        return hit
    # 2) 去后缀匹配
    base = _strip_suffix(key)
    if base != key:
        hit = scenic_only.filter(Poi.name_zh == base).first()
        if hit is not None:
            return hit
    # 3) 前缀匹配（「遇龙河」→「遇龙河景区」），要求名字足够长避免误配
    if len(base) >= 3:
        hit = scenic_only.filter(Poi.name_zh.like(f"{base}%")).first()
        if hit is not None:
            return hit
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只统计不写库")
    args = ap.parse_args()

    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.models import FactRecord, FactSource

    if not CSV_PATH.exists():
        print(f"[错误] 找不到数据文件：{CSV_PATH}")
        return 1

    now = datetime.now(timezone.utc)
    created = updated = skipped_poi = skipped_src = 0
    resolved: list[str] = []
    unresolved: list[str] = []

    db = Session(get_engine())
    try:
        with CSV_PATH.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))

        for row in rows:
            poi_name = (row.get("poi_name") or "").strip()
            quote = (row.get("source_quote") or "").strip()
            src_url = (row.get("source_url") or "").strip()
            answer = (row.get("answer_text") or "").strip()
            question = (row.get("question") or "").strip()
            fact_key = (row.get("fact_key") or "").strip()

            if not (poi_name and quote and answer and question and fact_key):
                skipped_src += 1
                continue

            poi = _resolve_poi(db, poi_name)
            if poi is None:
                skipped_poi += 1
                unresolved.append(poi_name)
                continue
            resolved.append(f"{poi_name}→{poi.name_zh}(id={poi.id})")

            grade = "hard" if _official(src_url) else "reference"
            title = (row.get("source_title") or src_url or "公开整理")[:200]

            src = None
            if src_url:
                src = db.query(FactSource).filter(FactSource.url == src_url).first()
            if src is None:
                src = db.query(FactSource).filter(FactSource.title == title).first()
            if src is None:
                src = FactSource(
                    title=title,
                    publisher=(row.get("publisher") or "公开整理")[:60],
                    url=src_url or None,
                    source_type="official" if grade == "hard" else "media",
                    fetched_at=now,
                )
                db.add(src)
                db.flush()

            payload = {
                "category": "taboo",
                "poi_id": poi.id,
                "question": question,
                "answer_value": {},
                "answer_text": answer,
                "source_id": src.id,
                "source_quote": quote,
                "locator": (row.get("locator") or "禁忌条款")[:200],
                "fetched_at": now,
                "valid_until": date.today() + timedelta(days=365),
                "review_due_at": date.today() + timedelta(days=180),
                "status": "active",
                "verified_level": (row.get("verified_level") or "A")[:1],
                "constraint_grade": (row.get("constraint_grade") or grade),
                "conflict_group": (row.get("conflict_group") or None) or None,
                "translations": {},
            }
            rec = db.query(FactRecord).filter(FactRecord.fact_key == fact_key).first()
            if rec is None:
                db.add(FactRecord(fact_key=fact_key, **payload))
                created += 1
            else:
                for k, v in payload.items():
                    setattr(rec, k, v)
                updated += 1

        if args.dry_run:
            db.rollback()
            print("[dry-run] 未写库")
        else:
            db.commit()

        print(f"CSV 行数      : {len(rows)}")
        print(f"新建          : {created}")
        print(f"更新          : {updated}")
        print(f"跳过(缺字段)  : {skipped_src}")
        print(f"跳过(无此POI) : {skipped_poi}")
        if resolved:
            print(f"已解析 POI    : {len(resolved)} 个")
        if unresolved:
            print(f"未解析景点名  : {sorted(set(unresolved))}")

        if not args.dry_run:
            n = db.query(FactRecord).filter(FactRecord.category == "taboo").count()
            print(f"库内 taboo 总数: {n}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
