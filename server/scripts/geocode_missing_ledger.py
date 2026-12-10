"""缺坐标的台账行走高德反查后直接入库。

背景
----
台账 688 条里 21 条官方导出就没有坐标（`convert_scenic_ledger.parse_rows`
的 missing 列表）。坐标是排程的硬前提（没坐标的点连候选池都进不去），
但官方缺失 ≠ 数据不存在——高德 POI 搜索能反查到坐标、营业时间和评分。

与 geocode_pois.py 的分工
------------------------
- geocode_pois.py：给**已有坐标**的行补时间窗/评分/真实高德 ID（增补语义）；
- 本脚本：给**没有坐标**的行从零建立（含坐标），一次性、按名字幂等
  （同城市同名已存在就跳过）。

纪律
----
- 高德反查不到的保持不入库（不伪造坐标，原则同 §6.4 / geocode_pois）；
- 坐标直接用高德返回值（本身就是 GCJ-02，无需转换）；
- 营业时间能解析就写 open_windows，解析不了留空走运行时 reference 缺省窗。

用法
----
    export AMAP_KEY=...
    python scripts/geocode_missing_ledger.py --dry-run
    python scripts/geocode_missing_ledger.py
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

from scripts.convert_scenic_ledger import DEFAULT_SRC, LEVELS, THEMES, parse_rows  # noqa: E402
from scripts.geocode_pois import _variants, guess_walk_intensity, parse_open_time, search_place  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="缺坐标台账行的高德反查入库")
    parser.add_argument("--src", default=str(DEFAULT_SRC))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--sleep", type=float, default=0.15)
    parser.add_argument("--key", default="")
    args = parser.parse_args()

    key = args.key or os.environ.get("AMAP_KEY", "").strip()
    if not args.dry_run and not key:
        raise SystemExit("缺少高德 key：设置 AMAP_KEY 或用 --key 传入")

    rows, missing = parse_rows(__import__("pathlib").Path(args.src))
    print(f"[missing] 台账解析：有坐标 {len(rows)} 条，缺坐标 {len(missing)} 条")
    if args.dry_run:
        for r in missing:
            print(f"  · {r['城市']} / {r['区县']} / {r['景点名']} / {r['级别']}")
        print("[missing] dry-run 结束，未请求高德、未写库")
        return 0

    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.models import Poi

    engine = get_engine()
    created = failed = 0
    used_amap: set[str] = {
        a for (a,) in Session(engine).query(Poi.amap_id).filter(Poi.amap_id.isnot(None)).all()
    }
    with httpx.Client(timeout=20) as client, Session(engine) as db:
        for r in missing:
            raw = None
            for v in _variants(r["景点名"], r["城市"], r["区县"]):
                raw = search_place(client, key, v, r["城市"])
                time.sleep(args.sleep)
                if raw is not None:
                    break
            if raw is None:
                print(f"  ✗ 高德搜不到：{r['城市']}/{r['景点名']}（不入库，不伪造坐标）")
                failed += 1
                continue

            loc = str(raw.get("location") or "")
            if "," not in loc:
                failed += 1
                continue
            try:
                lng_s, lat_s = loc.split(",", 1)
                lat, lng = float(lat_s), float(lng_s)
            except ValueError:
                failed += 1
                continue

            amap_id = str(raw.get("id") or "") or None
            if amap_id and amap_id in used_amap:
                amap_id = None  # 另一条景区已占用，保留合成 ID
            if not amap_id:
                amap_id = "gxled_" + hashlib.md5(
                    f"{r['城市']}|{r['区县']}|{r['景点名']}".encode()).hexdigest()[:12]

            be = raw.get("biz_ext") or {}
            win = parse_open_time(be.get("open_time"))
            try:
                rating = float(be.get("rating") or 0) or None
            except (TypeError, ValueError):
                rating = None
            level = r["级别"] if r["级别"] in LEVELS else None
            theme = r["类别"] if r["类别"] in THEMES else "其他"

            if db.query(Poi).filter(Poi.city == r["城市"], Poi.name_zh == r["景点名"]).first():
                print(f"  = 已存在，跳过：{r['景点名']}")
                continue
            db.add(Poi(
                amap_id=amap_id, name_zh=r["景点名"], category="scenic",
                lat=lat, lng=lng,
                address_zh=(r.get("地址") or str(raw.get("address") or "") or None),
                status="active",
                city=r["城市"], district=r["区县"], level=level, theme=theme,
                rating=rating if rating and 0 < rating <= 5 else None,
                open_windows={
                    "open_min": win[0], "close_min": win[1],
                    "entry_cutoff_min": max(win[0], win[1] - 60), "source": "amap",
                } if win else None,
                walk_intensity=guess_walk_intensity(r["景点名"]),
            ))
            used_amap.add(amap_id)
            created += 1
            print(f"  ✓ {r['城市']}/{r['景点名']} @ {lat:.5f},{lng:.5f}"
                  + (f" 时间窗 {win}" if win else "（无时间窗，走缺省窗）"))
        db.commit()

    from app.models import Poi as _P  # noqa: F401  (仅为统计)
    with Session(engine) as db:
        total = db.query(Poi).count()
    print(f"[missing] 新增 {created}，高德搜不到 {failed}；pois 总计 {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
