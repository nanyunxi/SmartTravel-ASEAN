"""给 6 个高频景点补 open_windows（高德实测，逐条核对后写入）。

对应提示词 §4 P1-1。这 6 条是 active 里唯一缺 open_windows 的景点，
且正好是最高频的：西街 / 兴坪古镇 / 遇龙河 / 世外桃源 / 如意峰 / 相公山。

纪律：
- 只用高德 Web 服务 API 的真实返回，不编造时间；
- 用「POI id → 期望的高德 POI 名称」白名单精确匹配，防止同名餐厅/停车场被挂上；
- 写入的 open_windows 带 source=amap、amap_poi_id、amap_name、raw/raw2 原文，可追溯；
- 幂等：已填 open_windows 的不覆盖。

用法：
    python scripts/fill_open_windows_highfreq.py --dry-run
    python scripts/fill_open_windows_highfreq.py
"""
from __future__ import annotations

import argparse
import os
import re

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

# poi_id -> (期望高德POI名, 用于查询的关键词, 查询城市)
ALLOWLIST: dict[int, tuple[str, str, str]] = {
    1: ("西街步行街", "西街", "桂林"),
    2: ("兴坪古镇", "兴坪古镇", "桂林"),
    3: ("遇龙河景区", "遇龙河", "桂林"),
    4: ("世外桃源", "世外桃源", "桂林"),
    5: ("桂林阳朔如意峰索道景区", "如意峰", "桂林"),
    6: ("相公山观景台", "相公山", "桂林"),
}
_RANGE_RE = re.compile(r"(\d{1,2}:\d{2})\s*[-至到]\s*(\d{1,2}:\d{2})")


def _to_min(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def _parse_window(raw: str, raw2: str) -> tuple[int | None, int | None, int | None, str]:
    """返回 (open_min, close_min, entry_cutoff_min, note)。"""
    text = (raw or "") + " " + (raw2 or "")
    if "24小时营业" in text or "00:00-24:00" in text or "00:00至24:00" in text:
        # 兴坪古镇：00:00-24:00（古镇） + 09:00-16:30（码头竹筏），取古镇本体
        note = ""
        if "竹筏" in text:
            note = "反弹筏体验参考时间 09:00-16:30（非古镇本体开放时间）"
        return 0, 1440, 1440, note
    m = _RANGE_RE.search(text)
    if not m:
        return None, None, None, "未能解析开放时间，仅保留原文"
    open_min, close_min = _to_min(m.group(1)), _to_min(m.group(2))
    cutoff = close_min
    # 最晚进入 / 停止入场 / 停止入园：直接取其时刻
    cm = re.search(r"(?:最晚进入|停止入场|停止入园)\s*(\d{1,2}:\d{2})", text)
    if cm:
        cutoff = _to_min(cm.group(1))
    # 售票时间是一个区间（如「售票时间:08:00至17:30」），截止时刻取区间末端
    sm = re.search(r"售票时间[:：]?\s*(\d{1,2}:\d{2})\s*(?:至|[-到])\s*(\d{1,2}:\d{2})", text)
    if sm:
        cutoff = _to_min(sm.group(2))
    note = ""
    if "运送最后一名游客" in text:
        note = "运营至送完最后一名游客返程；售票 08:00-17:30"
    return open_min, close_min, cutoff, note


def query_amap(key: str, keyword: str, city: str) -> list[dict]:
    import httpx
    r = httpx.get(
        "https://restapi.amap.com/v3/place/text",
        params={"key": key, "keywords": keyword, "city": city,
                "extensions": "all", "offset": 10},
        timeout=20,
    )
    r.raise_for_status()
    return (r.json().get("pois") or [])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    key = get_settings().amap_key
    if not key:
        print("[错误] 未配置 AMAP_KEY")
        return 1

    s = Session(get_engine())
    ok = miss = 0
    try:
        for poi_id, (expect, keyword, city) in ALLOWLIST.items():
            p = s.get(Poi, poi_id)
            if p is None:
                print(f"poi {poi_id}: 库里无此 POI")
                miss += 1
                continue
            if p.open_windows:
                print(f"poi {poi_id} {p.name_zh}: 已有 open_windows，跳过")
                continue
            pois = query_amap(key, keyword, city)
            hit = next((x for x in pois if x.get("name") == expect), None)
            if hit is None:
                names = [x.get("name") for x in pois[:5]]
                print(f"poi {poi_id} {p.name_zh}: 未匹配到「{expect}」，返回前5={names}")
                miss += 1
                continue
            bz = hit.get("biz_ext") or {}
            raw = (bz.get("open_time") or "").strip()
            raw2 = (bz.get("opentime2") or "").strip()
            o, c, cutoff, note = _parse_window(raw, raw2)
            if o is None or c is None:
                print(f"poi {poi_id} {p.name_zh}: 时间无法解析 raw={raw!r} raw2={raw2!r}")
                miss += 1
                continue
            window = {
                "source": "amap",
                "amap_poi_id": hit.get("id"),
                "amap_name": hit.get("name"),
                "open_min": o,
                "close_min": c,
                "entry_cutoff_min": cutoff,
                "raw_open_time": raw,
                "raw_opentime2": raw2,
            }
            if note:
                window["note"] = note
            print(f"poi {poi_id} {p.name_zh} <- {hit.get('name')} "
                  f"({o//60:02d}:{o%60:02d}-{c//60:02d}:{c%60:02d}, cutoff {cutoff//60:02d}:{cutoff%60:02d})")
            if not args.dry_run:
                p.open_windows = window
                ok += 1
        if not args.dry_run:
            s.commit()
        print(f"{'[dry-run] ' if args.dry_run else ''}写入 {ok} 条，未匹配/跳过 {miss} 条")
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
