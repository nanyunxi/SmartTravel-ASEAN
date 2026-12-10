"""导入 POI 种子数据（server/data/pois/pois_v1.csv → pois 表）。

为什么需要这个脚本
------------------
《种子数据导入说明》里的管理端导入只处理 **facts**（17 列 CSV）；POI 没有对应接口，
重建数据库后 `pois` 表会是空的，导致「选出发地」拿不到候选、规则抽取也无法按 POI 名匹配。
本脚本补上这一环，幂等（按 amap_id upsert），可反复执行。

用法
----
    python scripts/import_pois.py
    python scripts/import_pois.py --csv path/to/pois_v1.csv --dry-run

数据来源与约束
--------------
- 只导入 CSV 里已有的行，不编造任何 POI（原则同设计 §6.4：查不到就留空，不靠常识补）。
- CSV 未提供的字段（open_windows / ticket / stay_minutes 等）走模型默认值，
  由后续 facts 台账补充，不在这里臆造。
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULT_CSV = Path(__file__).resolve().parents[1] / "data" / "pois" / "pois_v1.csv"

REQUIRED_COLUMNS = {"amap_id", "name_zh", "category", "lat", "lng"}
OPTIONAL_COLUMNS = {
    "name_en", "address_zh", "status",
    # 广西 A 级景区台账（convert_scenic_ledger.py 产出）的扩展列：
    # city 是候选池地理过滤的键，district/level/theme 供推荐卡与主题筛选。
    "city", "district", "level", "theme",
}
VALID_STATUS = {"active", "review", "blocked", "offline"}


def read_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise SystemExit(f"CSV 不存在: {path}")
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        header = set(reader.fieldnames or [])
        missing = REQUIRED_COLUMNS - header
        if missing:
            raise SystemExit(f"CSV 缺少必需列: {sorted(missing)}")
        unknown = header - REQUIRED_COLUMNS - OPTIONAL_COLUMNS
        if unknown:
            # 不静默忽略：多出来的列说明文件格式变了，应当显式处理
            raise SystemExit(f"CSV 含未知列: {sorted(unknown)}")
        return [r for r in reader if (r.get("name_zh") or "").strip()]


def main() -> int:
    parser = argparse.ArgumentParser(description="导入 POI 种子数据")
    parser.add_argument("--csv", default=str(DEFAULT_CSV), help="POI CSV 路径")
    parser.add_argument("--dry-run", action="store_true", help="只校验并打印，不写库")
    args = parser.parse_args()

    rows = read_rows(Path(args.csv))
    print(f"[import_pois] 读到 {len(rows)} 行")

    # 先做纯数据校验（不依赖 DB，dry-run 也能发现问题）
    errors: list[str] = []
    for i, r in enumerate(rows, start=2):
        status = (r.get("status") or "active").strip()
        if status not in VALID_STATUS:
            errors.append(f"第 {i} 行 status 非法: {status!r}")
        try:
            lat, lng = float(r["lat"]), float(r["lng"])
        except (TypeError, ValueError):
            errors.append(f"第 {i} 行 lat/lng 不是数字")
            continue
        if not (3.0 <= lat <= 54.0 and 73.0 <= lng <= 136.0):
            errors.append(f"第 {i} 行经纬度超出中国范围: {lat},{lng}")
        if not (r.get("amap_id") or "").strip():
            errors.append(f"第 {i} 行 amap_id 为空")
    if errors:
        print("[import_pois] 校验失败：", file=sys.stderr)
        for e in errors:
            print("  -", e, file=sys.stderr)
        return 1

    if args.dry_run:
        for r in rows:
            print(f"  {r['amap_id']:14} {r['name_zh']:8} {r['category']:8} {r['lat']},{r['lng']}")
        print("[import_pois] dry-run 结束，未写库")
        return 0

    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.models import Poi

    engine = get_engine()
    created = updated = merged = 0
    with Session(engine) as db:
        for r in rows:
            amap_id = r["amap_id"].strip()
            poi = db.query(Poi).filter(Poi.amap_id == amap_id).first()
            payload = {
                "name_zh": r["name_zh"].strip(),
                "name_en": (r.get("name_en") or "").strip() or None,
                "category": r["category"].strip(),
                "lat": float(r["lat"]),
                "lng": float(r["lng"]),
                "address_zh": (r.get("address_zh") or "").strip() or None,
                "status": (r.get("status") or "active").strip(),
                "city": (r.get("city") or "").strip() or None,
                "district": (r.get("district") or "").strip() or None,
                "level": (r.get("level") or "").strip() or None,
                "theme": (r.get("theme") or "").strip() or None,
            }
            if poi is None:
                # 同名去重：台账与 v1 种子（真实高德 ID）可能收录同一景点
                # （西街/兴坪古镇等）。按归一化名称合并——已有行补齐缺失字段，
                # 不产生重复候选（重复会让求解器把同一个景点排两次）。
                twin = (
                    db.query(Poi)
                    .filter(Poi.name_zh == payload["name_zh"])
                    .first()
                )
                if twin is not None:
                    for k, v in payload.items():
                        if getattr(twin, k, None) in (None, "") and v is not None:
                            setattr(twin, k, v)
                    merged += 1
                    continue
                db.add(Poi(amap_id=amap_id, **payload))
                created += 1
            else:
                for k, v in payload.items():
                    setattr(poi, k, v)
                updated += 1
        db.commit()

        total = db.query(Poi).count()
        by_status: dict[str, int] = {}
        for p in db.query(Poi).all():
            by_status[p.status] = by_status.get(p.status, 0) + 1

    print(f"[import_pois] 新增 {created}，更新 {updated}，同名合并 {merged}；pois 表共 {total} 行")
    print(f"[import_pois] 按状态: {by_status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
