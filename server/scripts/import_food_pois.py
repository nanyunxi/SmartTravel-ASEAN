"""导入餐饮 POI（高德「餐饮服务」类），补上 MEAL_UNCOVERED 的数据缺口。

为什么需要
----------
`validator/checker.py` 会检查每天是否至少有一个 `category == 'food'` 的站点，
没有就报 `MEAL_UNCOVERED` warning，行程状态停在 `unverified` 而不是 `validated`。
数据库里此前 **0 条 food POI**（696 条全是 scenic），所以这个 warning 永远消不掉。

数据口径
--------
- 来源：高德 `v3/place/text`，`types=050000`（餐饮服务）
- 只取**公开评分 ≥ 4.5** 的（与住宿推荐同口径，避免把低分店排进行程）
- 营业时间必须能解析（跨午夜也支持，见 `geocode_pois.parse_open_time`）
- 每条记录 `category='food'`，`stay_minutes=60`（一顿饭的默认时长）
- **不编造**：搜不到/评分不够/时间解析不了的一律不导入

按城市 × 区域搜索，每个片区取前 N 家，去重后入库。

用法
----
    $env:AMAP_KEY = "..."
    python scripts/import_food_pois.py --dry-run
    python scripts/import_food_pois.py --per-area 5
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

PLACE_URL = "https://restapi.amap.com/v3/place/text"
#: 高德餐饮服务类编码
FOOD_TYPES = "050000"
#: 只导入公开评分不低于该值的餐厅
MIN_RATING = 4.5


def _load_parser():
    """复用 geocode_pois.parse_open_time（单一事实源，含跨午夜处理）。"""
    path = Path(__file__).resolve().parent / "geocode_pois.py"
    spec = importlib.util.spec_from_file_location("geocode_pois", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.parse_open_time


#: 搜索范围：(城市, 片区, 关键词)
#: 关键词决定搜到的餐厅类型，片区决定地理范围。
SEARCH_PLAN: tuple[tuple[str, str, str], ...] = (
    ("桂林市", "阳朔县", "阳朔餐厅"),
    ("桂林市", "阳朔县", "阳朔啤酒鱼"),
    ("桂林市", "桂林市区", "桂林米粉"),
    ("桂林市", "桂林市区", "桂林餐厅"),
    ("桂林市", "兴坪镇", "兴坪餐厅"),
    ("南宁市", "南宁市区", "南宁餐厅"),
    ("南宁市", "南宁市区", "南宁老友粉"),
    ("南宁市", "南宁市区", "南宁火锅"),
    ("柳州市", "柳州市区", "柳州螺蛳粉"),
    ("柳州市", "柳州市区", "柳州餐厅"),
    ("北海市", "北海市区", "北海海鲜"),
    ("北海市", "北海市区", "北海餐厅"),
    ("北海市", "涠洲岛", "涠洲岛餐厅"),
    ("河池市", "河池市区", "河池餐厅"),
    ("百色市", "百色市区", "百色餐厅"),
    ("贵港市", "贵港市区", "贵港餐厅"),
    ("崇左市", "崇左市区", "崇左餐厅"),
    ("梧州市", "梧州市区", "梧州餐厅"),
    ("玉林市", "玉林市区", "玉林餐厅"),
    ("钦州市", "钦州市区", "钦州餐厅"),
    ("贺州市", "贺州市区", "贺州餐厅"),
    ("来宾市", "来宾市区", "来宾餐厅"),
    ("防城港市", "防城港市区", "防城港餐厅"),
)


def search(client: httpx.Client, key: str, keyword: str, city: str,
           offset: int = 10) -> list[dict]:
    try:
        r = client.get(PLACE_URL, params={
            "keywords": keyword, "city": city.replace("市", ""), "citylimit": "true",
            "types": FOOD_TYPES, "offset": offset, "extensions": "all", "key": key,
        })
        d = r.json()
    except Exception:
        return []
    if d.get("status") != "1":
        return []
    return d.get("pois") or []


def main() -> int:
    parser = argparse.ArgumentParser(description="导入餐饮 POI")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--per-area", type=int, default=5, help="每个片区最多取几家")
    parser.add_argument("--sleep", type=float, default=0.12)
    parser.add_argument("--key", default="")
    args = parser.parse_args()

    key = args.key or os.environ.get("AMAP_KEY", "").strip()
    if not key:
        raise SystemExit("缺少高德 key：设置 AMAP_KEY 或用 --key 传入")

    parse_open_time = _load_parser()

    # ---- 采集 ----
    collected: dict[tuple[str, str], dict] = {}
    skipped_low = skipped_time = 0
    with httpx.Client(timeout=20) as client:
        for city, area, keyword in SEARCH_PLAN:
            pois = search(client, key, keyword, city)
            time.sleep(args.sleep)
            taken = 0
            for p in pois:
                if taken >= args.per_area:
                    break
                name = str(p.get("name") or "").strip()
                if not name or (city, name) in collected:
                    continue
                be = p.get("biz_ext") or {}
                try:
                    rating = float(be.get("rating") or 0)
                except (TypeError, ValueError):
                    rating = 0.0
                if rating < MIN_RATING:
                    skipped_low += 1
                    continue
                win = parse_open_time(be.get("open_time"))
                if win is None:
                    skipped_time += 1
                    continue
                loc = str(p.get("location") or "")
                if "," not in loc:
                    continue
                try:
                    lng_s, lat_s = loc.split(",", 1)
                    lat, lng = float(lat_s), float(lng_s)
                except ValueError:
                    continue
                collected[(city, name)] = {
                    "name": name, "city": city, "area": area,
                    "lat": lat, "lng": lng, "rating": rating,
                    "window": win,
                    "address": str(p.get("address") or "").strip() or None,
                    "amap_id": str(p.get("id") or "") or None,
                }
                taken += 1

    print(f"[import_food] 采集到 {len(collected)} 家（评分<{MIN_RATING} 跳过 {skipped_low}，"
          f"时间无法解析跳过 {skipped_time}）")
    by_city: dict[str, int] = {}
    for (city, _n) in collected:
        by_city[city] = by_city.get(city, 0) + 1
    print(f"[import_food] 按城市: {dict(sorted(by_city.items(), key=lambda kv: -kv[1]))}")

    if args.dry_run:
        for (city, name), v in list(collected.items())[:8]:
            print(f"  {city} {name[:24]:26} rating={v['rating']} win={v['window']}")
        print("[import_food] dry-run 结束，未写库")
        return 0

    # ---- 入库 ----
    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.models import Poi

    engine = get_engine()
    created = updated = 0
    with Session(engine) as db:
        used_amap = {a for (a,) in db.query(Poi.amap_id).filter(Poi.amap_id.isnot(None)).all()}
        for (city, name), v in collected.items():
            existing = db.query(Poi).filter(Poi.name_zh == name, Poi.city == city).first()
            open_min, close_min = v["window"]
            payload = {
                "category": "food",
                "lat": v["lat"], "lng": v["lng"],
                "address_zh": v["address"],
                "rating": v["rating"],
                "open_windows": {
                    "open_min": open_min,
                    "close_min": min(close_min, 24 * 60 - 1),
                    "entry_cutoff_min": min(close_min, 24 * 60 - 1),
                    "source": "amap",
                },
                "stay_minutes": 60,
                "walk_intensity": 1,
                "status": "active",
            }
            amap_id = v["amap_id"]
            if amap_id and amap_id in used_amap and (existing is None or existing.amap_id != amap_id):
                amap_id = None
            if existing is None:
                db.add(Poi(name_zh=name, city=city, district=v["area"],
                           amap_id=amap_id, **payload))
                if amap_id:
                    used_amap.add(amap_id)
                created += 1
            else:
                for k, val in payload.items():
                    setattr(existing, k, val)
                if amap_id and not existing.amap_id:
                    existing.amap_id = amap_id
                    used_amap.add(amap_id)
                updated += 1
        db.commit()
        total_food = db.query(Poi).filter(Poi.category == "food").count()
        total_active = db.query(Poi).filter(Poi.status == "active").count()

    print(f"[import_food] 新增 {created}，更新 {updated}")
    print(f"[import_food] food 类 POI 共 {total_food} 条；pois 总计 active={total_active}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
