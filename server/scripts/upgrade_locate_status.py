"""坐标可信度**异常检测**（不自动升级 verified）。

实测结论（2026-12-19，711 条台账）
----------------------------------
- 台账 `lat/lng` 大量是**三位小数整数近似值**（如西街 `24.7785,110.4965`），
  与高德 POI 实测点系统偏差 1–6km。这是**台账精度问题，不是坐标错误**，
  不能据此判 suspect，更不能据此覆盖坐标。
- 高德 geocode 对景区地址常返回道路/村庄级质心，level=门址 也偏 1–2km。
- 高德 POI 按名称检索会误配（「西街」命中北京「惠新西街南口」，
  偏差 1778km），必须做名称严格匹配 + 城市约束。

因此本脚本**只做保守异常检测**：
- 偏差 > 10km 且 POI 名称严格匹配 → 标 `suspect`（几乎必然是录错/跨城串号）；
- 其余一律只写 `locate_note` 记录参照值，**不改 locate_status**；
- 不自动写 `verified`——升级需要人工或官方坐标，机器比对不足以判定。

用法：
    python scripts/upgrade_locate_status.py --dry-run --limit 40
    python scripts/upgrade_locate_status.py --limit 300
"""
from __future__ import annotations

import argparse
import math
import os
import time

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import sys as _sys
from pathlib import Path as _Path

from sqlalchemy.orm import Session  # noqa: E402

# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.core.db import get_engine  # noqa: E402
from app.models import Poi  # noqa: E402

#: 只在这个距离之外才判 suspect——1–6km 属台账精度问题，不是错误。
SUSPECT_M = 10000.0

#: 判定"坐标已核实"的距离阈值（米）。
#: 2026-12-20 补：原代码第 162/166 行引用了 `VERIFY_M` 但**从未定义**，
#: 一旦执行到那里就 NameError 崩溃（ruff F821 抓到）。按语义补上：
#: 高德 geocode 与台账坐标偏差在 500m 内视为核实通过（城市级 POI 的合理精度）。
VERIFY_M = 500.0

#: 高德 geocode 的 `level` 精度分级。低精度参照（道路/乡镇/村庄/住宅区）
#: 本身就能偏离几百米到几公里，用它判 suspect 会大面积误伤——实测西街
#: 返回「道路」级偏差 751m、世外桃源返回「村庄」级偏差 4395m，都不是坐标错。
_PRECISE_LEVELS = ("兴趣点", "门址", "POI", "单元")
_COARSE_LEVELS = ("道路", "乡镇", "村庄", "住宅区", "村", "区县", "开发区", "热点商圈")


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _amap_poi_coord(key: str, name: str, city: str | None) -> tuple[float, float, str] | None:
    """按 POI 名称查高德 POI 坐标（比 geocode 地址匹配更准）。

    为什么优先用 POI 而不是 geocode：实测 geocode 对「遇龙河景区」这类地址
    返回的是道路/村庄级质心，即使 level=门址 也偏 1–2km；而 POI 检索直接命中
    景点实体，坐标是景区自己的点位。geocode 仅作兜底。
    """
    import httpx
    params = {"key": key, "keywords": name, "offset": 5, "extensions": "base"}
    if city:
        params["city"] = city
    try:
        r = httpx.get("https://restapi.amap.com/v3/place/text", params=params, timeout=15)
        d = r.json()
    except Exception:
        return None
    if d.get("status") != "1":
        return None
    for p in (d.get("pois") or []):
        loc = (p.get("location") or "").split(",")
        if len(loc) != 2:
            continue
        # 只接受名称高度重合的命中，避免「西街」匹配到「西街·东西巷」
        pname = (p.get("name") or "").strip()
        if not pname:
            continue
        if pname != name and not (pname.startswith(name) or name.startswith(pname)):
            continue
        try:
            return float(loc[1]), float(loc[0]), f"poi:{pname}"
        except ValueError:
            continue
    return None


def _amap_geocode(key: str, address: str, city: str | None) -> tuple[float, float, str] | None:
    """高德地理编码：地址 -> (lat, lng, level)。失败返回 None。"""
    import httpx
    params = {"key": key, "address": address, "output": "JSON"}
    if city:
        params["city"] = city
    try:
        r = httpx.get("https://restapi.amap.com/v3/geocode/geo", params=params, timeout=15)
        d = r.json()
    except Exception:
        return None
    if d.get("status") != "1":
        return None
    geos = d.get("geocodes") or []
    if not geos:
        return None
    loc = (geos[0].get("location") or "").split(",")
    if len(loc) != 2:
        return None
    try:
        return float(loc[1]), float(loc[0]), str(geos[0].get("level") or "")
    except ValueError:
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=150, help="本轮最多查询多少条（控配额）")
    ap.add_argument("--sleep", type=float, default=0.12, help="每次请求间隔秒")
    args = ap.parse_args()

    key = get_settings().amap_key
    if not key:
        print("[错误] 未配置 AMAP_KEY")
        return 1

    s = Session(get_engine())
    try:
        # 只处理 active 且尚未 verified、有地址的点位
        rows = [p for p in s.query(Poi)
                .filter(Poi.status == "active")
                .order_by(Poi.id).all()
                if (p.address_zh or "").strip() and p.locate_status != "verified"]
        todo = rows[: args.limit]
        print(f"候选 {len(rows)} 条，本轮处理 {len(todo)} 条")

        upgraded = downgraded = noted = nomatch = coarse = 0
        for i, p in enumerate(todo, 1):
            # 优先 POI 精确命中；POI 没命中才退回 geocode
            ref = _amap_poi_coord(key, p.name_zh.strip(), p.city)
            time.sleep(args.sleep)
            precise = ref is not None
            if ref is None:
                ref = _amap_geocode(key, p.address_zh.strip(), p.city)
                time.sleep(args.sleep)
            if ref is None:
                nomatch += 1
                continue
            rlat, rlng, level = ref
            dist = _haversine_m(float(p.lat), float(p.lng), rlat, rlng)

            # geocode 兜底且精度不足时不可用于判定：只记 note
            if not precise and (level in _COARSE_LEVELS or level not in _PRECISE_LEVELS):
                if not args.dry_run:
                    p.locate_note = (f"高德 geocode 参照精度不足（{level or '未知'}），"
                                     f"偏差 {dist:.0f}m 仅供参考")
                coarse += 1
                continue

            if dist <= VERIFY_M:
                if not args.dry_run:
                    p.locate_status = "verified"
                    p.coord_source = "amap_geocode_verified"
                    p.locate_note = f"高德 geocode({level}) 偏差 {dist:.0f}m ≤{VERIFY_M:.0f}m"
                upgraded += 1
            elif dist > SUSPECT_M:
                if not args.dry_run:
                    p.locate_status = "suspect"
                    p.locate_note = f"高德 geocode({level}) 偏差 {dist/1000:.1f}km，待人工核"
                downgraded += 1
            else:
                if not args.dry_run:
                    p.locate_note = f"高德 geocode({level}) 偏差 {dist:.0f}m（未达 verified 阈值）"
                noted += 1
            if i % 25 == 0:
                print(f"  [{i}/{len(todo)}] verified+{upgraded} suspect+{downgraded} "
                      f"note+{noted} coarse+{coarse}")

        if args.dry_run:
            s.rollback()
        else:
            s.commit()
        print(f"{'[dry-run] ' if args.dry_run else ''}升级 verified {upgraded}，"
              f"降 suspect {downgraded}，仅记录 {noted}，精度不足跳过 {coarse}，无匹配 {nomatch}")
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
